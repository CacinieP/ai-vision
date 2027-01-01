"""Temporary fork-only verification. Use an append-only table, never a UUID map."""

import json
import os

import pytest
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from sqlalchemy import create_engine, event, text

from agentlens.infra.antcollector.client import HttpAntcollectorClient
from agentlens.infra.ob.engine import make_session_factory
from agentlens.infra.signoz.dialect import SignozObDialect
from agentlens.infra.signoz.ob_client import SignozObClient
from agentlens.service.diagnosis_record_store import DiagnosisRecordStore
from tests.unit.infra.ob import test_task_checkpoint as cp


class AppendExporter(SpanExporter):
    def __init__(self, engine):
        self.engine = engine
        self.errors = []

    def export(self, spans):
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    text("""INSERT INTO qa_records (org_id,space_id,span_name,`timestamp`,attributes)
                             VALUES ('local','space-1',:name,:ts,:attrs)"""),
                    [
                        dict(name=s.name, ts=s.start_time, attrs=json.dumps(dict(s.attributes)))
                        for s in spans
                    ],
                )
        except Exception as exc:
            self.errors.append(exc)
            raise
        return SpanExportResult.SUCCESS

    def force_flush(self, timeout_millis=30_000):
        return not self.errors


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


@pytest.mark.parametrize(("expected", "duplicates"), [(100, 7), (20, 1), (0, 0)])
def test_append_and_takeover(monkeypatch, backend, expected, duplicates):
    engine, sf = backend
    trace_ids, job, dataset, diagnosers, spec = cp._make_fixture(expected != 100)
    bad = set(range(5, 101, 5)) if expected else set()

    def execute(task_id, worker, attempt, crash=False):
        exporter = AppendExporter(engine)
        writer = HttpAntcollectorClient("http://127.0.0.1:9", span_exporter=exporter)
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
            assert not exporter.errors
        assert evaluated == (trace_ids if attempt == 1 else trace_ids[60:])
        assert task.status == cp.TaskStatus.SUCCEEDED
        assert f"saved_records={expected}" in task.msg
        rows = records.query_records(job.uuid, task_uuid=task_id)
        assert len(rows) == len({r.uuid for r in rows}) == expected
        assert all(int(r._attempt) == (1 if r.target_id <= "trace-060" else attempt) for r in rows)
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
    assert cp.TaskCheckpointStore(sf).load("qa-res")["completed_samples"] == 60
    with sf() as session:
        tt = cp.TaskTable(session)
        assert tt.reset_orphaned_by_worker("w1", max_task_attempts=2) == (1, 0)
        assert tt.cas_dispatch("qa-res", "w2")
        assert tt.cas_start_running("qa-res", "w2")
    resumed = execute("qa-res", "w2", 2)
    assert count() == expected + duplicates
    assert resumed == control
