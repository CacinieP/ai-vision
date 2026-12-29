"""Reuse published outcomes only while their scoped evidence still exists."""

import json
from collections.abc import Iterable

from django.utils.crypto import salted_hmac

from apps.core.models import Agent, Insight, InsightTrace

from .insight_analysis import InsightAnalysisError


def decision_key(job: Insight, sample: dict) -> str:
    """Version the judgment contract independently of report filters and grouping."""
    snapshot = [
        job.space_id,
        job.user_id,
        job.agent_id,
        job.connection_for("assess"),
        sample["trace_id"],
        sample.get("input"),
        sample.get("output"),
        bool(sample.get("truncated")),
        sample.get("is_error"),
    ]
    return salted_hmac(
        "aivision.insight.decision.v7",
        json.dumps(snapshot, separators=(",", ":")),
        algorithm="sha256",
    ).hexdigest()


def load_decisions(job: Insight, keys: Iterable[str]) -> dict[str, dict]:
    """Read evidence from completed publications, including earlier continuous runs."""
    wanted = {key for key in keys if key}
    if not wanted:
        return {}
    rows = (
        InsightTrace.objects.filter(
            insight__space_id=job.space_id,
            insight__user_id=job.user_id,
            insight__agent_id=job.agent_id,
            insight__direction__in=[
                Insight.Direction.NEGATIVE,
                Insight.Direction.POSITIVE,
            ],
            decision_key__in=wanted,
        )
        .select_related("insight")
        .only(
            "decision_key",
            "outcome",
            "reason",
            "insight__model_connection_uuid",
            "insight__node_model_connections",
        )
    )
    # The indexed digest already scopes the query to the effective assessor.
    # Recheck it without relying on backend-specific JSON key/null semantics.
    assessor = job.connection_for("assess")
    decisions = {}
    for row in rows.iterator(chunk_size=500):
        if row.insight.connection_for("assess") != assessor:
            continue
        decision = {"outcome": row.outcome, "reason": row.reason}
        if decisions.setdefault(row.decision_key, decision) != decision:
            raise InsightAnalysisError()
    return decisions


def verify_decisions(job: Insight, evidence: list[InsightTrace]) -> None:
    """Run inside the publication transaction, immediately before bulk_create."""
    keyed = [row for row in evidence if row.decision_key]
    if not keyed:
        return
    # Separate reports lock separate job rows. Lock their shared Agent through
    # insertion so two first-time publishers cannot both observe an absent key.
    Agent.objects.select_for_update().values_list("pk", flat=True).get(
        pk=job.agent_id, space_id=job.space_id
    )
    decisions = load_decisions(job, (row.decision_key for row in keyed))
    for row in keyed:
        decision = decisions.setdefault(
            row.decision_key, {"outcome": row.outcome, "reason": row.reason}
        )
        if decision["outcome"] != row.outcome:
            raise InsightAnalysisError()
    for row in keyed:
        row.reason = decisions[row.decision_key]["reason"]
