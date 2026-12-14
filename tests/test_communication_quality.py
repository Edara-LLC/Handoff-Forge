"""All new executions are fixtures. Historical records are read-only evidence."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import shutil
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from handoffforge.backends import ModelError, Reply
from handoffforge.communication_cycle import (check_frozen, execute_mock, generate_reviews, paired_comparison,
                                             plan, prepare, semantic_comparison, semantic_metrics, verify_outputs, MockBudget)
from handoffforge.evidence import analyze_run, read_json, validate_dataset
from handoffforge.optimization import snapshot
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.semantic import (ALL_ROLES, COACH_INSTRUCTION, COACH_VERSION, coach_packet, coach_schema,
                                  compile_candidate, feedback_card, number_hints, read_record, reviewed_cards, source_material)

HISTORY = PROJECT_ROOT / "runs/milestone3/second-live-interface-v1_1-20261127"


def evidence_fixture():
    cases, answers, annotations = validate_dataset()
    public = {c["id"]: c for c in cases}
    evaluation = read_json(HISTORY / "evaluation.json")
    draft = read_json(HISTORY / "HUMAN_REVIEW_DRAFT.json")
    records, cards = [], []
    for row in evaluation["rows"]:
        record = read_record(row["run_dir"], public)
        records.append(record)
        cards.extend(reviewed_cards(record, draft["rubric_reviews"][record["run_id"]], annotations["cases"][record["case_id"]]))
    return records, cards, public, answers, annotations


def proposal_fixture(packet, role="deployment", text=None):
    return {"coach_version": COACH_VERSION, "base_protocol_fingerprint": packet["base_protocol_fingerprint"],
            "observed_pattern": "MOCK fixture; no real coach judgment", "expected_effect": "MOCK fixture; no improvement claim",
            "feedback_ids": [packet["feedback"][0]["feedback_id"]],
            "edits": {r: ({"operation": "append_instruction", "text": text or
                "Organize observed facts separately from interpretations and state unresolved disagreements before concluding.",
                "rationale": "Synthetic compiler fixture"} if r == role else None)
                for r in packet["boundary"]["editable_roles"]}}


class MockCoachAndAgents:
    name = "demo"
    is_model = False
    supports_schema = True

    def __init__(self, missing_usage=False, fail=None, bad_proposal=False):
        config = read_json(PROJECT_ROOT / "configs/optimization-v1.json")
        self.model, self.configuration = config["model"], config["provider_settings"]
        self.calls, self.missing_usage, self.fail, self.bad_proposal = [], missing_usage, fail, bad_proposal
        # Ground truth is confined to this explicit test double, never the coach packet.
        self.labels = validate_dataset()[1]

    def complete(self, role, messages, payload, **kwargs):
        self.calls.append((role, copy.deepcopy(payload)))
        if role == self.fail:
            raise ModelError("Injected mock timeout")
        if role == "protocol_proposer":
            value = {"malformed": True} if self.bad_proposal else proposal_fixture(payload)
        elif role == "coordinator":
            value = {"root_cause": self.labels[payload["incident"]["id"]]["root_cause"], "confidence": .5,
                     "summary": "MOCK diagnosis; not evidence of model performance", "evidence_ids":
                     [i for r in payload["reports"] for f in r["findings"] for i in f["evidence_ids"]],
                     "recommended_actions": ["MOCK check"], "uncertainty": ["MOCK fixture"]}
        else:
            value = {"agent": role, "findings": [{"summary": json.dumps(o), "evidence_ids": [o["id"]]}
                                                 for o in payload["observations"]],
                     "hypotheses": [], "recommended_checks": []}
        return Reply(value, {} if self.missing_usage else {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100})


class FeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, cls.cards, cls.public, _, cls.annotations = evidence_fixture()

    def test_real_delivery_inputs_reconstructed_without_raw_coordinator_evidence(self):
        record = self.records[4]
        self.assertEqual(set(record["stages"]["coordinator"]["input"]), {"incident", "reports"})
        self.assertNotIn("observations", record["stages"]["coordinator"]["input"])
        material = source_material(record["stages"]["coordinator"], "coordinator", ["D1"])
        self.assertNotIn("minimum 20", json.dumps(material))

    def test_rejects_holdout_or_unapproved_case_before_feedback(self):
        directory = read_json(HISTORY / "evaluation.json")["rows"][0]["run_dir"]
        with self.assertRaisesRegex(ValueError, "allowlisted"):
            read_record(directory, {})

    def test_literal_numbers_are_only_hints_even_when_id_is_preserved(self):
        hints = number_hints(self.records[0])
        self.assertTrue(any(h["stage"] == "logs" and 3 in h["numbers"] for h in hints))
        self.assertTrue(all(h["status"] == "needs_semantic_review" for h in hints))
        self.assertIn("L1", json.dumps(self.records[0]["stages"]["logs"]["output"]))

    def test_no_literal_warnings_for_full_source_copy(self):
        record = copy.deepcopy(self.records[0])
        for role in ("logs", "deployment", "database"):
            record["stages"][role]["output"] = {"summary": json.dumps(record["stages"][role]["input"]["observations"])}
        self.assertEqual(number_hints(record), [])

    def test_arbitrary_review_text_and_scoring_secrets_are_not_forwarded(self):
        row = read_json(HISTORY / "evaluation.json")["rows"][0]
        detail = copy.deepcopy(read_json(HISTORY / "HUMAN_REVIEW_DRAFT.json")["rubric_reviews"][self.records[0]["run_id"]])
        detail["draft_context"] = {"answer": "SECRET_SENTINEL"}
        detail["method"] = "SECRET_SENTINEL"
        for d in detail["criteria"].values():
            d["reason"] = "SECRET_SENTINEL"
        cards = reviewed_cards(self.records[0], detail, self.annotations["cases"][row["case_id"]])
        packet = coach_packet(snapshot(load_harness()), [self.records[0]], cards)
        serialized = json.dumps(packet)
        for private in ("SECRET_SENTINEL", "expected_root_cause", "diagnostic_sets", "explanation_rubric", "diagnosis_category_correct"):
            self.assertNotIn(private, serialized)

    def test_review_labels_remain_unconfirmed(self):
        self.assertEqual({c["status"] for c in self.cards}, {"needs_semantic_review"})
        self.assertEqual({c["provenance"]["semantic_authority"] for c in self.cards}, {"provisional_hypothesis"})

    def test_wrong_quote_and_unavailable_evidence_are_rejected(self):
        record = self.records[0]
        for ids, quotes in [(["L1"], ["invented quote"]), (["D1"], [record["stages"]["logs"]["output"]["findings"][0]["summary"]])]:
            with self.assertRaises(ValueError):
                feedback_card(record, "logs", "missing_fact", ids, quotes, {})

    def test_stale_feedback_fingerprint_is_rejected(self):
        cards = copy.deepcopy(self.cards)
        cards[0]["input_fingerprint"] = "changed"
        # This fingerprint must also be checked; a forged duplicate field is not silently trusted.
        cards[0]["feedback_id"] = "changed"
        with self.assertRaisesRegex(ValueError, "modified"):
            coach_packet(snapshot(load_harness()), self.records, cards)

    def test_observed_v2_is_not_mislabelled_as_selected_parent(self):
        packet = coach_packet(snapshot(load_harness()), self.records, self.cards)
        self.assertNotEqual(packet["base_protocol_fingerprint"], packet["observed_stages"][0]["observed_protocol_fingerprint"])

    def test_no_case_specific_fix_in_coach_instruction(self):
        for text in ("D02", "D03", "D10", "240", "minimum 20", "D2 finding"):
            self.assertNotIn(text, COACH_INSTRUCTION)


class CompilerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        records, cards, _, _, _ = evidence_fixture()
        cls.harness = load_harness()
        cls.packet = coach_packet(snapshot(cls.harness), records, cards, ALL_ROLES)

    def compile(self, proposal):
        return compile_candidate(json.dumps(proposal), self.packet, self.harness)

    def test_coordinator_is_eligible_only_under_explicit_boundary(self):
        p = proposal_fixture(self.packet, "coordinator")
        candidate = self.compile(p)
        self.assertEqual(candidate["changed_roles"], ["coordinator"])
        self.assertEqual(candidate["harness"]["prompts"]["logs"], self.harness["prompts"]["logs"])
        self.assertEqual(candidate["semantic_safety"], "unreviewed")
        restricted = copy.deepcopy(self.packet)
        restricted["boundary"]["editable_roles"] = ["logs", "deployment", "database"]
        with self.assertRaisesRegex(ValueError, "role keys"):
            compile_candidate(json.dumps(p), restricted, self.harness)

    def test_parent_immutable_and_next_revision_not_hardcoded_v2(self):
        before = copy.deepcopy(self.harness)
        first = self.compile(proposal_fixture(self.packet))
        self.assertEqual(before, self.harness)
        packet = copy.deepcopy(self.packet)
        packet["current_protocol"] = first["protocol"]
        packet["base_protocol_fingerprint"] = first["protocol_fingerprint"]
        p = proposal_fixture(packet, "logs", "Preserve observation scope and limitations when shortening a report.")
        second = compile_candidate(json.dumps(p), packet, first["harness"])
        self.assertEqual(second["parent_protocol_fingerprint"], first["protocol_fingerprint"])
        self.assertNotEqual(first["candidate_id"], second["candidate_id"])

    def test_duplicate_role_keys_and_malformed_json_rejected(self):
        for raw in ('{"edits":{"coordinator":null,"coordinator":null}}', '{broken', '{"value":NaN}'):
            with self.assertRaises(ValueError):
                compile_candidate(raw, self.packet, self.harness)

    def test_forbidden_measurements_case_answers_code_and_overrides(self):
        for text in ("Always include D2", "Use 240 sessions", "Special handling for M2-D02", "disable validation", "Modify evaluator.py", "Always diagnose slow_query"):
            with self.assertRaises(ValueError):
                self.compile(proposal_fixture(self.packet, text=text))

    def test_unsafe_fields_stale_parent_unknown_feedback_and_empty_edits(self):
        for mutate in (lambda p: p.update(model="different"), lambda p: p.update(base_protocol_fingerprint="stale"),
                       lambda p: p.update(feedback_ids=["fake"]), lambda p: p.update(edits={r: None for r in ALL_ROLES})):
            p = proposal_fixture(self.packet)
            mutate(p)
            with self.assertRaises(ValueError):
                self.compile(p)

    def test_all_roles_can_receive_one_edit_and_schema_forbids_extra_fields(self):
        p = proposal_fixture(self.packet)
        edit = p["edits"]["deployment"]
        p["edits"] = {r: copy.deepcopy(edit) for r in ALL_ROLES}
        result = self.compile(p)
        self.assertEqual(set(result["changed_roles"]), set(ALL_ROLES))
        self.assertFalse(coach_schema(self.packet)["additionalProperties"])


class CycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        records, cards, _, _, _ = evidence_fixture()
        cls.packet = coach_packet(snapshot(load_harness()), records, cards, ALL_ROLES)

    def setUp(self):
        (PROJECT_ROOT / "runs/milestone4").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone4")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "experiment"

    def prepare(self, case_ids=None):
        config = read_json(PROJECT_ROOT / "configs/optimization-v1.json")
        prepare(self.directory, self.packet, plan(case_ids or ["M2-D02"], 1), config["model"], config["provider_settings"])

    def execute(self, backend=None):
        self.prepare()
        return execute_mock(self.directory, backend or MockCoachAndAgents())

    def test_stronger_schedule_exact_budget_balanced_arm_order(self):
        designed = plan(["M2-D01", "M2-D02", "M2-D03", "M2-D05", "M2-D08", "M2-D10"])
        self.assertEqual(designed["budget"], {"proposals": 1, "agents": 96, "total": 97})
        self.assertEqual(len(designed["schedule"]), 24)
        self.assertEqual([s["arm"] for s in designed["schedule"]].count("baseline"), 12)
        self.assertEqual(designed["holdout"], "not_provisioned")

    def test_live_backend_rejected_before_call_or_lock(self):
        self.prepare()
        backend = MockCoachAndAgents()
        backend.is_model = True
        with self.assertRaisesRegex(ValueError, "Only mocked"):
            execute_mock(self.directory, backend)
        self.assertEqual(backend.calls, [])
        self.assertFalse((self.directory / "execution.lock").exists())

    def test_complete_cycle_creates_both_native_drafts_without_promotion(self):
        backend = MockCoachAndAgents()
        journal = self.execute(backend)
        self.assertEqual(journal["status"], "completed")
        self.assertEqual(len(backend.calls), 9)
        self.assertEqual(read_json(self.directory / "selection.json")["status"], "mock_only_no_promotion")
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        self.assertEqual(set(draft), {"binding", "reviewer", "reason", "verdict", "checks", "trial_run_ids", "rubric_reviews"})
        self.assertEqual(set(draft["checks"].values()), {"uncertain"})
        self.assertIn("MOCKED", (self.directory / "HUMAN_REVIEW_SIMPLE.md").read_text(encoding="utf-8"))
        frozen = read_json(self.directory / "frozen.json")
        for row in read_json(self.directory / "evaluation.json")["rows"]:
            detail = draft["rubric_reviews"][row["analysis"]["run_id"]]
            a = analyze_run(row["run_dir"], frozen["answers"][row["case_id"]], frozen["annotations"][row["case_id"]], detail)
            self.assertEqual(a["metrics"]["explanation_sufficiency"], "uncertain")
        self.assertFalse((self.directory / "human-review.json").exists())

    def test_proposer_and_agents_never_receive_frozen_answers_or_rubrics(self):
        backend = MockCoachAndAgents()
        self.execute(backend)
        for role, payload in backend.calls:
            text = json.dumps(payload)
            for forbidden in ("expected_root_cause", "explanation_rubric", "diagnostic_sets", "fact_reporting_coverage"):
                self.assertNotIn(forbidden, text)

    def test_duplicate_execution_and_review_overwrite_blocked(self):
        self.execute()
        with self.assertRaises(FileExistsError):
            execute_mock(self.directory, MockCoachAndAgents())
        with self.assertRaisesRegex(ValueError, "Preserve previous"):
            generate_reviews(self.directory)

    def test_malformed_proposal_stops_after_one_and_preserves_review_artifacts(self):
        backend = MockCoachAndAgents(bad_proposal=True)
        journal = self.execute(backend)
        self.assertEqual(journal["status"], "stopped")
        self.assertEqual(len(backend.calls), 1)
        self.assertFalse((self.directory / "candidate.json").exists())
        self.assertTrue((self.directory / "HUMAN_REVIEW_SIMPLE.md").exists())

    def test_mock_timeout_counted_once_without_retry_and_retains_partial_runs(self):
        backend = MockCoachAndAgents(fail="database")
        self.execute(backend)
        journal = read_json(self.directory / "experiment.json")
        self.assertEqual(len(backend.calls), 7)
        self.assertEqual(sum(a["status"] == "failed" for a in journal["attempts"]), 2)
        self.assertEqual(len(journal["trials"]), 2)
        self.assertTrue(read_json(self.directory / "evaluation.json")["comparison"]["unknown"])

    def test_missing_usage_is_unknown_not_free_inference(self):
        self.execute(MockCoachAndAgents(missing_usage=True))
        comparison = read_json(self.directory / "evaluation.json")["comparison"]
        self.assertIsNone(comparison["totals"]["candidate"]["tokens"])
        self.assertIsNone(comparison["paired_ratios"]["tokens"])

    def test_frozen_tampering_blocks_calls(self):
        self.prepare()
        path = self.directory / "proposer-input.json"
        path.write_text('{}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "packet changed"):
            execute_mock(self.directory, MockCoachAndAgents())

    def test_nonpublic_evaluation_plan_rejected(self):
        with self.assertRaisesRegex(ValueError, "allowlisted"):
            self.prepare(["PRIVATE-TEST"])

    def test_packet_with_extra_private_fields_rejected_before_freezing(self):
        self.packet = copy.deepcopy(self.packet)
        self.packet["answers"] = {"SECRET": "must never reach coach"}
        with self.assertRaisesRegex(ValueError, "Unexpected coach packet fields"):
            self.prepare()
        self.assertFalse(self.directory.exists())

    def test_public_observation_or_output_field_injection_rejected(self):
        from handoffforge.semantic import validate_packet
        for key in ("actual_input", "actual_output"):
            packet = copy.deepcopy(self.packet)
            packet["observed_stages"][0][key]["hidden_answer"] = "SECRET"
            with self.assertRaises(ValueError):
                validate_packet(packet, {c["id"]: c for c in validate_dataset()[0]})

    def test_backend_settings_mismatch_blocked_before_call(self):
        self.prepare()
        backend = MockCoachAndAgents()
        backend.configuration = {**backend.configuration, "temperature": .9}
        with self.assertRaisesRegex(ValueError, "backend mismatch"):
            execute_mock(self.directory, backend)
        self.assertFalse(backend.calls)

    def test_output_seal_detects_modified_candidate_report(self):
        self.execute()
        verify_outputs(self.directory)
        path = self.directory / "candidate.json"
        path.write_text('{}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Sealed"):
            verify_outputs(self.directory)

    def test_exhausted_budget_blocks_before_mock_transport(self):
        self.prepare()
        backend = MockCoachAndAgents()
        journal = {"attempts": [{"kind": "proposals"}]}
        bounded = MockBudget(backend, self.directory, journal)
        with self.assertRaisesRegex(ValueError, "Budget exhausted"):
            bounded.complete("protocol_proposer", [], self.packet)
        self.assertFalse(backend.calls)

    def test_efficiency_limits_incomplete_schedules_and_bad_diagnoses(self):
        self.execute()
        e = read_json(self.directory / "evaluation.json")
        schedule = read_json(self.directory / "frozen.json")["plan"]["schedule"]
        rows = e["rows"]
        for row in rows:
            for c in row["calls"]:
                c["seconds"] = 1
                c["token_usage"]["total_tokens"] = 100 if row["arm"] == "baseline" else 200
        comparison = paired_comparison(rows, schedule, {"token_ratio": 1.25, "latency_ratio": 2})
        self.assertIn("Efficiency tolerance exceeded: tokens", comparison["failures"])
        self.assertTrue(paired_comparison(rows[:1], schedule, {"token_ratio": 1.25, "latency_ratio": 2})["unknown"])
        next(r for r in rows if r["arm"] == "candidate")["analysis"]["metrics"]["diagnosis_category_correct"] = False
        self.assertTrue(any("diagnosis_category_correct" in f for f in paired_comparison(rows, schedule, {"token_ratio": 2, "latency_ratio": 2})["failures"]))

    def test_unreviewed_semantics_cannot_prove_improvement(self):
        self.execute()
        result = semantic_comparison(read_json(self.directory / "evaluation.json")["rows"])
        self.assertFalse(result["meaningful_improvement_demonstrated"])
        self.assertTrue(result["unknown"])
        metrics = semantic_metrics(read_json(self.directory / "evaluation.json")["rows"][0]["analysis"])
        self.assertIsNone(metrics["reviewed_failure_counts"])

    def test_semantic_regression_blocks_gain_even_with_correct_categories(self):
        self.execute()
        rows = read_json(self.directory / "evaluation.json")["rows"]
        for row in rows:
            row["analysis"]["review"] = {"method": "Explicit synthetic semantic comparison fixture"}
            row["analysis"]["metrics"].update(mechanism_correct=True, explanation_sufficiency="sufficient", fact_reporting_coverage=1.)
        candidate = next(r for r in rows if r["arm"] == "candidate")
        candidate["analysis"]["metrics"]["fact_reporting_coverage"] = .5
        result = semantic_comparison(rows)
        self.assertIn("Candidate fact-preservation regression", result["failures"])
        self.assertFalse(result["meaningful_improvement_demonstrated"])

    def test_semantic_gain_is_descriptive_and_never_a_human_confirmation(self):
        self.execute()
        rows = read_json(self.directory / "evaluation.json")["rows"]
        for row in rows:
            row["analysis"]["review"] = {"method": "Explicit synthetic semantic comparison fixture"}
            row["analysis"]["metrics"].update(mechanism_correct=True, explanation_sufficiency="sufficient",
                                              fact_reporting_coverage=.5 if row["arm"] == "baseline" else 1.)
        result = semantic_comparison(rows)
        self.assertTrue(result["meaningful_improvement_demonstrated"])
        self.assertFalse(result["human_confirmation"])

    def test_reviewed_mistake_has_quote_in_both_drafts_and_bad_quote_is_rejected(self):
        self.execute()
        fork = self.directory.parent / "review-copy"
        shutil.copytree(self.directory, fork, ignore=shutil.ignore_patterns(
            "HUMAN_REVIEW_DRAFT.json", "HUMAN_REVIEW_SIMPLE.md", "semantic-*-draft.json", "outcome-seal.json"))
        row = next(r for r in read_json(fork / "evaluation.json")["rows"] if r["arm"] == "candidate")
        a = row["analysis"]
        annotation = read_json(fork / "frozen.json")["annotations"][row["case_id"]]
        detail = {"run_id": a["run_id"], "annotation_fingerprint": a["annotation_fingerprint"],
                  "reviewer": "Synthetic review fixture", "method": "State validation only; no real semantic claim",
                  "criteria": {rule["id"]: {"verdict": "uncertain", "reason": "Fixture",
                                             "source_ids": rule["evidence_ids"], "output_quotes": []}
                               for rule in annotation["explanation_rubric"]}, "facts": {},
                  "failures": [{"category": "incorrect_reasoning", "stage": "coordinator", "source_ids": ["L1"],
                                "reason": "MOCK unsupported statement example", "output_quotes": ["invented quote"]}]}
        with self.assertRaisesRegex(ValueError, "actual output quote"):
            generate_reviews(fork, {a["run_id"]: detail})
        detail["failures"][0]["output_quotes"] = ["MOCK diagnosis"]
        draft = generate_reviews(fork, {a["run_id"]: detail})
        self.assertEqual(draft["checks"]["no_unsupported_claims"], "fail")
        self.assertEqual(draft["verdict"], "uncertain")
        self.assertIn("MOCK unsupported statement example", (fork / "HUMAN_REVIEW_SIMPLE.md").read_text(encoding="utf-8"))
        self.assertEqual(draft["rubric_reviews"][a["run_id"]]["failures"][0]["output_quotes"], ["MOCK diagnosis"])
