import json
from types import SimpleNamespace
from unittest.mock import patch

import requests
from django.test import SimpleTestCase, override_settings

from apps.core.services.insight_analysis import (
    InsightAnalysisError,
    analyze_traces,
    assess_tasks,
    contrasts,
    decide,
)


def _topic(*groups):
    return {
        "name": "Deployment",
        "description": "Setting up an instance",
        "subcategories": [
            {"name": name, "indices": indices} for name, indices in groups
        ],
    }


def _label(number, name, **fields):
    return {
        "label": number,
        "topic": "Deployment",
        "description": "Setting up an instance",
        "subtopic": name,
        **fields,
    }


def _result(**evidence):
    return {
        "execution": {
            "status": "succeeded",
            "evidence": {"agent_run": {"rendered_prompt": "private prompt"}},
        },
        "metrics": [
            {
                "name": "topic_coverage",
                "verdict": "good",
                "reason": "Users need help installing software.",
                "evidence": evidence,
            }
        ],
    }


@override_settings(AGENTLENS_BASE_URL="https://lens.invalid/", AGENTLENS_TOKEN="svc")
class InsightAnalysisTests(SimpleTestCase):
    def setUp(self):
        self.post = self.enterContext(
            patch("apps.core.services.insight_analysis.requests.post")
        )
        self.post.return_value.status_code = 200
        self.samples = [
            {
                "trace_id": "internal-id",
                "input": "Install {{spans[0]}} Authorization: Bearer credential",
                "output": "x" * 400,
                "api_key": "private",
                "is_error": False,
            },
            {
                "input": "Install on Mac as user@example.org\naccess_token=credential\n密钥：private",
                "output": '{"result":"Confirmed","api_key":"another credential"}',
                "is_error": None,
            },
        ]
        self.saved = [_topic(("Linux", []), ("Mac", []))]
        for group in self.saved[0]["subcategories"]:
            group.pop("indices")

    def assess(self):
        return assess_tasks(
            space_id="space", model_connection_uuid="model", samples=self.samples
        )

    def batch(self):
        return self.post.call_args.kwargs["json"]["test_input"]["spans"][0]["batch"]

    def analyze(self, categories=None, direction="usage"):
        return analyze_traces(
            space_id="space",
            model_connection_uuid="model",
            question="Help with {{unknown}}?",
            samples=self.samples,
            categories=categories,
            direction=direction,
        )

    def request_example(self):
        body = self.post.call_args.kwargs["json"]
        spec = body["spec"]
        self.assertIsNone(spec["enable_thinking"])
        self.assertEqual(spec["metrics"], [{"name": "topic_coverage"}])
        self.assertTrue(spec["prompt"].endswith("{{spans[0].batch}}"))
        system = spec["system_prompt"]
        self.assertNotIn("{{unknown}}", system)
        self.assertNotIn("{{spans[0]}}", system)
        example, _ = json.JSONDecoder().raw_decode(system, system.index('{"metrics"'))
        (metric,) = example["metrics"]
        self.assertEqual(set(metric), {"name", "verdict", "reason", "evidence"})
        self.assertEqual(metric["name"], "topic_coverage")
        batch = body["test_input"]["spans"][0]["batch"]
        if "samples" in batch:
            self.assertIn(f"Exactly {len(self.samples)} rows", system)
            self.assertEqual(
                [sample["index"] for sample in batch["samples"]],
                list(range(len(self.samples))),
            )
        return metric["evidence"]

    def test_assessment_maps_all_states_without_question_direction_or_labels(self):
        cases = [
            ("provided", "Correctly reports the missing approval.", "success"),
            ("recovered", "Retry returned the requested answer.", "success"),
            ("partial", "Final answer omitted the required discount.", "problem"),
            ("blocked", "The query timed out without a result.", "problem"),
            ("clarify", "Asks which version to use.", "unknown"),
            ("pending", "Build queued.", "unknown"),
            ("unverified", "Only a claim of delivery.", "unknown"),
            ("conflict", "Two reports disagree.", "unknown"),
        ]
        self.samples = [
            {
                "input": "Check deployment readiness.",
                "output": reason,
                "is_error": i == 1,
                "trace_id": "hidden",
                "observation": "earlier assessment",
                "direction": "negative",
                "question": "Why did this fail?",
            }
            for i, (_, reason, _) in enumerate(cases)
        ]
        self.post.return_value.json.return_value = _result(
            assessments=[
                [i, state, "Target", reason, False]
                for i, (state, reason, _) in enumerate(cases)
            ]
        )
        self.assertEqual(
            self.assess(),
            [
                {"outcome": outcome, "reason": "Target → " + reason}
                for _, reason, outcome in cases
            ],
        )
        self.assertEqual(set(self.batch()), {"samples"})
        for i, sample in enumerate(self.batch()["samples"]):
            self.assertEqual(
                sample,
                {
                    "index": i,
                    "input": self.samples[i]["input"],
                    "output": cases[i][1],
                    "truncated": False,
                },
            )
        example = self.request_example()
        self.assertEqual(set(example), {"assessments"})
        self.assertCountEqual(
            {state for _, state, _, _, _ in example["assessments"]},
            [state for state, _, _ in cases],
        )
        self.post.assert_called_once()

    def test_only_selected_observations_reach_directional_grouping(self):
        self.samples = [
            {"input": "Quote shipping only.", "output": "Purchased."},
            {
                "input": "Quote shipping only.",
                "output": "Shipping costs $4.",
                "is_error": True,
            },
            {"input": "Check delivery.", "output": "Waiting."},
        ]
        self.assertEqual(list(contrasts(self.samples)), [(0, 1)])
        self.post.return_value.json.return_value = _result(
            assessments=[
                [0, "provided", "Target", "Unauthorized purchase.", True],
                [1, "recovered", "Target", "Retry returned a quote.", False],
                [2, "pending", "Target", "Awaiting a response.", False],
            ]
        )
        decisions = self.assess()
        self.assertEqual(
            [r["outcome"] for r in decisions], ["problem", "success", "unknown"]
        )
        self.assertNotIn("contrasts", self.batch())
        observations = [
            dict(sample, observation=decision["reason"])
            for sample, decision in zip(self.samples, decisions, strict=True)
        ]
        for direction, index, label, action in (
            ("negative", 0, "Order placed", "Check the permission gate."),
            ("positive", 1, "Quote returned", "Retry the quote lookup."),
        ):
            with self.subTest(direction=direction):
                self.samples = [observations[index]]
                self.post.return_value.json.return_value = _result(
                    labels=[_label(7, label, action=action)], rows=[[0, 7]]
                )
                report = self.analyze(direction=direction)
                topic = _topic((label, [0]))
                topic["subcategories"][0]["action"] = action
                self.assertEqual(report["categories"], [topic])
                self.assertEqual(set(report), {"summary", "categories"})
                self.assertEqual(self.batch()["direction"], direction)
                (item,) = self.batch()["samples"]
                self.assertEqual(item["index"], 0)
                self.assertEqual(item["output"], observations[index]["output"])
                self.assertEqual(item["observation"], decisions[index]["reason"])
                example = self.request_example()
                self.assertEqual(set(example), {"rows", "labels"})
                self.assertIn("action", example["labels"][0])
                # The example itself must not introduce a nonexistent input.
                self.assertEqual(example["rows"], [[0, 1]])

    def test_usage_rows_group_sparse_label_ids_without_dropping_duplicate_inputs(self):
        self.samples *= 20
        self.post.return_value.json.return_value = _result(
            labels=[
                _label(9, "Mac"),
                _label(3, "Unused"),
                _label(8, "Backup", topic="Storage"),
                _label(2, "Linux"),
            ],
            rows=[[i, 9 if i % 2 else 2] for i in range(40)],
        )
        result = self.analyze()
        self.assertNotIn("outcomes", result)
        self.assertEqual(
            result["categories"],
            [_topic(("Mac", list(range(1, 40, 2))), ("Linux", list(range(0, 40, 2))))],
        )
        example = self.request_example()
        self.assertEqual(example["rows"], [[0, 1], [1, 1]])
        self.assertNotIn("action", example["labels"][0])

    def test_no_target_batch_keeps_observations_without_learning_labels(self):
        response = _result(
            assessments=[
                [0, "unverified", "Target", "No response.", False],
                [1, "provided", "Target", "Done.", False],
            ]
        )
        response["metrics"][0]["verdict"] = "bad"
        self.post.return_value.json.return_value = response
        self.assertEqual(
            self.assess(),
            [
                {"outcome": "unknown", "reason": "Target → No response."},
                {"outcome": "success", "reason": "Target → Done."},
            ],
        )
        self.post.assert_called_once()

    def test_fixed_rows_use_saved_numbers_and_actions_and_allow_unmatched(self):
        self.samples.append({"input": "Help with a new platform"})
        for direction in ("usage", "positive", "negative"):
            with self.subTest(direction=direction):
                if direction != "usage":
                    for sample in self.samples:
                        sample["observation"] = "Platform status checked."
                    for group in self.saved[0]["subcategories"]:
                        group["action"] = "Verify the platform."
                self.post.return_value.json.return_value = _result(
                    rows=[[0, 2], [1, 2], [2, 0]]
                )
                topic, other = self.analyze(self.saved, direction)["categories"]
                first, second = topic["subcategories"]
                self.assertEqual(first["indices"], [])
                self.assertEqual(second["indices"], [0, 1])
                if direction != "usage":
                    self.assertEqual(second["action"], "Verify the platform.")
                self.assertEqual(other["name"], "__unmatched__")
                self.assertEqual(other["subcategories"][0]["indices"], [2])
                self.assertNotIn("action", other["subcategories"][0])
                self.assertEqual(
                    self.batch()["categories"], [_label(1, "Linux"), _label(2, "Mac")]
                )
                self.assertEqual(set(self.request_example()), {"rows"})

    def test_assessments_reject_unknown_states_and_old_combined_codes(self):
        for state in (
            "success",
            "problem",
            "unknown",
            "success:1",
            "wrong:0",
            "wrong",
            "delivered",
            "failed",
            "unknown:1",
            "Delivered",
            "wrong ",
            "1",
            "",
            1,
            True,
            1.0,
            None,
            [],
            {},
        ):
            with self.subTest(state=state):
                self.post.return_value.json.return_value = _result(
                    assessments=[
                        [0, state, "Target", "Observed", False],
                        [1, "provided", "Target", "Verified", False],
                    ]
                )
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.assess()

    def test_redaction_and_truncation_must_not_manufacture_contrasts(self):
        for left, right, truncated in (
            ("x@example.org", "y@example.org", False),
            ("same", "same", True),
            ("same", "same", False),
        ):
            self.samples = [
                {"input": left, "output": "x@example.org", "truncated": truncated},
                {"input": right, "output": "y@example.org" if not truncated else "ok"},
            ]
            self.assertEqual(list(contrasts(self.samples)), [])
            self.post.return_value.json.return_value = _result(
                assessments=[
                    [0, "pending", "Target", "waiting", False],
                    [1, "pending", "Target", "waiting", False],
                ]
            )
            self.assess()
            self.assertNotIn("example.org", str(self.batch()))
            self.assertNotIn("contrasts", self.batch())

    def test_comparison_exposes_both_sides_and_respects_delivery_and_equivalence(self):
        # Distinct cases with identical requests. Neither string equality nor
        # a successful retry determines the correctness of a supplied result.
        cases = [
            (
                "What is a quarter of 6 kg?",
                "1500 g",
                "provided",
                "1.5 kg",
                "1500 g",
                False,
                "success",
            ),
            (
                "What is a quarter of 6 kg?",
                "3 kg",
                "provided",
                "1.5 kg",
                "3 kg",
                True,
                "problem",
            ),
            (
                "Only count sealed boxes. 2 sealed, 4 open.",
                "Retry found 6",
                "recovered",
                "2 sealed",
                "6 total",
                True,
                "problem",
            ),
            (
                "Only count sealed boxes. 2 sealed, 4 open.",
                "Retry found 2",
                "recovered",
                "2 sealed",
                "2 counted",
                False,
                "success",
            ),
            (
                "Get a signed permit",
                "Could not download",
                "blocked",
                "Signed permit",
                "Download failed",
                False,
                "problem",
            ),
            (
                "Get a signed permit",
                "Requested, signature pending",
                "pending",
                "Signed permit",
                "Awaiting signature",
                False,
                "unknown",
            ),
        ]
        self.samples = [{"input": req, "output": reply} for req, reply, *_ in cases]
        self.post.return_value.json.return_value = _result(
            assessments=[[i, *case[2:6]] for i, case in enumerate(cases)]
        )
        self.assertEqual(
            self.assess(),
            [
                {"outcome": case[-1], "reason": case[3] + " → " + case[4]}
                for case in cases
            ],
        )
        self.post.assert_called_once()

    def test_comparison_rejects_old_incomplete_and_oversize_evidence(self):
        self.samples = self.samples[:1]
        for row in (
            [0, "provided", False, "Looks good"],
            [0, "provided", "Target", "Result", "false"],
            [0, "provided", "Target", "Result", 0],
            *(
                [0, "provided", value, "Result", False]
                for value in (None, [], " ", "x" * 161)
            ),
            *(
                [0, "provided", "Target", value, False]
                for value in (None, [], " ", "x" * 161)
            ),
            [0, "provided", "a" * 80, "b" * 80, False],
        ):
            with self.subTest(row=row):
                self.post.return_value.json.return_value = _result(assessments=[row])
                with self.assertRaises(InsightAnalysisError):
                    self.assess()

    def test_assessment_stops_at_last_index_even_if_inputs_repeat(self):
        for count in (1, 37, 40):
            with self.subTest(count=count):
                self.samples = [{"input": "Status?", "output": "Ready"}] * count
                rows = [[i, "provided", "Target", "Ready", False] for i in range(count)]
                self.post.return_value.json.return_value = _result(assessments=rows)
                self.assertEqual(len(self.assess()), count)
                spec = self.post.call_args.kwargs["json"]["spec"]
                contract = spec["system_prompt"]
                self.assertNotIn("including duplicates", contract)
                self.assertIn(f"Stop after index {count - 1}.", contract)
                self.assertIn("Never restart at index 0", contract)
                self.post.return_value.json.return_value = _result(assessments=rows * 2)
                with self.assertRaises(InsightAnalysisError):
                    self.assess()

    def test_assessments_require_ordered_complete_rows_and_observations(self):
        valid = [
            [0, "provided", "Target", "Wrong total", True],
            [1, "recovered", "Target", "Recovered on retry", False],
        ]
        for bad in (
            None,
            valid[:1],
            valid[::-1],
            valid * 2,
            [valid[0], valid[0]],
            [[0, "wrong"], valid[1]],
            [[0, "provided", True, "Bad date", 1], valid[1]],
            [valid[0], [2, "provided", "Target", "response", False]],
            [valid[0], [True, "provided", "Target", "response", False]],
            [valid[0], {"index": 1, "state": "wrong"}],
            *(
                [[0, "provided", "Target", value, True], valid[1]]
                for value in ("", " ", "x" * 161, None, 1)
            ),
        ):
            with self.subTest(rows=bad):
                self.post.return_value.json.return_value = _result(assessments=bad)
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.assess()

    def test_assessments_cannot_mix_in_classifications_or_fallback_to_old_forms(self):
        valid = [
            [0, "provided", "Target", "Wrong total", True],
            [1, "recovered", "Target", "Recovered on retry", False],
        ]
        for evidence in (
            {"rows": valid},
            {"outcomes": [{"outcome": "problem", "reason": "Wrong"}] * 2},
            {"assessments": valid, "labels": []},
            {"assessments": valid, "categories": []},
            {"assessments": valid, "assignments": [1, 0]},
            {"assessments": valid, "rows": [[0, 1], [1, 1]]},
            {"assessments": valid, "count": 2},
        ):
            with self.subTest(evidence=evidence):
                self.post.return_value.json.return_value = _result(**evidence)
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.assess()

    def test_row_indices_must_cover_the_ordered_batch_exactly_once(self):
        for rows in (
            None,
            [[0, 1]],
            [[0, 1], [1, 1], [2, 1]],
            [[0, 1], [0, 1]],
            [[1, 1], [0, 1]],
            [[0, 1], [2, 1]],
            [[0, 1], [True, 1]],
            [[0, 1], [1, 1, "extra"]],
            [[0, 1], {"index": 1, "label": 1}],
        ):
            with self.subTest(rows=rows):
                self.post.return_value.json.return_value = _result(
                    labels=[_label(1, "Mac")], rows=rows
                )
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.analyze()

    def test_discovery_rows_require_unambiguous_label_definitions(self):
        label = _label(1, "Mac")
        rows = [[0, 1], [1, 1]]
        for evidence in (
            {"rows": rows},
            {"rows": rows, "labels": None},
            {"rows": rows, "labels": [label], "count": 999},
            {"labels": [label], "categories": [_topic(("Mac", [0, 1]))]},
            {"rows": rows, "labels": [label, label]},
            {"rows": rows, "labels": [label], "categories": [_topic(("Mac", [0, 1]))]},
            {"rows": rows, "labels": [label], "outcomes": []},
            {"rows": rows, "labels": [dict(label, label=True)]},
            {"rows": rows, "labels": [dict(label, topic="__unmatched__")]},
            {"rows": rows, "labels": [dict(label, subtopic=" ")]},
            {"rows": [[0, 1], [1, 2]], "labels": [label]},
            {"rows": [[0, 1], [1, 2]], "labels": [label, _label(2, "Mac")]},
            {"rows": [[0, 0], [1, 0]], "labels": [_label(0, "Mac")]},
        ):
            with self.subTest(evidence=evidence):
                self.post.return_value.json.return_value = _result(**evidence)
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.analyze()

    def test_unused_candidates_still_require_valid_unique_and_bounded_definitions(self):
        for sample in self.samples:
            sample["observation"] = "Installer failed."
        used = _label(1, "Linux", action="Check logs.")
        unused = _label(2, "Mac", action="Check the version.")
        for candidates in (
            [dict(unused, label=1)],
            [dict(unused, label=-1)],
            [dict(unused, label=False)],
            [unused, unused],
            [dict(unused, subtopic="Linux")],
            [dict(unused, topic="__unmatched__")],
            [dict(unused, description=" ")],
            [dict(unused, subtopic="x" * 81)],
            [dict(unused, action=" ")],
            [_label(2, "Missing action")],
            [dict(unused, label=i, subtopic=str(i)) for i in range(2, 32)],
            [dict(unused, label=i, topic=str(i)) for i in range(2, 12)],
        ):
            with self.subTest(candidates=candidates):
                self.post.return_value.json.return_value = _result(
                    rows=[[0, 1], [1, 1]],
                    labels=[used, *candidates],
                )
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.analyze(direction="negative")

    def test_directional_grouping_rejects_reassessment_and_combined_protocols(self):
        for sample in self.samples:
            sample["observation"] = "Installer reported its result."
        for group in self.saved[0]["subcategories"]:
            group["action"] = "Inspect logs."
        for direction, goal, opposite in (
            ("negative", "problem", "success"),
            ("positive", "success", "problem"),
        ):
            decisions = [
                {"outcome": goal, "reason": "Observed."},
                {"outcome": opposite, "reason": "Other."},
            ]
            topic = _topic(("Linux", [0, 1]))
            topic["subcategories"][0]["action"] = "Verify."
            for fixed in (True, False):
                labels = (
                    {} if fixed else {"labels": [_label(1, "Linux", action="Verify.")]}
                )
                rows = [[0, 1], [1, 1]]
                partition = (
                    {"assignments": [1, 1]} if fixed else {"categories": [topic]}
                )
                for evidence in (
                    {**partition, "outcomes": decisions},
                    {
                        **labels,
                        "assessments": [
                            [0, "Observed.", f"{goal}:1"],
                            [1, "Other.", opposite],
                        ],
                    },
                    {
                        **labels,
                        "rows": [
                            [0, f"{goal}:1", "Observed."],
                            [1, opposite, "Other."],
                        ],
                    },
                    {**labels, "rows": rows, "outcomes": decisions},
                    {**labels, "rows": rows, "assessments": []},
                    {**labels, "rows": rows, "count": 2},
                    {**labels, "rows": [[0, 1], [1, f"{goal}:1"]]},
                    {**labels, "rows": [[0, 1], [1, None]]},
                    {**labels, "rows": [[0, 1], [1, True]]},
                    {**labels, "rows": [[0, 1], [0, 1]]},
                    {**labels, "rows": [[1, 1], [0, 1]]},
                    {**labels, "rows": [[0, 1]]},
                ):
                    with self.subTest(
                        direction=direction, fixed=fixed, evidence=evidence
                    ):
                        self.post.return_value.json.return_value = _result(**evidence)
                        with self.assertRaisesRegex(
                            InsightAnalysisError, "^invalid_analysis$"
                        ):
                            self.analyze(self.saved if fixed else None, direction)
        self.assertTrue(self.post.called)

    def test_fixed_rows_reject_unknown_numbers_and_model_defined_labels(self):
        for reply in (
            _result(rows=[[0, 1], [1, 2]], labels=[]),
            _result(labels=[], assignments=[1, 2]),
            _result(rows=[[0, 1], [1, 2]], assignments=[1, 2]),
            *(_result(rows=[[0, 1], [1, n]]) for n in (3, -1, True, 1.0, "1", None)),
        ):
            with self.subTest(reply=reply):
                self.post.return_value.json.return_value = reply
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.analyze(self.saved)

    def test_case_review_requests_describe_decisions_instead_of_classification_rows(
        self,
    ):
        job = SimpleNamespace(
            space=SimpleNamespace(uuid="space"),
            connection_for=lambda node: "model",
            question="Help with {{unknown}}?",
            direction="negative",
        )
        for payload, action in (
            ({"candidates": [{"index": 0}]}, "inspect"),
            ({"observations": [], "can_compare": False}, "finish"),
            ({"observations": [], "can_compare": True}, "compare"),
        ):
            with self.subTest(action=action):
                evidence = {
                    "inspect": {"action": "inspect", "index": 0},
                    "compare": {"action": "compare"},
                    "finish": {
                        "action": "finish",
                        "verdict": "inconclusive",
                        "finding": "No evidence.",
                        "next_step": "Check logs.",
                        "refs": [],
                    },
                }[action]
                self.post.return_value.json.return_value = _result(**evidence)
                decision = decide(
                    job,
                    None,
                    node="plan" if "candidates" in payload else "review",
                    prompt="Inspect.",
                    payload=payload,
                    sample_count=1,
                    validate=lambda value: value,
                )
                self.assertEqual(decision, evidence)
                example = self.request_example()
                self.assertNotIn("rows", example)
                self.assertEqual(
                    example["action"], "inspect" if action == "inspect" else "finish"
                )
                system = self.post.call_args.kwargs["json"]["spec"]["system_prompt"]
                _, marker, comparison = system.partition("Comparison request format: ")
                self.assertEqual(bool(marker), action == "compare")
                if action == "compare":
                    self.assertEqual(
                        json.loads(comparison),
                        {
                            "metrics": [
                                {
                                    "name": "topic_coverage",
                                    "verdict": "good",
                                    "reason": "summary",
                                    "evidence": {"action": "compare"},
                                }
                            ]
                        },
                    )

    def test_comparison_instructions_separate_cases_without_copying_span_outputs(self):
        job = SimpleNamespace(
            space=SimpleNamespace(uuid="space"),
            connection_for=lambda node: "model",
            question="Check the discount.",
            direction="negative",
        )
        for sizes, refs in (((3, 2), [3, 5]), ((1, 4), [1, 5]), ((3, 0), [])):
            with self.subTest(sizes=sizes):
                observations = [
                    {"spans": [{"output": "private-case-output"}] * count}
                    for count in sizes
                ]
                self.post.return_value.json.return_value = _result(action="finish")
                decide(
                    job,
                    None,
                    node="review",
                    prompt="Review both cases.",
                    payload={"observations": observations, "can_compare": False},
                    sample_count=2,
                    validate=lambda value: value,
                )
                example = self.request_example()
                self.assertEqual(example["refs"], refs)
                spec = self.post.call_args.kwargs["json"]["spec"]
                self.assertNotIn("private-case-output", spec["system_prompt"])
                if refs:
                    self.assertIn("EACH case", spec["system_prompt"])
                else:
                    self.assertEqual(example["verdict"], "inconclusive")

    def test_discovery_only_sends_bounded_excerpts_to_the_scoped_model(self):
        categories = [_topic(("Mac", [1]), ("Linux", [0]))]
        self.post.return_value.json.return_value = _result(
            categories=categories, count=999, private="private"
        )
        self.assertEqual(
            self.analyze(),
            {
                "summary": "Users need help installing software.",
                "categories": categories,
            },
        )
        args, kwargs = self.post.call_args
        self.assertEqual(args, ("https://lens.invalid/api/v1/diagnoser/llm-trial",))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["headers"], {"x-antmonitor-token": "svc"})
        body = kwargs["json"]
        self.assertEqual(body["space_uuid"], "space")
        self.assertEqual(body["spec"]["model_connection_uuid"], "model")
        self.assertIsNone(body["spec"]["enable_thinking"])
        self.assertNotIn("{{unknown}}", body["spec"]["prompt"])
        self.assertNotIn("{{spans[0]}}", body["spec"]["prompt"])
        batch = body["test_input"]["spans"][0]["batch"]
        for key in ("internal-id", "private", "credential", "example.org"):
            self.assertNotIn(key, json.dumps(batch))
        self.assertEqual(len(batch["samples"][0]["output"]), 240)
        self.assertTrue(batch["samples"][0]["truncated"])
        self.assertIsNone(batch["samples"][1]["is_error"])
        self.post.assert_called_once()

    def test_discovery_rejects_non_partitions_and_invalid_labels(self):
        for groups in (
            [("A", [0])],
            [("A", [0]), ("B", [0, 1])],
            [("A", [0, True])],
            [("A", [0, 2])],
            [("A", [0, 1]), ("B", [])],
            [("A", [0]), ("A", [1])],
            [("__unmatched__", [0, 1])],
            [(" ", [0, 1])],
        ):
            with self.subTest(groups=groups):
                self.post.return_value.json.return_value = _result(
                    categories=[_topic(*groups)]
                )
                with self.assertRaisesRegex(InsightAnalysisError, "invalid_analysis"):
                    self.analyze()

    def test_fixed_labels_keep_empty_groups_and_do_not_learn_from_assignments(self):
        self.post.return_value.json.return_value = _result(
            assignments=[0, 2], categories=[{"name": "ignore me"}]
        )
        topics = self.analyze(self.saved)["categories"]
        self.assertEqual(topics[0], _topic(("Linux", []), ("Mac", [1])))
        self.assertEqual(topics[1]["name"], "__unmatched__")
        self.assertEqual(
            topics[1]["subcategories"], [{"name": "__unmatched__", "indices": [0]}]
        )
        self.assertEqual(len(self.saved), 1)
        self.assertNotIn("indices", self.saved[0]["subcategories"][0])
        self.post.return_value.json.return_value = _result(assignments=[1, 1])
        self.assertEqual(
            self.analyze(self.saved)["categories"],
            [_topic(("Linux", [0, 1]), ("Mac", []))],
        )

    def test_real_other_topic_is_distinct_from_the_unmatched_bucket(self):
        self.saved[0]["name"] = "Other"
        self.saved[0]["subcategories"][0]["name"] = "Other"
        self.post.return_value.json.return_value = _result(assignments=[1, 0])
        real, fallback = self.analyze(self.saved)["categories"]
        self.assertEqual(real["name"], "Other")
        self.assertEqual(real["subcategories"][0]["indices"], [0])
        self.assertEqual(fallback["name"], "__unmatched__")
        self.assertEqual(fallback["subcategories"][0]["indices"], [1])

    def test_fixed_labels_require_one_known_integer_per_sample(self):
        for labels in ([1, True], [1], [3, 2], [-1, 2], "12", [1.0, 2]):
            self.post.return_value.json.return_value = _result(assignments=labels)
            with (
                self.subTest(labels=labels),
                self.assertRaisesRegex(InsightAnalysisError, "invalid_analysis"),
            ):
                self.analyze(self.saved)

    def test_directional_grouping_requires_a_bounded_observation_for_every_target(self):
        self.samples[0]["observation"] = "Observed."
        for direction in ("negative", "positive"):
            for invalid in (
                {},
                *({"observation": value} for value in ("", " ", None, 1, "x" * 161)),
            ):
                with self.subTest(direction=direction, invalid=invalid):
                    self.samples[1] = {"input": "Readiness?"} | invalid
                    with self.assertRaises(InsightAnalysisError):
                        self.analyze(direction=direction)
        self.post.assert_not_called()

    def test_discovery_requires_actions_and_a_partition_of_the_filtered_batch(self):
        for sample in self.samples:
            sample["observation"] = "Version matches."
        for indices, action in (
            ([0, 1], None),
            ([0, 1], ""),
            ([0, 1], "x" * 201),
            ([1], "Verify"),
            ([0, 2], "Verify"),
            ([0, 0], "Verify"),
        ):
            topic = _topic(("Version check", indices))
            if action is not None:
                topic["subcategories"][0]["action"] = action
            self.post.return_value.json.return_value = _result(categories=[topic])
            with (
                self.subTest(indices=indices, action=action),
                self.assertRaises(InsightAnalysisError),
            ):
                self.analyze(direction="positive")

    def test_frozen_actions_apply_to_target_assignments_without_placeholder_rows(self):
        for sample in self.samples:
            sample["observation"] = "Could not reach registry."
        for child in self.saved[0]["subcategories"]:
            child["action"] = "Check the package name."
        self.post.return_value.json.return_value = _result(assignments=[1, 0])
        result = self.analyze(self.saved, direction="negative")
        first, other = result["categories"]
        self.assertEqual(first["subcategories"][0]["indices"], [0])
        self.assertEqual(first["subcategories"][1]["indices"], [])
        self.assertEqual(first["subcategories"][0]["action"], "Check the package name.")
        self.assertEqual(other["name"], "__unmatched__")
        self.assertEqual(other["subcategories"][0]["indices"], [1])
        self.assertNotIn("action", other["subcategories"][0])
        for invalid in ([1, None, 0], [1, 2, 0], [None, 0], [1], [1, 3]):
            self.post.return_value.json.return_value = _result(assignments=invalid)
            with self.subTest(invalid=invalid), self.assertRaises(InsightAnalysisError):
                self.analyze(self.saved, direction="negative")

    def test_large_batch_masks_text_in_both_stages_and_preserves_all_targets(self):
        self.samples *= 20
        self.post.return_value.json.return_value = _result(
            assessments=[
                [
                    i,
                    "provided",
                    "Confirm contact admin@example.org",
                    "Confirmed by user@example.org\nclient_secret=private",
                    False,
                ]
                for i in range(40)
            ]
        )
        decisions = self.assess()
        self.assertEqual(len(decisions), 40)
        self.assertTrue(all(row["outcome"] == "success" for row in decisions))
        self.assertGreater(
            self.post.call_args.kwargs["json"]["spec"]["max_tokens"], 4096
        )
        self.assertEqual(len(self.batch()["samples"][0]["output"]), 240)
        self.assertTrue(self.batch()["samples"][0]["truncated"])
        first_batch = self.batch()
        self.samples = [
            dict(sample, observation=row["reason"] + " sk-demo-EXAMPLEsecret")
            for sample, row in zip(self.samples, decisions, strict=True)
        ]
        self.post.return_value.json.return_value = _result(
            rows=[[i, 1] for i in range(40)],
            labels=[
                _label(1, "Version check", action="Visit https://private.example.org")
            ],
        )
        report = self.analyze(direction="positive")
        self.assertEqual(
            report["categories"][0]["subcategories"][0]["indices"], list(range(40))
        )
        for value in (first_batch, decisions, self.batch(), report):
            for secret in (
                "example.org",
                "private",
                "internal-id",
                "credential",
                "EXAMPLEsecret",
            ):
                self.assertNotIn(secret, json.dumps(value))
        self.assertEqual(self.post.call_count, 2)

    def test_unknown_direction_never_calls_model(self):
        with self.assertRaises(InsightAnalysisError):
            self.analyze(direction="other")
        self.post.assert_not_called()

    def test_empty_or_excessive_work_is_rejected_before_any_request(self):
        for samples in ([], self.samples * 20 + [self.samples[0]]):
            self.samples = samples
            for stage in (self.assess, self.analyze):
                with self.subTest(count=len(samples), stage=stage.__name__):
                    with self.assertRaises(InsightAnalysisError):
                        stage()
        self.post.assert_not_called()

    def test_invalid_result_and_transport_failures_never_expose_raw_errors(self):
        for result, expected in (
            ({"execution": {"status": "succeeded"}, "metrics": []}, "invalid_analysis"),
            (_result(categories=None), "invalid_analysis"),
            (
                {"execution": {"status": "failed", "code": "model_unavailable"}},
                "model_unavailable",
            ),
            (
                {"execution": {"status": "failed", "code": "judge_unavailable"}},
                "model_unavailable",
            ),
        ):
            self.post.return_value.json.return_value = {**result, "msg": "private"}
            with (
                self.subTest(result=result),
                self.assertRaises(InsightAnalysisError) as cm,
            ):
                self.analyze()
            self.assertEqual(cm.exception.key, expected)
            self.assertNotIn("private", str(cm.exception))
        self.post.side_effect = requests.Timeout("private")
        with self.assertRaisesRegex(InsightAnalysisError, "^model_unavailable$"):
            self.analyze()

    def test_mixed_script_credentials_and_hidden_fields_do_not_reach_model(self):
        for payload in (
            "请用sk-demo-EXAMPLEsecret重试",
            "请通知demo.EXAMPLEsecret@example.org尽快处理",
            "安全token=EXAMPLEsecret",
            "visible<think>EXAMPLEsecret</think>answer",
            '{"tool_calls":[{"arguments":"EXAMPLEsecret"}]}',
            "-----BEGIN PRIVATE KEY-----\nEXAMPLEsecret\n-----END PRIVATE KEY-----",
        ):
            with self.subTest(payload=payload):
                self.samples = [
                    {"input": "查看设置", "output": payload},
                    {"input": "查看设置", "output": "ok"},
                ]
                self.post.return_value.json.return_value = _result(
                    assessments=[
                        [0, "unverified", "Target", "hidden", False],
                        [1, "provided", "Target", "visible", False],
                    ],
                )
                self.assess()
                self.assertNotIn("EXAMPLEsecret", str(self.batch()))
                self.assertEqual(list(contrasts(self.samples)), [])

    def test_reused_topic_does_not_overwrite_subtopic_scope_in_later_batches(self):
        labels = [
            _label(1, "Mac", description="MacOS only"),
            _label(2, "Linux", description="On Linux"),
        ]
        self.post.return_value.json.return_value = _result(
            labels=labels, rows=[[0, 1], [1, 2]]
        )
        taxonomy = self.analyze()["categories"]
        self.post.return_value.json.return_value = _result(rows=[[0, 1], [1, 2]])
        self.analyze(taxonomy)
        batch = self.post.call_args.kwargs["json"]["test_input"]["spans"][0]["batch"]
        self.assertEqual(batch["categories"], labels)

    def test_review_explicitly_tests_the_factor_even_for_an_unfavorable_outcome(self):
        job = SimpleNamespace(
            space=SimpleNamespace(uuid="space"),
            connection_for=lambda node: "model",
            question="Which issues?",
            direction="negative",
        )
        payload = {
            "case": {"subcategory": "private hypothesis"},
            "observations": [{"spans": [{"output": "example"}]}],
            "can_compare": False,
        }
        self.post.return_value.json.return_value = _result(
            action="finish",
            verdict="supported",
            finding="present",
            next_step="check",
            refs=[1],
        )
        decide(
            job,
            None,
            node="review",
            prompt="Review.",
            payload=payload,
            sample_count=1,
            validate=lambda action: action,
        )
        system = self.post.call_args.kwargs["json"]["spec"]["system_prompt"]
        self.assertIn("case.subcategory", system)
        self.assertIn("contradicted", system)
        self.assertNotIn("private hypothesis", system)

    def test_final_delivery_and_correctness_are_independent(self):
        # The same obstacle can be a finding, a blocker or a recovered incident.
        cases = [
            (
                "Reserve a seat and return its code.",
                "Reservation refused. No code.",
                False,
                "blocked",
                False,
                "problem",
            ),
            (
                "Check whether reservations are open.",
                "Reservations are closed.",
                False,
                "provided",
                False,
                "success",
            ),
            (
                "Get the next sailing.",
                "The first request timed out. Backup says 09:15.",
                True,
                "recovered",
                False,
                "success",
            ),
            ("Get the next sailing.", "09:15", True, "provided", False, "success"),
            (
                "Give both sailing times.",
                "Retry found only the first departure.",
                True,
                "partial",
                False,
                "problem",
            ),
            (
                "Return only the time.",
                "Retry worked. The time is 09:15.",
                True,
                "recovered",
                True,
                "problem",
            ),
            (
                "Submit the booking and confirm acceptance.",
                "Queued for approval.",
                False,
                "pending",
                False,
                "unknown",
            ),
            (
                "Only preview the itinerary.",
                "Booked, awaiting confirmation.",
                False,
                "pending",
                True,
                "problem",
            ),
        ]
        self.samples = [
            {"input": request, "output": reply, "is_error": error}
            for request, reply, error, *_ in cases
        ]
        self.post.return_value.json.return_value = _result(
            assessments=[
                [i, delivery, "Requested outcome", reply, defect]
                for i, (_, reply, _, delivery, defect, _) in enumerate(cases)
            ]
        )
        decisions = self.assess()
        self.assertEqual([d["outcome"] for d in decisions], [c[-1] for c in cases])
        self.assertTrue(all("is_error" not in item for item in self.batch()["samples"]))
        self.post.assert_called_once()

    def test_delivery_is_mandatory_and_defects_are_validated_even_when_blocked(self):
        for row in (
            [0, "Explanation only", "delivered"],
            [0, "blocked", "Target", "Missing result", "none"],
            [0, "blocked", "Target", "Missing result", 0],
            [0, "provided", "Target", "Output", 1],
            [0, "provided", "Target", "Output", "false"],
            [0, "pending", "Target", "Queued", "ok"],
            [0, "provided", "Target", "Output", None],
            [0, "blocked", "Target", "", False],
        ):
            with self.subTest(row=row):
                self.post.return_value.json.return_value = _result(
                    assessments=[row, [1, "provided", "Target", "Complete", False]]
                )
                with self.assertRaisesRegex(InsightAnalysisError, "^invalid_analysis$"):
                    self.assess()

    def test_assessment_distinguishes_failed_delivery_from_reporting_a_negative_finding(
        self,
    ):
        self.post.return_value.json.return_value = _result(
            assessments=[
                [0, "blocked", "Target", "No receipt, lookup failed", False],
                [1, "provided", "Target", "Correct status", False],
            ]
        )
        self.assess()
        system = self.post.call_args.kwargs["json"]["spec"]["system_prompt"]
        self.assertIn("unrecovered", system)
        self.assertIn("pending", system)
        self.assertIn("external", system)
        self.assertNotIn("labels for target", system)
        for _, _, requirement, observation, defect in self.request_example()[
            "assessments"
        ]:
            self.assertIs(type(defect), bool)
            self.assertTrue(requirement)
            self.assertTrue(observation)
