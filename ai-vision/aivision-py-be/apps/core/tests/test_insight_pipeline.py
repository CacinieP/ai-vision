"""Deterministic tests for the boundary between outcome evidence and topic labels."""

from collections import Counter
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.core.services import insights


def sample(index, question, answer, *, truncated=False):
    return {
        "trace_id": str(index),
        "input": question,
        "output": answer,
        "truncated": truncated,
        "start_ms": 1000 - index,
        "end_ms": 1001 - index,
        "duration_ms": 1,
        "total_tokens": None,
        "is_error": False,
    }


class DiscoveryTests(SimpleTestCase):
    def test_contrasting_replies_stay_together_across_page_boundaries(self):
        first = [sample(i, f"Find flight {i}", "Only checked.") for i in range(40)]
        second = [sample(40 + i, f"Find flight {i}", "Booked.") for i in range(40)]
        for discover in (True, False):
            with self.subTest(discover=discover):
                batches = list(insights._batches(first + second, discover=discover))
                self.assertEqual([len(b) for b in batches], [40, 40])
                for b in batches:
                    self.assertEqual(set(Counter(r["input"] for r in b).values()), {2})

    def test_template_volume_cannot_crowd_out_a_rare_intent(self):
        rows = [
            sample(i, f"Check balance of account {i}", f"Balance is {i}")
            for i in range(200)
        ]
        rows[0] = sample(0, "Reissue travel invoice", "Invoice attached")
        rows[1] = sample(1, "Revoke delegated access", "No permissions changed")
        batches = list(insights._batches(rows, discover=True))
        initial = [r["trace_id"] for r in batches[0]]
        self.assertIn("0", initial)
        self.assertIn("1", initial)
        self.assertTrue(any(int(i) >= 190 for i in initial))

    def test_last_pair_can_use_a_short_batch_without_an_extra_request(self):
        rows = [sample(i, f"task {i}", "done") for i in range(39)]
        rows.extend(
            [sample(39, "schedule", "reserved"), sample(40, "schedule", "declined")]
        )
        batches = list(insights._batches(rows, False))
        self.assertEqual([len(batch) for batch in batches], [39, 2])
        self.assertEqual([r["input"] for r in batches[-1]], ["schedule", "schedule"])

    def test_partial_and_odd_groups_preserve_all_inputs_within_call_budget(self):
        for size in (1, 39, 40, 41, 79, 81, 441, 499, 500):
            rows = [
                sample(i, f"task {i%9}", str(i % 5), truncated=i % 7 == 0)
                for i in range(size)
            ]
            for discover in (True, False):
                batches = list(insights._batches(rows, discover))
                self.assertEqual(len(batches), (size + 39) // 40)
                self.assertTrue(all(0 < len(batch) <= 40 for batch in batches))
                self.assertCountEqual(
                    [r["trace_id"] for b in batches for r in b],
                    [str(i) for i in range(size)],
                )
                self.assertEqual(batches, list(insights._batches(rows, discover)))


class EvidenceBoundaryTests(SimpleTestCase):
    def test_building_trace_rows_does_not_destroy_the_validated_membership(self):
        keys = {"0": "key"}
        decisions = {"key": {"outcome": "problem", "reason": "omitted discount"}}
        labels = {"0": ("price", "discount")}
        job = insights.Insight(direction="negative")
        rows = insights._build_evidence(
            job, [sample(0, "apply discount", "full price")], keys, decisions, labels
        )
        self.assertEqual((rows[0].category, rows[0].subcategory), ("price", "discount"))
        self.assertEqual(rows[0].reason, "omitted discount")
        self.assertEqual(labels["0"], ("price", "discount"))
        self.assertEqual(
            decisions["key"], {"outcome": "problem", "reason": "omitted discount"}
        )

    def test_same_input_and_identical_answer_are_not_a_counterexample(self):
        samples = [
            sample(0, "check delivery", "pending"),
            sample(1, "check delivery", "pending"),
            sample(2, "check delivery", "arrived"),
        ]
        rows = [
            SimpleNamespace(
                trace_id=str(i),
                outcome="problem" if not i else "success",
                category="Delivery" if not i else "",
                truncated=False,
                comparison_id="",
            )
            for i in range(3)
        ]
        insights._link_comparisons(samples, rows)
        self.assertEqual(rows[0].comparison_id, "2")

    def test_missing_either_side_is_not_a_contrast(self):
        samples = [
            sample(0, "check delivery", "pending"),
            sample(1, "check delivery", " "),
        ]
        rows = [
            SimpleNamespace(
                trace_id=str(i),
                outcome="problem" if not i else "success",
                category="Delivery" if not i else "",
                truncated=False,
                comparison_id="",
            )
            for i in range(2)
        ]
        insights._link_comparisons(samples, rows)
        self.assertEqual(rows[0].comparison_id, "")

    def test_redacted_differences_are_never_used_for_a_published_comparison(self):
        samples = [
            sample(0, "copy mail", "a@example.com"),
            sample(1, "copy mail", "b@example.com"),
        ]
        rows = [
            SimpleNamespace(
                trace_id=str(i),
                outcome="problem" if not i else "success",
                category="Mail" if not i else "",
                truncated=False,
                comparison_id="",
            )
            for i in range(2)
        ]
        insights._link_comparisons(samples, rows)
        self.assertEqual(rows[0].comparison_id, "")

    def test_independent_judgment_spreads_same_request_replies_across_batches(self):
        from apps.core.services.insight_cohort import assessment_batches

        for n in (39, 41, 80, 81, 500):
            samples = [sample(i, str(i // 2), str(i)) for i in range(n)]
            batches = assessment_batches(samples)
            self.assertEqual(len(batches), (n + 39) // 40)
            self.assertCountEqual([s for batch in batches for s in batch], samples)
            if n > 40:
                for batch in batches:
                    self.assertEqual(len(batch), len({r["input"] for r in batch}))
