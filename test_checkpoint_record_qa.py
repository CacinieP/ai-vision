"""Fork QA with AgentLens, the production Antcollector, and a SQL-backed OTLP sink."""

import json
import os
import secrets
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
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
            assert self.headers.get("X-Signoz-Ingest-Key") == self.server.key
            size = int(self.headers["Content-Length"])
            assert 0 < size <= 4 * 1024 * 1024
            if self.path == "/v1/trace-deletions/gate":
                assert self.headers.get_content_type() == "application/json"
                assert json.loads(self.rfile.read(size)) == {
                    "space_id": "space-1",
                    "org_id": "local",
                    "agent_id": "qa-agent",
                }
                self.server.gate_calls += 1
                self.send_response(204)
                self.end_headers()
                return
            assert self.path == "/v1/traces"
            assert self.headers.get_content_type() == "application/x-protobuf"
            message = ExportTraceServiceRequest.FromString(self.rfile.read(size))
            rows = []
            for resource in message.resource_spans:
                trusted = {k.key: k.value.string_value for k in resource.resource.attributes}
                assert trusted["aivision.space.id"] == "space-1"
                assert trusted["aivision.org.id"] == "local"
                assert trusted["aivision.agent.id"] == "qa-agent"
                assert trusted["aivision.user.id"] == "qa"
                assert trusted["aivision.agent.product"] == "qa"
                assert trusted["aivision.ingest.key_id"] == "qa-key"
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        attrs = {
                            k.key: getattr(k.value, k.value.WhichOneof("value"))
                            for k in span.attributes
                        }
                        assert span.name == "diagnosis_record"
                        assert "space_id" not in attrs
                        assert json.loads(attrs["record.body"])["uuid"] == attrs["uuid"]
                        rows.append(
                            dict(
                                org=trusted["aivision.org.id"],
                                space=trusted["aivision.space.id"],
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
                             VALUES (:org,:space,:name,:ts,:attrs)"""),
                    rows,
                )
            self.server.accepted += len(rows)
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


@pytest.fixture
def gateway(backend, tmp_path):
    engine, _ = backend
    receiver = HTTPServer(("127.0.0.1", 0), Receiver)
    receiver.engine = engine
    receiver.key = secrets.token_hex(32)
    receiver.accepted = 0
    receiver.gate_calls = 0
    receiver.errors = []
    thread = Thread(target=receiver.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    root = Path.cwd().parent
    app = root / "ai-vision/aivision-py-be"
    secret = secrets.token_hex(32)
    config = tmp_path / "gateway.yaml"
    src = root / "antcollector/conf/antcollectorsignoz/gateway.yaml"
    config.write_text(src.read_text().replace("0.0.0.0:", "127.0.0.1:"))
    env = dict(
        os.environ,
        AIVISION_INGEST_SECRET=secret,
        AIVISION_TRACE_DELETION_EPOCH="qa789-local",
        SIGNOZ_INGEST_ENDPOINT=f"http://127.0.0.1:{receiver.server_port}",
        SIGNOZ_INGEST_INTERNAL_KEY=receiver.key,
    )
    env.pop("PYTHONPATH", None)
    gateway = None
    try:
        token = subprocess.run(
            [
                str(app / ".venv/bin/python"),
                "-c",
                """
import os
from django.conf import settings
settings.configure(USE_TZ=True)
from apps.core.services.ingest_token import build_ingest_token
value, _ = build_ingest_token(space_uuid="space-1", org_id="local", subject_id="qa",
    key_id="qa-key", agent_uuid="qa-agent", agent_product="qa", ttl_seconds=600,
    secret=os.environ["AIVISION_INGEST_SECRET"].encode())
print(value)
""",
            ],
            cwd=app,
            env=env,
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        gateway = subprocess.Popen(
            [os.environ["QA_GATEWAY"], "--config", str(config)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(120):
            assert gateway.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", 4318), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("gateway not ready")
        yield receiver, token
    finally:
        if gateway is not None:
            gateway.terminate()
            try:
                gateway.wait(timeout=15)
            except subprocess.TimeoutExpired:
                gateway.kill()
                gateway.wait()
        receiver.shutdown()
        receiver.server_close()
        thread.join(timeout=3)
        assert not receiver.errors


@pytest.mark.parametrize(("expected", "duplicates"), [(100, 7), (20, 1), (0, 0)])
def test_append_and_takeover(monkeypatch, backend, gateway, expected, duplicates):
    offset = 60
    receiver, token = gateway
    engine, sf = backend
    trace_ids, job, dataset, diagnosers, spec = cp._make_fixture(expected != 100)
    bad = set(range(5, 101, 5)) if expected else set()

    def execute(task_id, worker, attempt, crash=False):
        endpoint = "http://127.0.0.1:4318/v1/traces"
        otlp = OTLPSpanExporter(endpoint=endpoint, headers={"Authorization": "Bearer " + token})
        writer = HttpAntcollectorClient(endpoint, span_exporter=otlp)
        before = receiver.accepted
        gates_before = receiver.gate_calls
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
                writer.close()
            if crash:
                sent = {100: 67, 20: 13, 0: 0}[expected]
            elif attempt == 2:
                sent = {100: 40, 20: 8, 0: 0}[expected]
            else:
                sent = expected
            # The real gateway accepts asynchronously. Wait for forwarding before readback.
            for _ in range(150):
                if receiver.errors or receiver.accepted >= before + sent:
                    break
                time.sleep(0.1)
            assert not receiver.errors
            assert receiver.accepted == before + sent
            if sent:
                # Every ten inputs force one export. Uncheckpointed tails also flush on close.
                minimum = 7 if crash else (4 if attempt == 2 else 10)
                assert receiver.gate_calls - gates_before >= minimum
            else:
                assert receiver.gate_calls == gates_before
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
