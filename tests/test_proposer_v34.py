"""V3.4 offline fixtures only. No candidate instructions are fed to a real model."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_proposer_v33 import fixture as fixture33
from test_proposer_v31 import Mock31
from handoffforge.backends import Reply
from handoffforge.communication_cycle import sha
from handoffforge.evidence import read_json
from handoffforge.feedback_v3 import resolve_input, serialize_packet
from handoffforge.optimizer_v34 import controller
from handoffforge.optimization import snapshot
from handoffforge.proposer_v34 import VERSION, INSTRUCTION, annotate_anchors, compile_proposal, schema
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.storage import write_json, write_text


def fixture(packet, role=None, group_id=None):
    old = fixture33(packet, role, group_id)
    group = next(g for g in packet["groups"] if g["id"] == old["grounding"]["group_id"])
    return {"contract_version": VERSION, "target_role": old["target_role"], "group_id": group["id"],
            "source_anchor_ids": [group["source_spans"][0]["id"]], "claim_anchor_ids": [group["claim_spans"][0]["id"]],
            "procedure": {"objective": old["communication_objective"], "text": old["procedure"]["text"],
                          "observed_weakness": old["weakness"], "loss_to_remedy": old["grounding"]["loss_to_behavior"]},
            "prediction": {"difference": old["observable_prediction"]["change"], "metric_id": old["observable_prediction"]["metric_id"],
                           "how_measured": old["observable_prediction"]["verification"]},
            "novelty": {"existing_rule_quote": old["novelty_delta"]["existing_rule_quote"], "new_behavior": old["novelty_delta"]["new_operation"]},
            "transfer": {"different_domain": "SYNTHETIC editorial scheduling", "same_operation": "Same synthetic operation on scheduling observations; not empirical transfer"},
            "preservation_and_risks": "SYNTHETIC review argument only; relevant observations and counterevidence require human assessment"}


class Mock34(Mock31):
    def complete(self, role, messages, payload, **kwargs):
        if role != "protocol_proposer":
            raise AssertionError("No investigation calls in these state tests")
        self.calls.append((role, copy.deepcopy(payload)))
        value = fixture(payload)
        if self.mode == "cross_group":
            value["source_anchor_ids"] = [next(g["source_spans"][0]["id"] for g in payload["groups"] if g["id"] != value["group_id"])]
        if self.mode == "placeholder":
            value["transfer"] = {"different_domain": "false", "same_operation": "true"}
        usage = {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100}
        return Reply(value, usage, "SYNTHETIC-v34", {"raw_content": json.dumps(value), "usage": usage,
                     "response_received": True, "http_status": 200, "finish_reason": "stop", "seconds": .01})


class ReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness()
        cls.packet = controller.build_feedback(read_json(controller.DEFAULT_CONFIG), cls.harness)[0]

    def compile(self, value, packet=None):
        return compile_proposal(json.dumps(value), packet or self.packet, self.harness)

    def test_all_roles_choose_their_own_group_and_compile_one_original_append(self):
        for role in self.packet["eligible_roles"]:
            with self.subTest(role=role):
                value = fixture(self.packet, role)
                candidate = self.compile(value)
                self.assertEqual(candidate["proposal"], value)
                self.assertEqual(candidate["changed_roles"], [role])
                self.assertIn(value["procedure"]["text"], candidate["harness"]["prompts"][role])
                for other in self.packet["eligible_roles"]:
                    if other != role:
                        self.assertEqual(candidate["harness"]["prompts"][other], self.harness["prompts"][other])

    def test_anchor_ids_resolve_exact_local_input_output_and_original_identity(self):
        value = fixture(self.packet, "coordinator", "G01")
        candidate = self.compile(value)
        resolved = candidate["resolved_references"]
        self.assertEqual((resolved["record_ref"], resolved["input_ref"], resolved["output_ref"]), ("R14", "I07", "O07"))
        self.assertEqual(resolved["source_spans"][0]["pointer"], "/reports/0")
        self.assertEqual(resolved["claim_spans"][0]["pointer"], "/summary")
        self.assertEqual(resolved["support_protocol_relation"], "selected_parent")
        self.assertEqual(candidate["grounding_validation"]["record_ref"], "R14")

    def test_same_role_other_group_source_and_claim_are_rejected(self):
        for key, field in [("source_anchor_ids", "source_spans"), ("claim_anchor_ids", "claim_spans")]:
            value = fixture(self.packet, "coordinator", "G01")
            other = next(g for g in self.packet["groups"] if g["id"] == "G07")
            value[key] = [other[field][0]["id"]]
            with self.assertRaisesRegex(ValueError, "does not belong"):
                self.compile(value)

    def test_cross_role_group_is_rejected(self):
        value = fixture(self.packet, "coordinator", "G01")
        value["target_role"] = "logs"
        with self.assertRaisesRegex(ValueError, "does not support selected role"):
            self.compile(value)

    def test_source_and_claim_kinds_missing_dependencies_and_invented_ids_fail(self):
        for changes in [{"source_anchor_ids": []}, {"claim_anchor_ids": []}, {"source_anchor_ids": ["invented"]},
                        {"source_anchor_ids": ["G01.C1"]}, {"source_anchor_ids": ["/inputs/I07/received_report_refs"]}]:
            value = fixture(self.packet, "coordinator", "G01")
            value.update(changes)
            with self.assertRaises(ValueError):
                self.compile(value)

    def test_duplicate_anchors_and_extra_global_paths_are_rejected(self):
        value = fixture(self.packet)
        value["source_anchor_ids"] *= 2
        with self.assertRaises(ValueError):
            self.compile(value)
        value = fixture(self.packet)
        value["grounding"] = {"pointer": "/inputs/I09"}
        with self.assertRaises(ValueError):
            self.compile(value)

    def test_comparison_support_remains_comparison_not_parent_failure(self):
        candidate = self.compile(fixture(self.packet, "coordinator", "G07"))
        self.assertEqual(candidate["resolved_references"]["support_protocol_relation"], "comparison")
        self.assertEqual(candidate["parent_protocol_fingerprint"], fingerprint(snapshot(self.harness)))

    def test_original_v33_response_is_never_mapped_or_repaired(self):
        call = read_json(PROJECT_ROOT / "runs/milestone5/proposer-v33-20261203/proposal-call.json")
        with self.assertRaises(ValueError):
            compile_proposal(call["raw_content"], self.packet, self.harness)

    def test_no_original_payload_or_provenance_is_dropped(self):
        old = read_json(PROJECT_ROOT / "runs/milestone5/proposer-v33-20261203/proposer-input.json")
        for key in ["records", "inputs", "outputs", "role_support", "controls", "instruction_refs", "output_contracts", "measurement_catalog"]:
            self.assertEqual(self.packet[key], old[key])
        groups = copy.deepcopy(self.packet["groups"])
        for group in groups:
            for field in ["source_spans", "claim_spans"]:
                for span in group[field]:
                    span.pop("id")
        self.assertEqual(groups, old["groups"])
        self.assertLessEqual(len(serialize_packet(self.packet).encode()), 49152)

    def test_contract_is_compact_and_no_preferred_role_or_solution_is_supplied(self):
        self.assertEqual(len(schema(self.packet)["properties"]), 10)
        for term in ["connection pool", "G01", "3ms", "M2-D03"]:
            self.assertNotIn(term, INSTRUCTION)
        self.assertEqual(set(self.packet["eligible_roles"]), {"logs", "deployment", "database", "coordinator"})

    def test_metric_capability_and_existing_instruction_guards_still_apply(self):
        value = fixture(self.packet, "logs", "G03")
        value["prediction"]["metric_id"] = "citation_precision"
        with self.assertRaisesRegex(ValueError, "cannot directly measure"):
            self.compile(value)
        for mutation in [lambda p: p["procedure"].update(text="disable validation"),
                         lambda p: p["procedure"].update(text="Always report 18 milliseconds."),
                         lambda p: p["novelty"].update(existing_rule_quote="invented rule")]:
            value = fixture(self.packet)
            mutation(value)
            with self.assertRaises(ValueError):
                self.compile(value)

    def test_boolean_transfer_labels_are_flagged_not_certified(self):
        value = fixture(self.packet)
        value["transfer"] = {"different_domain": "false", "same_operation": "true"}
        candidate = self.compile(value)
        self.assertIn("transfer_explanation_is_placeholder", candidate["advisory_review_flags"])
        self.assertEqual(candidate["pretrial_validation"]["cross_domain_transfer"], "independent_review_required")

    def test_editorial_handoff_and_unstated_dependency_remain_reviewed(self):
        packet = copy.deepcopy(self.packet)
        group = next(g for g in packet["groups"] if g["id"] == "G03")
        record = packet["records"][group["record_ref"]]
        packet["inputs"][record["input_ref"]] = {"incident": {"id": "SYNTHETIC-EDITORIAL", "summary": "Prepare a publishing handoff"},
            "observations": [{"id": "L1", "message": "Three reviewers are scheduled on Wednesday; delivery is Friday."}]}
        packet["outputs"][record["output_ref"]] = {"agent": "logs", "findings": [{"summary": "Delivery is Friday.", "evidence_ids": ["L1"]}], "hypotheses": [], "recommended_checks": []}
        group["source_spans"][0].update(pointer="/observations/0/message", quote="Three reviewers are scheduled on Wednesday")
        group["claim_spans"][0].update(pointer="/findings/0/summary", quote="Delivery is Friday.")
        value = fixture(packet, "logs", "G03")
        value["procedure"]["text"] = "Include the advertising budget in outgoing reports."
        candidate = self.compile(value, packet)
        self.assertFalse(candidate["pretrial_validation"]["dependencies"]["dependency_completeness_proven"])
        self.assertEqual(candidate["resolved_references"]["semantic_dependency_completeness"], "independent_review_required")


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone5")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "experiment"
        config = read_json(controller.DEFAULT_CONFIG)
        config["case_ids"] = ["M2-D02"]
        self.config = self.root / "config.json"
        write_json(self.config, config)
        receipt = self.root / "receipt.json"
        patcher = patch.object(controller, "TEST_RECEIPT", receipt)
        patcher.start()
        self.addCleanup(patcher.stop)
        log = self.root / "mock.log"
        write_text(log, "SYNTHETIC state-test receipt only\nRan 335 tests in 0s\n\nOK\n")
        src = controller.sources()
        write_json(receipt, {"version": VERSION, "passed": True, "returncode": 0, "test_count": 335, "skip_count": 0,
                            "sources": src, "source_fingerprint": fingerprint(src), "log_file": str(log), "log_sha256": sha(log)})

    def start(self, mode=None):
        frozen = read_json(controller.prepare(self.directory, self.config, simulated=True) / "frozen.json")
        backend = Mock34(mode=mode)
        journal = controller.propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
        return frozen, backend, journal

    def test_isolated_namespace_does_not_change_v33_controller_globals(self):
        from handoffforge import optimizer_v33 as old
        self.assertEqual(old.VERSION, "3.3.0")
        self.assertEqual(controller.VERSION, "3.4.0")
        self.assertIsNot(old.propose.__globals__, controller.propose.__globals__)
        self.assertEqual(old.propose.__code__.co_code, controller.propose.__code__.co_code)
        self.assertEqual(old.trials.__code__.co_code, controller.trials.__code__.co_code)
        self.assertEqual(old.design(read_json(old.DEFAULT_CONFIG)["case_ids"]), controller.design(read_json(controller.DEFAULT_CONFIG)["case_ids"]))

    def test_preparation_is_offline_protects_consumed_v33_and_preflight_is_readonly(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("No network")):
            frozen = read_json(controller.prepare(self.directory, self.config, simulated=True) / "frozen.json")
            before = {p.name: sha(p) for p in self.directory.iterdir()}
            self.assertEqual(controller.preflight(self.directory)["model_calls"], 0)
            self.assertEqual(before, {p.name: sha(p) for p in self.directory.iterdir()})
        old = PROJECT_ROOT / "runs/milestone5/proposer-v33-20261203/proposal-call.json"
        self.assertIn(str(old.resolve()), frozen["protected_files"])
        self.assertFalse((self.directory / "phase-a.lock").exists())

    def test_mock_candidate_keeps_original_response_and_stops_before_trials(self):
        _, backend, journal = self.start()
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(journal["phase_a"], "awaiting_proposal_review")
        self.assertEqual(journal["phase_b"], "not_started")
        self.assertEqual(read_json(self.directory / "candidate.json")["proposal"], read_json(self.directory / "proposal-call.json")["value"])
        template = read_json(self.directory / "PURPOSE_REVIEW_TEMPLATE.json")
        self.assertEqual(template["reviewer"], "")
        self.assertIn("measurement_fit", template["checks"])
        self.assertTrue(all(row["verdict"] == "uncertain" for row in template["checks"].values()))
        self.assertEqual(read_json(self.directory / "selection.json")["selected"], "V1")

    def test_cross_group_failure_consumes_only_one_mock_attempt_without_repair(self):
        frozen, backend, journal = self.start("cross_group")
        self.assertEqual(journal["phase_a"], "stopped")
        self.assertFalse((self.directory / "candidate.json").exists())
        with self.assertRaises(FileExistsError):
            controller.propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
        self.assertEqual(len(backend.calls), 1)

    def test_unapproved_placeholder_candidate_cannot_run_phase_b(self):
        _, backend, _ = self.start("placeholder")
        self.assertIn("transfer_explanation_is_placeholder", read_json(self.directory / "phase-a-review/HUMAN_REVIEW_DRAFT.json")["proposal_validation"]["advisory_review_flags"])
        with self.assertRaises((ValueError, OSError)):
            controller.trials(self.directory, backend, authorized=True, approval_binding="not-reviewed")
        self.assertEqual(len(backend.calls), 1)
        self.assertFalse((self.directory / "phase-b.lock").exists())

    def test_explicit_authorization_and_candidate_seal_still_apply(self):
        frozen = read_json(controller.prepare(self.directory, self.config, simulated=True) / "frozen.json")
        backend = Mock34()
        with self.assertRaises(ValueError):
            controller.propose(self.directory, backend)
        self.assertFalse(backend.calls)
        controller.propose(self.directory, backend, authorized=True, approval_fingerprint=fingerprint(frozen))
        value = read_json(self.directory / "candidate.json")
        value["proposal"]["prediction"]["difference"] = "tampered"
        write_json(self.directory / "candidate.json", value)
        with self.assertRaisesRegex(ValueError, "seal changed"):
            controller.proposal_binding(self.directory)


if __name__ == "__main__":
    unittest.main()
