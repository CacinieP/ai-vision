"""Fork QA: send real OTLP/HTTP protobuf to a disposable SQL-backed receiver."""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from sqlalchemy import create_engine, event, text

from agentlens.infra.antcollector.client import HttpAntcollectorClient
from agentlens.infra.ob.engine import make_session_factory
from agentlens.infra.signoz.dialect import SignozObDialect
from agentlens.infra.signoz.ob_client import SignozObClient
from agentlens.service.diagnosis_record_store import DiagnosisRecordStore
from tests.unit.infra.ob import test_task_checkpoint as cp


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            assert self.path == "/v1/traces"
            assert self.headers.get_content_type() == "application/x-protobuf"
            size = int(self.headers["Content-Length"])
            assert 0 < size <= 4 * 1024 * 1024
            message = ExportTraceServiceRequest.FromString(self.rfile.read(size))
            rows = []
            for resource in message.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        attrs = {
                            k.key: getattr(k.value, k.value.WhichOneof("value"))
                            for k in span.attributes
                        }
                        assert span.name == "diagnosis_record"
                        assert attrs["space_id"] == "space-1"
                        assert json.loads(attrs["record.body"])["uuid"] == attrs["uuid"]
                        if self.server.reject and attrs["target_id"] == "trace-011":
                            self.server.rejections += 1
                            self.send_error(400, "QA rejection")
                            return
                        rows.append(
                            dict(
                                name=span.name,
                                ts=span.start_time_unix_nano,
                                attrs=json.dumps(attrs),
                            )
                        )
            assert rows
            with self.server.engine.begin() as conn:
                conn.execute(
                    text("""INSERT INTO qa_records
                             (org_id,space_id,span_name,`timestamp`,attributes)
                             VALUES ('local','space-1',:name,:ts,:attrs)"""),
                    rows,
                )
            result = ExportTraceServiceResponse().SerializeToString()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)
        except Exception as exc:
            self.server.errors.append(type(exc).__name__)
            self.send_error(400, "fixture failed")


@pytest.fixture
def backend(request, tmp_path):
    if os.environ.get("LOCAL_SQLITE"):
        _, sf = cp._make_sqlite_env()
        engine = create_engine("sqlite:///" + str(tmp_path / "records.db"))

        @event.listens_for(engine, "connect")
        def on_connect(conn, _):
            conn.create_function("JSON_UNQUOTE", 1, lambda x: x)

        pk = "INTEGER PRIMARY KEY"
    else:
        assert os.environ["AGENTLENS_TEST_DB_CONFIG_FILE"]
        engine = request.getfixturevalue("engine")
        request.getfixturevalue("session")
        sf = make_session_factory(engine)
        pk = "BIGINT AUTO_INCREMENT PRIMARY KEY"
    with engine.begin() as conn:
        conn.execute(
            text(f"""CREATE TABLE qa_records (
              id {pk}, org_id VARCHAR(64), space_id VARCHAR(64), span_name VARCHAR(64),
              `timestamp` BIGINT, attributes JSON)""")
        )
    try:
        yield engine, sf
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE qa_records"))


@pytest.mark.parametrize(
    ("expected", "duplicates", "reject"),
    [(100, 7, False), (20, 1, False), (0, 0, False), (100, 0, True)],
)
def test_append_and_takeover(monkeypatch, backend, expected, duplicates, reject):
    offset = 10 if reject else 60
    engine, sf = backend
    trace_ids, job, dataset, diagnosers, spec = cp._make_fixture(expected != 100)
    bad = set(range(5, 101, 5)) if expected else set()

    def execute(task_id, worker, attempt, crash=False):
        receiver = HTTPServer(("127.0.0.1", 0), Receiver)
        receiver.engine = engine
        receiver.reject = crash and reject
        receiver.rejections = 0
        receiver.errors = []
        thread = Thread(target=receiver.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        writer = HttpAntcollectorClient(f"http://127.0.0.1:{receiver.server_port}/v1/traces")
        records = DiagnosisRecordStore(
            SignozObClient("", engine=engine),
            writer,
            table="qa_records",
            dialect=SignozObDialect(org_id="local"),
        )
        try:
            evaluated, task = cp._run_with_runner(
                sf=sf,
                task_uuid=task_id,
                worker=worker,
                attempt=attempt,
                job=job,
                dataset=dataset,
                diagnosers=diagnosers,
                spec=spec,
                traces=cp._FakeTraceStore(trace_ids),
                records=records,
                bad_indices=bad,
                crash_at=67 if crash else None,
                monkeypatch=monkeypatch,
            )
        finally:
            # Persist the uncheckpointed tail to model replay after successful ingestion.
            try:
                assert writer.force_flush()
            finally:
                try:
                    writer.close()
                finally:
                    receiver.shutdown()
                    receiver.server_close()
                    thread.join(timeout=3)
            assert not thread.is_alive()
            assert not receiver.errors
            assert receiver.rejections == int(crash and reject)
        assert evaluated == (trace_ids if attempt == 1 else trace_ids[offset:])
        assert task.status == cp.TaskStatus.SUCCEEDED
        assert f"saved_records={expected}" in task.msg
        rows = records.query_records(job.uuid, task_uuid=task_id)
        assert len(rows) == len({r.uuid for r in rows}) == expected
        assert all(
            int(r._attempt) == (1 if r.target_id <= trace_ids[offset - 1] else attempt)
            for r in rows
        )
        return task.stats, sorted(
            (
                r.target_id,
                r.diagnoser_uuid,
                r.verdict.value,
                [(m.name, m.verdict.value, m.reason) for m in r.metrics],
            )
            for r in rows
        )

    def count():
        with engine.connect() as conn:
            return conn.execute(text("SELECT COUNT(*) FROM qa_records")).scalar_one()

    cp._seed_task(sf, "qa-ctrl", worker="ctrl")
    control = execute("qa-ctrl", "ctrl", 1)
    assert count() == expected
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM qa_records"))
    cp._seed_task(sf, "qa-res")
    if reject:
        # Worker disappears before the outer failure handler can finalize the task.
        with pytest.raises(RuntimeError, match="unconfirmed diagnosis records"):
            execute("qa-res", "w1", 1, crash=True)
        assert count() == 10
    else:
        with pytest.raises(cp._CrashAfter, match="sample 67"):
            execute("qa-res", "w1", 1, crash=True)
        assert count() == {100: 67, 20: 13, 0: 0}[expected]
    assert cp.TaskCheckpointStore(sf).load("qa-res")["completed_samples"] == offset
    with sf() as session:
        tt = cp.TaskTable(session)
        assert tt.reset_orphaned_by_worker("w1", max_task_attempts=2) == (1, 0)
        assert tt.cas_dispatch("qa-res", "w2")
        assert tt.cas_start_running("qa-res", "w2")
    resumed = execute("qa-res", "w2", 2)
    assert count() == expected + duplicates
    assert resumed == control
