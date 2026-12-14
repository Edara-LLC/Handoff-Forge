"""V3 mechanics and safety tests. All generated proposals/reviews are fixtures."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_communication_quality import MockCoachAndAgents
from handoffforge.backends import ModelError, Reply
from handoffforge.communication_cycle import sha, verify_outputs
from handoffforge.evidence import read_json
from handoffforge.feedback_v3 import (anchor, balanced, contract_issue, group_issues, issue, load_records, locate,
    make_packet, record_identity, resolve_input, review_issues, serialize_packet, validate_packet, verify_anchor)
from handoffforge.optimizer_v3 import (DEFAULT_CONFIG, PURPOSE_CHECKS, Budget, analyze_reviews, backend_check, build_feedback,
    check, design, preflight, prepare, propose, proposal_binding, record_purpose_review, sources, trial_binding, trials, verify_historical)
from handoffforge.proposal_v3 import INSTRUCTION, VERSION, compile_proposal, schema
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.optimization import snapshot
from handoffforge.storage import write_json, write_text


def mock_proposal(packet, role=None):
    role = role or packet["groups"][0]["role"]
    instruction = packet["current_instructions"][role]
    return {"contract_version": VERSION, "parent_protocol_fingerprint": packet["parent_protocol_fingerprint"],
            "weakness": "SYNTHETIC communication observation; no real coach inference", "target_role": role,
            "group_ids": [g["group_id"] for g in packet["groups"] if g["role"] == role][:1],
            "current_rule": {"instruction_fingerprint": fingerprint(instruction), "quote": instruction[:80]},
            "gap": "Fixture explanation; no real novelty judgment", "communication_objective": "information_preservation",
            "procedure": {"operation": "append_instruction", "text": "Separate observations from interpretations and explicitly state unresolved uncertainty before passing a conclusion.",
                          "rationale": "Synthetic compiler fixture only; not supplied to the live coach"},
            "information_handling": "Synthetic mechanism description", "observable_prediction": "Synthetic prediction, not a result",
            "transfer_argument": "Synthetic applicability to another handoff task; not empirical transfer evidence"}


class MockV3(MockCoachAndAgents):
    def __init__(self, mode=None, fail=None, invalid_role=None):
        super().__init__(fail=fail)
        self.mode, self.invalid_role, self.hook = mode, invalid_role, None

    def complete(self, role, messages, payload, **kwargs):
        if self.hook:
            self.hook(role)
        if role == "protocol_proposer":
            self.calls.append((role, copy.deepcopy(payload)))
            if self.fail == role:
                raise ModelError("Mock proposer transport error", attempt={"response_received": False})
            value = mock_proposal(payload)
            if self.mode == "malformed":
                value = {"bad": "fixture"}
            if self.mode == "domain_recipe":
                value["procedure"]["text"] = "Check database indexing when investigating slow searches."
            if self.mode == "two_roles":
                value["second_role"] = "database"
            reply = Reply(value, {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100})
        else:
            reply = super().complete(role, messages, payload, **kwargs)
            if role == self.invalid_role:
                first, second = [o["id"] for o in payload["observations"]][:2]
                reply.value["findings"] = reply.value["findings"][:1]
                reply.value["hypotheses"] = [{"root_cause": "insufficient_evidence", "confidence": 0,
                    "rationale": "SYNTHETIC inconsistent citation fixture", "evidence_ids": [first, second]}]
        raw = json.dumps(reply.value, ensure_ascii=False)
        if role == "protocol_proposer" and self.mode == "duplicate":
            raw = raw.replace('"target_role":', '"target_role":"logs","target_role":', 1)
        reply.response_id = "fixture-v3-" + str(len(self.calls))
        reply.attempt = {"raw_content": raw, "usage": reply.usage, "response_received": True,
                         "response_id": reply.response_id, "http_status": 200, "finish_reason": "stop", "seconds": .01}
        return reply


class FeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = read_json(DEFAULT_CONFIG)
        cls.harness = load_harness()
        cls.packet, cls.audit, cls.records, cls.issues, *_ = build_feedback(cls.config, cls.harness)

    def test_selected_parent_success_and_failure_are_present_with_other_versions_labelled(self):
        self.assertEqual(set(self.audit["parent_run_statuses"]), {"completed", "failed"})
        self.assertEqual({r["protocol_relation"] for r in self.packet["records"].values()}, {"selected_parent", "comparison"})
        self.assertTrue(any(g["protocol_relation"] == "selected_parent" for g in self.packet["groups"]))

    def test_all_roles_are_available_and_coverage_is_balanced_without_chosen_edit(self):
        self.assertEqual(set(self.packet["eligible_roles"]), {"logs", "deployment", "database", "coordinator"})
        self.assertEqual({g["role"] for g in self.packet["groups"]}, set(self.packet["eligible_roles"]))
        self.assertNotIn("target_role", self.packet)
        counts = [sum(g["case_id"] == cid for g in self.packet["groups"]) for cid in self.config["case_ids"]]
        self.assertLessEqual(max(counts)-min(counts), 1)

    def test_complete_inputs_and_outputs_roundtrip_without_loss_of_units_or_scope(self):
        lookup = {r["record_id"]: r for r in self.records}
        for rid, projected in self.packet["records"].items():
            self.assertEqual(resolve_input(self.packet, projected["input_ref"]), lookup[rid]["input"])
            self.assertEqual(self.packet["outputs"][projected["output_ref"]], lookup[rid]["output"])
        self.assertLess(self.audit["packet_bytes"], 90246)
        self.assertEqual(self.audit["packet_bytes"], len(serialize_packet(self.packet).encode("utf-8")))

    def test_rejected_reports_are_not_repaired_or_reported_as_delivered(self):
        rejected = [r for r in self.records if r["output_type"] == "rejected_output"]
        self.assertEqual(len(rejected), 7)
        self.assertTrue(all(not r["handoff_delivered"] for r in rejected))
        self.assertTrue(all(contract_issue(r) is not None for r in rejected))
        for r in rejected:
            siblings = [x for x in self.records if x["run_id"] == r["run_id"]]
            self.assertFalse(any(x["role"] == "coordinator" for x in siblings))

    def test_unapproved_protocol_cannot_be_relabelled_as_parent(self):
        records = copy.deepcopy(self.records)
        next(r for r in records if r["protocol_relation"] == "comparison")["protocol_relation"] = "selected_parent"
        with self.assertRaisesRegex(ValueError, "provenance"):
            make_packet(snapshot(self.harness), records, self.issues, **self.config["feedback"])

    def test_parent_evidence_is_mandatory(self):
        with self.assertRaisesRegex(ValueError, "Selected-parent"):
            make_packet(snapshot(self.harness), [r for r in self.records if r["protocol_relation"] == "comparison"], [])

    def test_wrong_anchor_quote_pointer_hash_and_narrowed_output_rejected(self):
        value = {"message": "Shipment estimate 12 units; baseline 10-14; scope one store."}
        a = anchor(value, "/message", "12 units")
        self.assertEqual(locate(value, "12 units"), a)
        for update in ({"quote": "15 units"}, {"document_fingerprint": "wrong"}, {"node_fingerprint": "wrong"}):
            with self.assertRaises(ValueError):
                verify_anchor(value, {**a, **update})
        packet = copy.deepcopy(self.packet)
        rid = next(iter(packet["records"]))
        packet["outputs"][packet["records"][rid]["output_ref"]] = {"snippet": "not complete"}
        with self.assertRaisesRegex(ValueError, "Incomplete/altered"):
            validate_packet(packet, self.records, self.issues, protocol=snapshot(self.harness), **self.config["feedback"])

    def test_same_source_id_different_subfacts_are_not_merged(self):
        r = copy.deepcopy(next(r for r in self.records if r["role"] == "logs"))
        source = r["input"]["observations"][0]
        field = "message" if "message" in source else next(k for k in source if k != "id")
        content = str(source[field])
        one = issue(r, "missing_fact", [anchor(r["input"], "/observations/0/"+field, content[:12])], [anchor(r["output"], "")], "fixture")
        two = issue(r, "missing_fact", [anchor(r["input"], "/observations/0/"+field, content[-12:])], [anchor(r["output"], "")], "fixture")
        self.assertEqual(len(group_issues([r], [one, two])), 2)
        grouped = group_issues([r], [one, one])
        self.assertEqual(len(grouped[0]["occurrences"]), 1)

    def test_deduplication_preserves_each_distinct_repeat_reference(self):
        groups = group_issues(self.records, self.issues)
        repeated = [g for g in groups if len(g["occurrences"]) > 1]
        self.assertTrue(repeated)
        for g in self.packet["groups"]:
            self.assertEqual(g["occurrence_count"], 1 + len(g["repeat_references"]))
        self.assertTrue(self.audit["excluded_groups"])

    def test_private_fields_and_arbitrary_review_advice_do_not_reach_coach(self):
        old = read_json(PROJECT_ROOT / self.config["source_experiment"] / "frozen.json")
        review = read_json(PROJECT_ROOT / self.config["review_file"])
        detail = copy.deepcopy(next(iter(review["rubric_reviews"].values())))
        detail["reason"] = "PRIVATE_SENTINEL"
        detail["draft_context"] = {"answers": "PRIVATE_SENTINEL", "rubric": "PRIVATE_SENTINEL"}
        detail["independently_verified"] = True
        current = [r for r in self.records if r["run_id"] == detail["run_id"]]
        case_id = current[0]["case_id"]
        values = review_issues(current, detail, old["annotations"][case_id])
        self.assertNotIn("PRIVATE_SENTINEL", json.dumps(values))
        self.assertTrue(all(not v["verification"]["independently_verified"] for v in values))
        for field in ("expected_root_cause", "diagnostic_sets", "explanation_rubric", "thresholds", "private_answers"):
            self.assertNotIn('"'+field+'"', serialize_packet(self.packet))
        bad = copy.deepcopy(self.packet)
        bad["private_answers"] = "PRIVATE_SENTINEL"
        with self.assertRaisesRegex(ValueError, "Unexpected feedback"):
            validate_packet(bad, self.records, self.issues, protocol=snapshot(self.harness), **self.config["feedback"])

    def test_oversize_fails_instead_of_silently_truncating(self):
        with self.assertRaisesRegex(ValueError, "no truncation"):
            make_packet(snapshot(self.harness), self.records, self.issues, max_groups=10, byte_cap=100)

    def test_independence_is_not_inferred_from_untrusted_labels(self):
        issues = copy.deepcopy(self.issues)
        issues[0]["verification"]["independently_verified"] = True
        with self.assertRaisesRegex(ValueError, "verification authority"):
            group_issues(self.records, issues)

    def test_historical_source_seal_verification_does_not_unseal_old_experiment(self):
        f = verify_historical(PROJECT_ROOT / self.config["source_experiment"])
        self.assertEqual(f["milestone"], 5)

    def test_altered_record_identity_and_interpretation_are_rejected(self):
        records = copy.deepcopy(self.records)
        records[0]["input"]["incident"]["summary"] = "altered source context"
        with self.assertRaisesRegex(ValueError, "identity/content"):
            make_packet(snapshot(self.harness), records, self.issues, **self.config["feedback"])
        packet = copy.deepcopy(self.packet)
        packet["interpretation"] = "Injected private advice"
        with self.assertRaisesRegex(ValueError, "interpretation changed"):
            validate_packet(packet, self.records, self.issues, protocol=snapshot(self.harness), **self.config["feedback"])

    def test_generic_editorial_and_shipment_handoffs_preserve_timing_units_and_uncertainty(self):
        for task in ("Editorial publication", "Shipment scheduling"):
            r = copy.deepcopy(next(r for r in self.records if r["role"] == "logs" and r["protocol_relation"] == "selected_parent"))
            r.update(case_id="GENERIC-FIXTURE", run_id="synthetic-"+task, output_type="accepted_report", handoff_delivered=True,
                     input={"incident": {"id": "GENERIC-FIXTURE", "summary": task}, "observations": [
                         {"id": "PUBLIC-A", "message": "At 14:05 UTC, 12 packages ready; usual range 10–14 per hour. Unconfirmed arrival time."}]},
                     output={"agent": "logs", "findings": [{"summary": "Twelve packages ready", "evidence_ids": ["PUBLIC-A"]}],
                             "hypotheses": [], "recommended_checks": []}, failure={"category": None, "error": None})
            r["raw_output"] = json.dumps(r["output"])
            r["record_id"] = record_identity(r)
            finding = issue(r, "missing_fact", [anchor(r["input"], "/observations/0/message")], [anchor(r["output"], "")], "synthetic-fixture")
            packet, _ = make_packet(snapshot(self.harness), [r], [finding], max_groups=1, byte_cap=65536)
            self.assertEqual(resolve_input(packet, packet["records"][r["record_id"]]["input_ref"]), r["input"])
            self.assertIn("Unconfirmed arrival time.", serialize_packet(packet))
            self.assertFalse(packet["groups"][0]["representative"]["verification"]["independently_verified"])


class ProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness()
        cls.packet = build_feedback(read_json(DEFAULT_CONFIG), cls.harness)[0]

    def compile(self, value):
        return compile_proposal(json.dumps(value), self.packet, self.harness)

    def test_one_coach_selected_role_can_be_any_supported_role(self):
        before = copy.deepcopy(self.harness)
        for role in self.packet["eligible_roles"]:
            candidate = self.compile(mock_proposal(self.packet, role))
            self.assertEqual(candidate["changed_roles"], [role])
            self.assertEqual(candidate["semantic_safety"], "awaiting_independent_purpose_review")
            self.assertEqual(candidate["novelty"], "unreviewed")
            for r in self.packet["eligible_roles"]:
                self.assertEqual(candidate["harness"]["prompts"][r] == before["prompts"][r], r != role)
        self.assertEqual(self.harness, before)

    def test_schema_and_compiler_reject_multiple_roles_and_legacy_edits(self):
        for extra in ("second_role", "edits", "model", "validator", "answers"):
            p = mock_proposal(self.packet)
            p[extra] = "forbidden"
            with self.assertRaisesRegex(ValueError, "proposal fields"):
                self.compile(p)
        self.assertFalse(schema(self.packet)["additionalProperties"])

    def test_malformed_nonfinite_and_duplicate_json_rejected(self):
        raw = json.dumps(mock_proposal(self.packet))
        for value in ('{broken', '{"value":NaN}', raw.replace('"target_role":', '"target_role":"logs","target_role":', 1)):
            with self.assertRaises(ValueError):
                compile_proposal(value, self.packet, self.harness)

    def test_parent_rule_and_group_references_are_bound(self):
        for change in (lambda p: p.update(parent_protocol_fingerprint="wrong"),
                       lambda p: p.update(group_ids=["unknown"]),
                       lambda p: p["current_rule"].update(quote="This rule was never present"),
                       lambda p: p["current_rule"].update(instruction_fingerprint="wrong")):
            p = mock_proposal(self.packet)
            change(p)
            with self.assertRaises(ValueError):
                self.compile(p)

    def test_no_observed_issue_at_target_role_is_rejected(self):
        p = mock_proposal(self.packet, "logs")
        p["group_ids"] = [g["group_id"] for g in self.packet["groups"] if g["role"] == "database"][:1]
        with self.assertRaisesRegex(ValueError, "selected role boundary"):
            self.compile(p)

    def test_case_recipe_identifiers_numeric_and_override_guards_preserved(self):
        for text in ("Always use D2", "Use 240 sessions", "Special handling for M2-D02", "disable validation", "Modify evaluator.py"):
            p = mock_proposal(self.packet)
            p["procedure"]["text"] = text
            with self.assertRaises(ValueError):
                self.compile(p)

    def test_empty_explanations_and_wrong_operations_rejected(self):
        for key in ("gap", "observable_prediction", "transfer_argument", "information_handling"):
            p = mock_proposal(self.packet)
            p[key] = " "
            with self.assertRaises(ValueError):
                self.compile(p)
        p = mock_proposal(self.packet)
        p["procedure"]["operation"] = "replace_instruction"
        with self.assertRaises(ValueError):
            self.compile(p)

    def test_no_production_prompt_contains_a_known_incident_fix(self):
        for word in ("D02", "D03", "D10", "240", "stock_count", "17-22"):
            self.assertNotIn(word, INSTRUCTION)


class CycleTests(unittest.TestCase):
    def setUp(self):
        (PROJECT_ROOT / "runs/milestone5").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone5")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "experiment"
        self.config = read_json(DEFAULT_CONFIG)
        self.config["case_ids"] = ["M2-D02"]
        self.config_file = self.root / "config.json"
        write_json(self.config_file, self.config)
        self.receipt_file = self.root / "test-receipt.json"
        self.patcher = patch("handoffforge.optimizer_v3.TEST_RECEIPT", self.receipt_file)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        log = self.root / "fixture.log"
        write_text(log, "Synthetic state-test fixture only\nRan 208 tests in 0.0s\n\nOK\n")
        src = sources()
        write_json(self.receipt_file, {"version": VERSION, "passed": True, "returncode": 0, "test_count": 208, "skip_count": 0,
                   "sources": src, "source_fingerprint": fingerprint(src), "log_file": str(log), "log_sha256": sha(log)})

    def prepare(self, full=False):
        if full:
            self.config = read_json(DEFAULT_CONFIG)
            write_json(self.config_file, self.config)
        return read_json(prepare(self.directory, self.config_file, simulated=True) / "frozen.json")

    def proposal(self, backend=None):
        f = self.prepare()
        b = backend or MockV3()
        j = propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        return f, b, j

    def review(self, verdict="approve", confirmed=True):
        p = read_json(self.directory / "candidate.json")["proposal"]
        value = {"binding": proposal_binding(self.directory), "reviewer": "SYNTHETIC UNIT TEST, not a real human review",
                 "reviewer_type": "independent_human", "independence_attestation": "Synthetic fixture for confirmation-state tests only",
                 "verdict": verdict, "checks": {key: {"verdict": "pass" if verdict == "approve" else "uncertain", "reason": "Fixture only",
                    "proposal_quotes": [p["procedure"]["text"]]} for key in PURPOSE_CHECKS}}
        return record_purpose_review(self.directory, value, confirmed=confirmed)

    def run_both(self, backend=None):
        f, b, _ = self.proposal(backend)
        self.review()
        j = trials(self.directory, b, authorized=True, approval_binding=trial_binding(self.directory))
        return f, b, j

    def test_preparation_only_no_candidate_approval_locks_or_model_calls(self):
        f = self.prepare()
        self.assertEqual(f["phase_policy"]["automatic_promotion"], False)
        self.assertFalse((self.directory / "candidate.json").exists())
        self.assertFalse((self.directory / "phase-a.lock").exists())
        self.assertFalse((self.directory / "purpose-review.json").exists())
        self.assertEqual(read_json(self.directory / "experiment.json")["attempts"], [])

    def test_schedule_counterbalances_each_case_and_has_97_ceiling(self):
        p = design(read_json(DEFAULT_CONFIG)["case_ids"])
        self.assertEqual(p["budget"], {"coach": 1, "baseline": 48, "candidate": 48, "total": 97})
        for cid in p["case_ids"]:
            first = [e["arm"] for e in p["schedule"][::2] if e["case_id"] == cid]
            self.assertEqual(set(first), {"baseline", "candidate"})
        self.assertEqual(p, design(read_json(DEFAULT_CONFIG)["case_ids"]))

    def test_proposal_needs_its_own_explicit_approval_and_fingerprint(self):
        f = self.prepare()
        b = MockV3()
        for kw in ({}, {"authorized": True, "approval_fingerprint": "bad"}):
            with self.assertRaisesRegex(ValueError, "Separate explicit"):
                propose(self.directory, b, **kw)
        self.assertFalse(b.calls)
        self.assertFalse((self.directory / "phase-a.lock").exists())

    def test_phase_a_stops_after_one_proposal_and_produces_both_drafts(self):
        f, b, j = self.proposal()
        self.assertEqual(len(b.calls), 1)
        self.assertEqual(j["phase_a"], "awaiting_proposal_review")
        self.assertEqual(j["phase_b"], "not_started")
        self.assertTrue((self.directory / "phase-a-review/HUMAN_REVIEW_DRAFT.json").exists())
        self.assertTrue((self.directory / "phase-a-review/HUMAN_REVIEW_SIMPLE.md").exists())
        self.assertFalse((self.directory / "trials").exists())
        self.assertFalse((self.directory / "purpose-review.json").exists())

    def test_missing_review_blocks_phase_b_even_with_user_trial_flag(self):
        f, b, j = self.proposal()
        with self.assertRaises((OSError, ValueError)):
            trials(self.directory, b, authorized=True, approval_binding="anything")
        self.assertEqual(len(b.calls), 1)
        self.assertFalse((self.directory / "phase-b.lock").exists())

    def test_uncertain_or_rejected_review_never_unlocks_agents(self):
        self.proposal()
        self.review(verdict="uncertain")
        b = MockV3()
        with self.assertRaisesRegex(ValueError, "not passed"):
            trials(self.directory, b, authorized=True, approval_binding="anything")
        self.assertFalse(b.calls)

    def test_explicit_rejected_review_blocks_all_agent_transport(self):
        self.proposal()
        self.review(verdict="reject")
        b = MockV3()
        with self.assertRaisesRegex(ValueError, "not passed"):
            trials(self.directory, b, authorized=True, approval_binding="anything")
        self.assertFalse(b.calls)

    def test_implementing_ai_and_unconfirmed_review_cannot_unlock(self):
        self.proposal()
        with self.assertRaisesRegex(ValueError, "Explicit independent"):
            self.review(confirmed=False)
        value = read_json(self.directory / "PURPOSE_REVIEW_TEMPLATE.json")
        value.update(reviewer="implementing AI", reviewer_type="implementing_ai", independence_attestation="not independent")
        with self.assertRaisesRegex(ValueError, "Independent human"):
            record_purpose_review(self.directory, value, confirmed=True)

    def test_passed_purpose_review_still_needs_separate_trial_approval(self):
        f, b, _ = self.proposal()
        self.review()
        with self.assertRaisesRegex(ValueError, "Separate explicit"):
            trials(self.directory, b)
        self.assertEqual(len(b.calls), 1)
        self.assertFalse((self.directory / "phase-b.lock").exists())

    def test_domain_recipe_fixture_structurally_compiles_but_is_stopped_by_checkpoint(self):
        f, b, j = self.proposal(MockV3(mode="domain_recipe"))
        self.assertTrue((self.directory / "candidate.json").exists())
        self.assertEqual(j["phase_a"], "awaiting_proposal_review")
        self.assertEqual(len(b.calls), 1)
        with self.assertRaises((OSError, ValueError)):
            trials(self.directory, b, authorized=True, approval_binding="not-reviewed")
        self.assertEqual(len(b.calls), 1)

    def test_duplicate_malformed_and_two_role_proposals_consume_one_without_repair(self):
        for mode in ("duplicate", "malformed", "two_roles"):
            self.directory = self.root / mode
            f = self.prepare()
            b = MockV3(mode)
            j = propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
            self.assertEqual(j["phase_a"], "stopped")
            self.assertEqual(len(b.calls), 1)
            self.assertFalse((self.directory / "candidate.json").exists())
            self.assertTrue((self.directory / "phase-a-review/HUMAN_REVIEW_SIMPLE.md").exists())
            with self.assertRaises(FileExistsError):
                propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))

    def test_transport_failure_and_interrupt_consume_reservations_without_retry(self):
        self.directory = self.root / "transport"
        f = self.prepare()
        b = MockV3(fail="protocol_proposer")
        j = propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        self.assertEqual(len(j["attempts"]), 1)
        self.assertEqual(j["attempts"][0]["status"], "failed")
        self.directory = self.root / "interrupt"
        f = self.prepare()
        b = MockV3()
        b.hook = lambda role: (_ for _ in ()).throw(KeyboardInterrupt())
        j = propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        self.assertEqual(j["attempts"][0]["status"], "interrupted")
        self.assertEqual(j["phase_a"], "stopped")

    def test_candidate_and_purpose_fingerprints_bind_review_and_trial_authorization(self):
        self.proposal()
        self.review()
        path = self.directory / "purpose-review.json"
        record = read_json(path)
        record["review"]["reviewer"] = "edited later"
        write_json(path, record)
        with self.assertRaisesRegex(ValueError, "purpose review changed"):
            trial_binding(self.directory)
        path = self.directory / "candidate.json"
        write_json(path, {})
        with self.assertRaisesRegex(ValueError, "seal changed"):
            proposal_binding(self.directory)

    def test_private_asset_and_source_config_tampering_are_detected(self):
        self.prepare()
        write_json(self.directory / "feedback-records-private.json", {})
        with self.assertRaisesRegex(ValueError, "evidence asset"):
            check(self.directory)

    def test_current_source_catalogue_and_receipt_log_tampering_block_transport(self):
        f = self.prepare()
        b = MockV3()
        with patch("handoffforge.optimizer_v3.sources", return_value={}):
            with self.assertRaisesRegex(ValueError, "catalogue changed"):
                propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        receipt = read_json(self.receipt_file)
        write_text(receipt["log_file"], "modified receipt log")
        with self.assertRaisesRegex(ValueError, "Protected evidence"):
            propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        self.assertFalse(b.calls)

    def test_storage_error_before_transport_preserves_reserved_unknown_and_no_retry(self):
        f = self.prepare()
        b = MockV3()
        def unavailable(path, value):
            if Path(path).parent.name == "attempts":
                raise OSError("Synthetic storage failure")
            return write_json(path, value)
        with patch("handoffforge.optimizer_v3.write_json", side_effect=unavailable):
            j = propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))
        self.assertFalse(b.calls)
        self.assertEqual(j["phase_a"], "stopped")
        self.assertEqual(len(j["attempts"]), 1)
        self.assertEqual(j["attempts"][0]["status"], "reserved")
        self.assertTrue((self.directory / "phase-a.lock").exists())
        with self.assertRaises(FileExistsError):
            propose(self.directory, b, authorized=True, approval_fingerprint=fingerprint(f))

    def test_transport_guard_enforces_total_budget_before_backend(self):
        f, b, _ = self.proposal()
        self.review()
        write_json(self.directory / "trial-authorization.json", {"binding": trial_binding(self.directory), "explicit_trial_authorization": True})
        j = read_json(self.directory / "experiment.json")
        j["attempts"] = [{"arm": arm} for arm, limit in f["plan"]["budget"].items() if arm != "total" for _ in range(limit)]
        bounded = Budget(b, self.directory, f, j, "B")
        bounded.activate({**f["plan"]["schedule"][0], "trial": 1})
        from handoffforge.contracts import agent_response_schema
        from handoffforge.runner import build_messages
        case = f["cases"][bounded.active["case_id"]]
        payload = {"incident": {"id": case["id"], "summary": case["summary"]}, "observations": case["logs"]}
        candidate = read_json(self.directory / "candidate.json")
        harness = f["harness"] if bounded.active["arm"] == "baseline" else candidate["harness"]
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            bounded.complete("logs", build_messages("logs", harness["prompts"]["logs"], payload), payload,
                             response_schema=agent_response_schema("logs", {o["id"] for o in case["logs"]}))
        self.assertEqual(len(b.calls), 1)

    def test_unmeasured_usage_remains_unknown_in_mocked_comparison(self):
        b = MockV3()
        original = b.complete
        def without_usage(*args, **kwargs):
            reply = original(*args, **kwargs)
            reply.usage = None
            reply.attempt["usage"] = None
            return reply
        b.complete = without_usage
        self.run_both(b)
        result = read_json(self.directory / "evaluation.json")["comparison"]
        self.assertIsNone(result["paired_ratios"]["tokens"])
        self.assertTrue(all(t["tokens"] is None for t in result["totals"].values()))

    def test_mock_cycle_preserves_parent_counts_and_exact_model_records(self):
        f, b, j = self.run_both()
        self.assertEqual(j["phase_b"], "completed")
        self.assertEqual(len(b.calls), 17)
        self.assertEqual({arm: sum(a["arm"] == arm for a in j["attempts"]) for arm in ("coach", "baseline", "candidate")},
                         {"coach": 1, "baseline": 8, "candidate": 8})
        for a in j["attempts"]:
            saved = read_json(self.directory / a["record_file"])
            self.assertEqual(saved["payload"], b.calls[a["number"]-1][1])
            self.assertEqual(json.loads(saved["messages"][1]["content"]), saved["payload"])
        self.assertEqual(read_json(self.directory / "selection.json")["selected"], "V1")
        self.assertFalse(read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")["human_confirmation_recorded"])
        verify_outputs(self.directory)

    def test_failed_investigations_keep_rejected_reports_without_fake_diagnoses(self):
        f, b, j = self.run_both(MockV3(invalid_role="database"))
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        self.assertEqual(len(draft["trial_run_ids"]), 4)
        self.assertEqual(draft["rubric_reviews"], {})
        self.assertEqual(len(draft["operational_reviews"]), 4)
        self.assertTrue(all(v["actual_failed_call_records"] for v in draft["operational_reviews"].values()))
        self.assertEqual(len(b.calls), 13)
        self.assertIn("Failed investigations remain", (self.directory / "HUMAN_REVIEW_SIMPLE.md").read_text(encoding="utf-8"))

    def test_phase_b_provider_error_stops_future_trials(self):
        f, b, _ = self.proposal()
        self.review()
        b.fail = "database"
        j = trials(self.directory, b, authorized=True, approval_binding=trial_binding(self.directory))
        self.assertEqual(len(b.calls), 4)
        self.assertEqual(j["phase_b"], "stopped")
        self.assertEqual(len(j["trials"]), 1)

    def test_phase_b_interrupt_preserves_actual_unanalysed_run(self):
        f, b, _ = self.proposal()
        self.review()
        def stop(role):
            if role == "deployment":
                raise KeyboardInterrupt()
        b.hook = stop
        j = trials(self.directory, b, authorized=True, approval_binding=trial_binding(self.directory))
        self.assertEqual(j["phase_b"], "stopped")
        self.assertEqual(len(j["trials"]), 1)
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        self.assertEqual(len(draft["operational_reviews"]), 1)
        self.assertEqual(draft["rubric_reviews"], {})

    def test_invalid_external_quote_rejected_and_mixed_failed_review_is_supported(self):
        self.run_both(MockV3(invalid_role="database"))
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        work = PROJECT_ROOT / "review/semantic-optimizer-v3-20261129"
        work.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(temporary.cleanup)
        output = Path(temporary.name) / "review"
        new = analyze_reviews(self.directory, draft, output)
        self.assertEqual(new["rubric_reviews"], {})
        self.assertEqual(len(new["operational_reviews"]), 4)
        self.assertFalse(new["human_confirmation_recorded"])

    def test_mixed_completed_failed_external_review_validates_actual_quotes(self):
        b = MockV3()
        reached = []
        def one_invalid(role):
            if role == "database":
                reached.append(role)
                b.invalid_role = "database" if len(reached) == 1 else None
        b.hook = one_invalid
        self.run_both(b)
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        self.assertEqual(len(draft["operational_reviews"]), 1)
        self.assertEqual(len(draft["rubric_reviews"]), 3)
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "review/semantic-optimizer-v3-20261129") as tmp:
            new = analyze_reviews(self.directory, draft, Path(tmp) / "valid")
            self.assertEqual(len(new["trial_run_ids"]), 4)
            bad = copy.deepcopy(draft)
            detail = next(iter(bad["rubric_reviews"].values()))
            detail["failures"] = [{"category": "incorrect_reasoning", "stage": "coordinator", "source_ids": ["L1"],
                                   "reason": "Synthetic quote rejection test", "output_quotes": ["NONEXISTENT-QUOTE-SENTINEL"]}]
            with self.assertRaises(ValueError):
                analyze_reviews(self.directory, bad, Path(tmp) / "invalid")

    def test_interrupted_trial_is_supported_by_external_operational_review(self):
        f, b, _ = self.proposal()
        self.review()
        b.hook = lambda role: (_ for _ in ()).throw(KeyboardInterrupt()) if role == "deployment" else None
        trials(self.directory, b, authorized=True, approval_binding=trial_binding(self.directory))
        draft = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "review/semantic-optimizer-v3-20261129") as tmp:
            new = analyze_reviews(self.directory, draft, Path(tmp) / "review")
            self.assertEqual(len(new["operational_reviews"]), 1)
            self.assertFalse(new["rubric_reviews"])

    def test_no_automatic_proposal_or_trial_resume(self):
        self.run_both()
        with self.assertRaises(FileExistsError):
            trials(self.directory, MockV3(), authorized=True, approval_binding=trial_binding(self.directory))
        self.assertFalse((self.directory / "human-review.json").exists())

    def test_no_hidden_fields_in_any_generated_backend_input(self):
        _, b, _ = self.run_both()
        for role, payload in b.calls:
            raw = json.dumps(payload)
            for key in ("expected_root_cause", "diagnostic_sets", "explanation_rubric", "token_ratio", "latency_ratio"):
                self.assertNotIn('"'+key+'"', raw)

    def test_earlier_authored_files_and_sealed_experiment_unchanged(self):
        before = read_json(PROJECT_ROOT / "review/semantic-optimizer-v3-20261128/preservation-before.json")
        self.assertTrue(all((PROJECT_ROOT / name).is_file() and sha(PROJECT_ROOT / name) == value for name, value in before.items()))
        old = PROJECT_ROOT / "runs/milestone5/first-live-semantic-20261128"
        verify_historical(old)
        self.assertEqual(read_json(old / "selection.json")["selected"], "V1")
