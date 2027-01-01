"""Disposable integration test. The SigNoz schema and all telemetry writes belong to SigNoz."""

import os
import secrets
import socket
import subprocess
import time
import traceback
from pathlib import Path
from uuid import uuid4

import pytest
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

from agentlens.infra.antcollector.client import HttpAntcollectorClient
from agentlens.infra.ob.engine import make_session_factory
from agentlens.infra.signoz.dialect import SignozObDialect
from agentlens.infra.signoz.ob_client import SignozObClient
from agentlens.service.diagnosis_record_store import DiagnosisRecordStore
from tests.unit.infra.ob import test_task_checkpoint as cp


@pytest.fixture(scope="session")
def gateway(engine, tmp_path_factory):
    assert engine.url.host == "127.0.0.1" and engine.url.database.startswith("aiv_diag_unit_")
    root = Path.cwd().parent
    app = root / "ai-vision/aivision-py-be"
    src = root / "antcollector/conf/antcollectorsignoz/gateway.yaml"
    config = tmp_path_factory.mktemp("gateway") / "gateway.yaml"
    config.write_text(src.read_text().replace("0.0.0.0:", "127.0.0.1:"))
    env = dict(os.environ, AIVISION_INGEST_SECRET=secrets.token_hex(32), QA_ORG=str(uuid4()))
    env.pop("PYTHONPATH", None)
    assert env["SIGNOZ_INGEST_ENDPOINT"].startswith("http://127.0.0.1:")
    token = subprocess.run(
        [
            str(app / ".venv/bin/python"),
            "-c",
            """
import os
from django.conf import settings
settings.configure(USE_TZ=True)
from apps.core.services.ingest_token import build_ingest_token
value, _ = build_ingest_token(space_uuid="space-1", org_id=os.environ["QA_ORG"],
    subject_id="qa", key_id="qa-key", agent_uuid="qa-agent", agent_product="qa",
    ttl_seconds=600, secret=os.environ["AIVISION_INGEST_SECRET"].encode())
print(value)
""",
        ],
        cwd=app,
        env=env,
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()
    reader = SignozObClient(engine.url.set(database="signoz").render_as_string(hide_password=False))
    proc = subprocess.Popen(
        [env["QA_GATEWAY"], "--config", str(config)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(120):
            assert proc.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", 4318), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("gateway not ready")
        yield reader, env["QA_ORG"], token
    finally:
        reader.engine.dispose()
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.mark.parametrize(("expected", "duplicates"), [(100, 7), (20, 1), (0, 0)])
def test_real_signoz(monkeypatch, engine, session, gateway, expected, duplicates):
    state = {"phase": "setup", "rows": -1}
    try:
        run_case(monkeypatch, engine, gateway, expected, duplicates, state)
    except Exception as exc:
        lines = [
            frame.lineno
            for frame in traceback.extract_tb(exc.__traceback__)
            if frame.filename == __file__
        ]
        with Path(os.environ["QA_DIAGNOSTICS"]).open("a") as log:
            print(
                state["phase"],
                type(exc).__name__,
                lines[-1] if lines else 0,
                state["rows"],
                file=log,
            )
        raise


def run_case(monkeypatch, engine, gateway, expected, duplicates, state):
    reader, org, token = gateway
    sf = make_session_factory(engine)
    trace_ids, job, dataset, diagnosers, spec = cp._make_fixture(expected != 100)
    bad = set(range(5, 101, 5)) if expected else set()
    ctrl, resumed = uuid4().hex, uuid4().hex

    def count(task):
        return int(
            reader.query(
                """SELECT COUNT(*) AS n FROM signoz_traces
               WHERE org_id=:org AND space_id='space-1' AND span_name='diagnosis_record'
               AND JSON_UNQUOTE(JSON_EXTRACT(attributes, '$."task_uuid"'))=:task""",
                parameters={"org": org, "task": task},
            )[0]["n"]
        )

    def execute(task_id, worker, attempt, crash=False):
        endpoint = "http://127.0.0.1:4318/v1/traces"
        otlp = OTLPSpanExporter(endpoint=endpoint, headers={"Authorization": "Bearer " + token})
        writer = HttpAntcollectorClient(endpoint, span_exporter=otlp)
        records = DiagnosisRecordStore(
            reader, writer, table="signoz_traces", dialect=SignozObDialect(org_id=org)
        )
        state["phase"] = "runner"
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
            # Let the uncheckpointed tail reach SigNoz to exercise physical replay.
            try:
                assert writer.force_flush()
            finally:
                writer.close()
            target = (
                {100: 67, 20: 13, 0: 0}[expected]
                if crash
                else expected + (duplicates if attempt == 2 else 0)
            )
            state["phase"] = "read_count"
            deadline = time.monotonic() + 45
            state["rows"] = count(task_id)
            while state["rows"] < target and time.monotonic() < deadline:
                time.sleep(0.25)
                state["rows"] = count(task_id)
            assert state["rows"] == target
            state["phase"] = "runner_result"
        assert evaluated == (trace_ids if attempt == 1 else trace_ids[60:])
        assert task.status == cp.TaskStatus.SUCCEEDED
        assert f"saved_records={expected}" in task.msg
        state["phase"] = "read_records"
        rows = records.query_records(job.uuid, task_uuid=task_id)
        state["rows"] = len(rows)
        assert len(rows) == len({r.uuid for r in rows}) == expected
        assert all(
            int(r._attempt) == (1 if r.target_id <= trace_ids[59] else attempt) for r in rows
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

    state["phase"] = "seed_control"
    cp._seed_task(sf, ctrl, worker="ctrl")
    control = execute(ctrl, "ctrl", 1)
    state["phase"] = "seed_resume"
    cp._seed_task(sf, resumed)
    with pytest.raises(cp._CrashAfter, match="sample 67"):
        execute(resumed, "w1", 1, crash=True)
    state["phase"] = "reclaim"
    assert cp.TaskCheckpointStore(sf).load(resumed)["completed_samples"] == 60
    with sf() as txn:
        tt = cp.TaskTable(txn)
        assert tt.reset_orphaned_by_worker("w1", max_task_attempts=2) == (1, 0)
        assert tt.cas_dispatch(resumed, "w2")
        assert tt.cas_start_running(resumed, "w2")
    recovered = execute(resumed, "w2", 2)
    state["phase"] = "compare"
    assert recovered == control
    # Wait past a gateway batch period before final duplicate and zero-row checks.
    time.sleep(1.5)
    assert count(ctrl) == expected
    assert count(resumed) == expected + duplicates
