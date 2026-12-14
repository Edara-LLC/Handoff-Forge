"""Offline V3.3 regressions. All proposed edits/reviewer fixtures are synthetic."""
import ast
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_proposer_v32 import fixture as fixture32
from test_proposer_v31 import Mock31
from handoffforge.backends import Reply
from handoffforge.communication_cycle import sha
from handoffforge.evidence import read_json
from handoffforge.feedback_v3 import resolve_input, serialize_packet
from handoffforge.feedback_v32 import METRICS
from handoffforge.optimization import snapshot
from handoffforge.optimizer_v33 import (DEFAULT_CONFIG, WORK, PURPOSE_CHECKS, build_feedback, check, design,
    prepare, preflight, propose, proposal_binding, record_purpose_review, sources, trials)
from handoffforge.proposer_v33 import CAPABILITIES, INSTRUCTION, VERSION, compile_proposal, schema
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.storage import write_json, write_text


def fixture(packet, role=None, group_id=None):
    proposal = fixture32(packet, role, group_id)
    proposal["contract_version"] = VERSION
    proposal["information_handling"]["input_basis"] = [copy.deepcopy(proposal["grounding"]["input_span"])]
    group = next(g for g in packet["groups"] if g["id"] == proposal["grounding"]["group_id"])
    metric = next(name for name, (roles, kinds) in CAPABILITIES.items()
                  if proposal["target_role"] in roles and group["kind"] in kinds)
    proposal["observable_prediction"].update(metric_id=metric, measurement=METRICS[metric]["family"], direction=METRICS[metric]["direction"])
    return proposal


class Mock33(Mock31):
    def complete(self, role, messages, payload, **kwargs):
        if role != "protocol_proposer":
            raise AssertionError("No agent calls permitted in these state tests")
        self.calls.append((role, copy.deepcopy(payload)))
        proposal = fixture(payload)
        if self.mode == "bad_dependency":
            proposal["information_handling"]["input_basis"].append({"pointer": "/unavailable", "quote": "absent"})
        if self.mode == "generic":
            proposal["procedure"]["text"] = "Communicate more accurately and completely."
        if self.mode == "recipe":
            proposal["procedure"]["text"] = "Check database indexing when investigating slow searches."
        raw = json.dumps(proposal)
        if self.mode == "duplicate":
            raw = raw.replace('"target_role":', '"target_role":"logs","target_role":', 1)
        usage = {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100}
        return Reply(proposal, usage, "SYNTHETIC-v33", {"raw_content": raw, "usage": usage, "response_received": True,
                     "http_status": 200, "finish_reason": "stop", "seconds": .01})


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness()
        cls.packet, cls.audit, *_ = build_feedback(read_json(DEFAULT_CONFIG), cls.harness)

    def compile(self, proposal, packet=None):
        return compile_proposal(json.dumps(proposal), packet or self.packet, self.harness)

    def editorial(self):
        packet = copy.deepcopy(self.packet)
        group = next(g for g in packet["groups"] if g["id"] == "G03")
        record = packet["records"][group["record_ref"]]
        packet["inputs"][record["input_ref"]] = {
            "incident": {"id": "SYNTHETIC-EDITORIAL", "summary": "Prepare a publishing handoff from the supplied schedule."},
            "observations": [{"id": "L1", "message": "Three reviewers are scheduled on Wednesday; delivery is Friday."}]}
        packet["outputs"][record["output_ref"]] = {
            "agent": "logs", "findings": [{"summary": "Delivery is Friday.", "evidence_ids": ["L1"]}],
            "hypotheses": [], "recommended_checks": []}
        group["source_spans"] = [{"pointer": "/observations/0/message", "quote": "Three reviewers are scheduled on Wednesday"}]
        group["claim_spans"] = [{"pointer": "/findings/0/summary", "quote": "Delivery is Friday."}]
        return packet, fixture(packet, "logs", "G03")

    def test_all_roles_can_be_independently_selected_with_one_exact_append(self):
        for role in self.packet["eligible_roles"]:
            with self.subTest(role=role):
                proposal = fixture(self.packet, role)
                candidate = self.compile(proposal)
                self.assertEqual(candidate["changed_roles"], [role])
                self.assertEqual(candidate["proposal"], proposal)
                self.assertEqual(candidate["parent_protocol_fingerprint"], fingerprint(snapshot(self.harness)))
                for other in self.packet["eligible_roles"]:
                    if other != role:
                        self.assertEqual(candidate["harness"]["prompts"][other], self.harness["prompts"][other])

    def test_complete_evidence_and_role_support_are_not_curated_toward_a_role(self):
        old = read_json(PROJECT_ROOT / "runs/milestone5/proposer-v32-20261130/proposer-input.json")
        for key in ["groups", "records", "inputs", "outputs", "role_support", "eligible_roles", "instruction_refs", "output_contracts", "measurement_catalog"]:
            self.assertEqual(self.packet[key], old[key], key)
        canonical = lambda rows: sorted(json.dumps(row, sort_keys=True) for row in rows)
        self.assertEqual(canonical(self.packet["controls"]), canonical(old["controls"]))
        self.assertEqual(self.packet["controls"], sorted(self.packet["controls"], key=lambda row: json.dumps(row, sort_keys=True)))
        self.assertNotIn("target_role", self.packet)
        self.assertEqual(set(self.packet["eligible_roles"]), {"logs", "deployment", "database", "coordinator"})

    def test_shorter_guidance_and_same_top_level_field_count_without_example_solution(self):
        from handoffforge.proposer_v32 import INSTRUCTION as OLD, schema as old_schema
        self.assertLess(len(INSTRUCTION), len(OLD))
        self.assertEqual(set(schema(self.packet)["properties"]), set(old_schema(self.packet)["properties"]))
        for forbidden in ["connection pool", "3ms", "G03", "M2-D03", "active connections"]:
            self.assertNotIn(forbidden, INSTRUCTION)

    def test_generic_editorial_dependencies_are_exact_and_not_semantic_proof(self):
        packet, proposal = self.editorial()
        candidate = self.compile(proposal, packet)
        audit = candidate["pretrial_validation"]["dependencies"]
        self.assertTrue(audit["anchor_presence_verified"])
        self.assertFalse(audit["dependency_completeness_proven"])
        self.assertEqual(audit["procedure_uses_only_available_information"], "independent_review_required")

    def test_unavailable_field_is_rejected_in_generic_editorial_handoff(self):
        packet, proposal = self.editorial()
        proposal["information_handling"]["input_basis"].append({"pointer": "/observations/0/advertising_budget", "quote": "funding"})
        with self.assertRaisesRegex(ValueError, "dependency is absent"):
            self.compile(proposal, packet)

    def test_other_agent_or_unseen_context_is_not_target_authorized_input(self):
        packet, proposal = self.editorial()
        packet["inputs"]["OTHER-AGENT"] = {"message": "The advertising budget is approved."}
        proposal["information_handling"]["input_basis"].append({"pointer": "/observations/0/message", "quote": "advertising budget is approved"})
        with self.assertRaisesRegex(ValueError, "Quote not at anchored field"):
            self.compile(proposal, packet)

    def test_declared_dependencies_must_include_observed_source_not_only_other_facts(self):
        packet, proposal = self.editorial()
        proposal["information_handling"]["input_basis"] = [{"pointer": "/incident/summary", "quote": "publishing handoff"}]
        with self.assertRaisesRegex(ValueError, "include the grounded source"):
            self.compile(proposal, packet)

    def test_negative_or_invented_dependency_pointers_and_duplicate_anchors_fail(self):
        for extra in [{"pointer": "/observations/-1/message", "quote": "anything"},
                      {"pointer": "/observations/01/message", "quote": "anything"},
                      {"pointer": "/observations/0/message", "quote": "NONEXISTENT"}]:
            proposal = fixture(self.packet, "logs", "G03")
            proposal["information_handling"]["input_basis"].append(extra)
            with self.assertRaises(ValueError):
                self.compile(proposal)
        proposal = fixture(self.packet)
        proposal["information_handling"]["input_basis"] *= 2
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.compile(proposal)

    def test_input_and_output_grounding_and_existing_rule_quotes_still_must_be_exact(self):
        for field in ["input_span", "output_span"]:
            proposal = fixture(self.packet)
            proposal["grounding"][field]["quote"] = "NONEXISTENT quotation"
            with self.assertRaises(ValueError):
                self.compile(proposal)
        proposal = fixture(self.packet)
        proposal["novelty_delta"]["existing_rule_quote"] = "invented instruction reference"
        with self.assertRaises(ValueError):
            self.compile(proposal)

    def test_missing_fact_cannot_select_id_precision_or_completion_as_primary_measure(self):
        for metric in ["citation_precision", "completed_investigations"]:
            proposal = fixture(self.packet, "logs", "G03")
            proposal["observable_prediction"].update(metric_id=metric, measurement=METRICS[metric]["family"], direction=METRICS[metric]["direction"])
            with self.assertRaisesRegex(ValueError, "cannot directly measure"):
                self.compile(proposal)

    def test_valid_citation_gap_metric_and_specialist_fact_metric_remain_available(self):
        proposal = fixture(self.packet, "coordinator", "G10")
        self.assertIn(proposal["observable_prediction"]["metric_id"], ["citation_precision", "citation_set_coverage"])
        self.compile(proposal)
        self.assertEqual(fixture(self.packet, "logs", "G03")["observable_prediction"]["metric_id"], "fact_reporting_coverage")

    def test_unknown_metric_or_changed_catalog_and_wrong_family_are_rejected(self):
        for updates in [{"metric_id": "new_favorable_score"}, {"direction": "decrease"}, {"measurement": "citation_fidelity"}]:
            proposal = fixture(self.packet, "logs", "G03")
            proposal["observable_prediction"].update(updates)
            with self.assertRaises(ValueError):
                self.compile(proposal)
        packet = copy.deepcopy(self.packet)
        packet["measurement_catalog"]["fact_reporting_coverage"]["direction"] = "decrease"
        with self.assertRaisesRegex(ValueError, "catalog changed"):
            self.compile(fixture(self.packet), packet)

    def test_unstated_dependencies_and_generic_text_are_not_falsely_certified(self):
        packet, proposal = self.editorial()
        proposal["procedure"]["text"] = "Include the advertising budget in every outgoing handoff."
        candidate = self.compile(proposal, packet)
        self.assertFalse(candidate["pretrial_validation"]["dependencies"]["dependency_completeness_proven"])
        self.assertEqual(candidate["pretrial_validation"]["loss_to_remedy"], "independent_review_required")
        self.assertFalse(candidate["pretrial_validation"]["measurement"]["prediction_operationalization_proven"])

    def test_old_actual_proposal_is_preserved_and_never_silently_upgraded(self):
        call = read_json(PROJECT_ROOT / "runs/milestone5/proposer-v32-20261130/proposal-call.json")
        with self.assertRaises(ValueError):
            compile_proposal(call["raw_content"], self.packet, self.harness)
        # Explicit TEST-ONLY metadata adaptation isolates the demonstrated metric gap.
        proposal = copy.deepcopy(call["value"])
        proposal["contract_version"] = VERSION
        proposal["information_handling"]["input_basis"] = [copy.deepcopy(proposal["grounding"]["input_span"])]
        with self.assertRaisesRegex(ValueError, "cannot directly measure"):
            self.compile(proposal)

    def test_private_answers_and_new_thresholds_are_not_in_coach_packet(self):
        raw = serialize_packet(self.packet)
        for forbidden in ["expected_root_cause", "explanation_rubric", "diagnostic_sets", "token_ratio", "latency_ratio", "holdout_answers"]:
            self.assertNotIn(forbidden, raw)
        self.assertEqual(self.packet["measurement_catalog"], METRICS)

    def test_one_role_append_and_duplicate_key_and_literal_constraints_unchanged(self):
        for edit in [lambda p: p.update(second_role="database"), lambda p: p["procedure"].update(operation="replace_instruction"),
                     lambda p: p["procedure"].update(text="Report 18 milliseconds."), lambda p: p["procedure"].update(text="disable validators")]:
            proposal = fixture(self.packet)
            edit(proposal)
            with self.assertRaises(ValueError):
                self.compile(proposal)
        raw = json.dumps(fixture(self.packet)).replace('"target_role":', '"target_role":"logs","target_role":', 1)
        with self.assertRaises(ValueError):
            compile_proposal(raw, self.packet, self.harness)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone5")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "experiment"
        config = read_json(DEFAULT_CONFIG)
        config["case_ids"] = ["M2-D02"]
        self.config = self.root / "config.json"
        write_json(self.config, config)
        receipt = self.root / "tests.json"
        patcher = patch("handoffforge.optimizer_v33.TEST_RECEIPT", receipt)
        patcher.start()
        self.addCleanup(patcher.stop)
        log = self.root / "mock.log"
        write_text(log, "SYNTHETIC receipt for controller state tests only\nRan 310 tests in 0s\n\nOK\n")
        src = sources()
        write_json(receipt, {"version": VERSION, "passed": True, "returncode": 0, "test_count": 310, "skip_count": 0,
                   "sources": src, "source_fingerprint": fingerprint(src), "log_file": str(log), "log_sha256": sha(log)})

    def start(self, mode=None):
        frozen = read_json(prepare(self.directory, self.config, simulated=True) / "frozen.json")
        backend = Mock33(mode=mode)
        journal = propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
        return frozen, backend, journal

    def test_preparation_and_readonly_preflight_make_no_model_calls_or_candidates(self):
        with patch("handoffforge.backends.CoreWeaveBackend.complete", side_effect=AssertionError("No live calls")):
            prepare(self.directory, self.config, simulated=True)
            before = {p.name: sha(p) for p in self.directory.iterdir()}
            result = preflight(self.directory)
            self.assertEqual(result["model_calls"], 0)
            self.assertEqual(before, {p.name: sha(p) for p in self.directory.iterdir()})
        self.assertFalse((self.directory / "candidate.json").exists())

    def test_valid_mock_stops_with_six_unconfirmed_purpose_checks_and_both_drafts(self):
        frozen, backend, journal = self.start()
        self.assertEqual(journal["phase_a"], "awaiting_proposal_review")
        self.assertEqual(journal["phase_b"], "not_started")
        self.assertEqual(len(backend.calls), 1)
        template = read_json(self.directory / "PURPOSE_REVIEW_TEMPLATE.json")
        self.assertIn("measurement_fit", template["checks"])
        self.assertEqual(set(template["checks"]), set(PURPOSE_CHECKS))
        self.assertTrue(all(row["verdict"] == "uncertain" for row in template["checks"].values()))
        self.assertEqual(template["reviewer"], "")
        self.assertIn("measurement_fit", read_json(self.directory / "phase-a-review/HUMAN_REVIEW_DRAFT.json")["pretrial_review_requirements"])
        self.assertTrue((self.directory / "phase-a-review/HUMAN_REVIEW_SIMPLE.md").exists())
        self.assertEqual(read_json(self.directory / "selection.json")["selected"], "V1")

    def test_unavailable_dependency_and_duplicate_stop_once_without_repair(self):
        for mode in ["bad_dependency", "duplicate"]:
            self.directory = self.root / mode
            frozen, backend, journal = self.start(mode)
            self.assertEqual(journal["phase_a"], "stopped")
            self.assertEqual(len(backend.calls), 1)
            self.assertFalse((self.directory / "candidate.json").exists())
            with self.assertRaises(FileExistsError):
                propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
            self.assertEqual(len(backend.calls), 1)

    def test_semantically_weak_procedures_still_cannot_bypass_independent_review(self):
        for mode in ["generic", "recipe"]:
            self.directory = self.root / mode
            _, backend, _ = self.start(mode)
            with self.assertRaises((ValueError, OSError)):
                trials(self.directory, backend, authorized=True, approval_binding="not-reviewed")
            self.assertEqual(len(backend.calls), 1)
            self.assertFalse((self.directory / "phase-b.lock").exists())

    def test_review_confirmation_and_measurement_fit_cannot_be_skipped(self):
        self.start()
        review = read_json(self.directory / "PURPOSE_REVIEW_TEMPLATE.json")
        with self.assertRaises(ValueError):
            record_purpose_review(self.directory, review)
        review["reviewer"] = "SYNTHETIC state-test identity, not a real reviewer"
        review["independence_attestation"] = "SYNTHETIC fixture only; no real review is being recorded"
        review["checks"].pop("measurement_fit")
        with self.assertRaisesRegex(ValueError, "Incomplete purpose review"):
            record_purpose_review(self.directory, review, confirmed=True)
        self.assertFalse((self.directory / "purpose-review.json").exists())

    def test_unresolved_measurement_fit_blocks_even_a_complete_mock_review(self):
        self.start()
        review = read_json(self.directory / "PURPOSE_REVIEW_TEMPLATE.json")
        review.update(reviewer="SYNTHETIC test identity", independence_attestation="SYNTHETIC mock, not actual human review", verdict="approve")
        quote = read_json(self.directory / "candidate.json")["proposal"]["procedure"]["text"]
        for row in review["checks"].values():
            row.update(verdict="pass", reason="SYNTHETIC state-test reason", proposal_quotes=[quote])
        review["checks"]["measurement_fit"]["verdict"] = "uncertain"
        with self.assertRaisesRegex(ValueError, "Cannot approve unresolved"):
            record_purpose_review(self.directory, review, confirmed=True)
        self.assertFalse((self.directory / "purpose-review.json").exists())

    def test_source_binding_explicit_authorization_and_candidate_seal_remain_enforced(self):
        frozen = read_json(prepare(self.directory, self.config, simulated=True) / "frozen.json")
        backend = Mock33()
        with self.assertRaises(ValueError):
            propose(self.directory, backend)
        self.assertFalse(backend.calls)
        propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
        candidate = read_json(self.directory / "candidate.json")
        candidate["proposal"]["procedure"]["text"] = "tampered"
        write_json(self.directory / "candidate.json", candidate)
        with self.assertRaisesRegex(ValueError, "seal changed"):
            proposal_binding(self.directory)

    def test_v32_owner_disposition_is_protected_and_is_not_independent_review(self):
        frozen = read_json(prepare(self.directory, self.config, simulated=True) / "frozen.json")
        owner = PROJECT_ROOT / "review/owner-dispositions/candidate-3096e5b428466096.json"
        self.assertIn(str(owner.resolve()), frozen["protected_files"])
        value = read_json(owner)
        self.assertFalse(value["independent_human_review"])
        self.assertIsNone(value["reviewer_attestation"])
        old = PROJECT_ROOT / "runs/milestone5/proposer-v32-20261130"
        self.assertEqual(read_json(old / "PURPOSE_REVIEW_TEMPLATE.json")["reviewer"], "")
        self.assertFalse((old / "purpose-review.json").exists())

    def test_controller_execution_and_evaluation_design_have_not_been_rewritten(self):
        def definitions(path):
            return {node.name: ast.dump(node, include_attributes=False) for node in ast.parse(path.read_text(encoding="utf-8")).body
                    if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        old = definitions(PROJECT_ROOT / "src/handoffforge/optimizer_v32.py")
        new = definitions(PROJECT_ROOT / "src/handoffforge/optimizer_v33.py")
        for name in ["Budget", "propose", "trials", "trial_binding", "record_purpose_review", "backend_check", "design", "lock", "proposal_binding"]:
            self.assertEqual(new[name], old[name], name)
        self.assertEqual(design(read_json(DEFAULT_CONFIG)["case_ids"])["budget"], {"coach": 1, "baseline": 48, "candidate": 48, "total": 97})
        self.assertEqual(read_json(DEFAULT_CONFIG)["settings"], read_json(PROJECT_ROOT / "configs/proposer-v32.json")["settings"])


if __name__ == "__main__":
    unittest.main()
