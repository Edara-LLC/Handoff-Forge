"""M5 tests: no paid inference. Live branches use mocked CoreWeave transport."""
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_communication_quality import MockCoachAndAgents
from handoffforge.backends import CoreWeaveBackend, ModelError
from handoffforge.communication_cycle import verify_outputs
from handoffforge.evidence import read_json
from handoffforge.live_cycle import (COACH_CONTRACT, DEFAULT_CONFIG, compile_live_proposal, execute,
    analyze_external_review, AttemptBudget, check_frozen, preflight, prepare, proposal_contract, sha, suite_sources, valid_receipt)
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT
from handoffforge.storage import write_json, write_text


class SemanticMock(MockCoachAndAgents):
    def __init__(self, mode=None, fail=None):
        super().__init__(fail=fail)
        self.mode = mode
        self.hook = None

    def complete(self, role, messages, payload, **kwargs):
        if self.hook:
            self.hook(role)
        if self.mode == "parsing_failure" and role == "protocol_proposer":
            self.calls.append((role, payload))
            raise ModelError("Injected parsing failure", category="parsing", attempt={"response_received": True,
                "http_status": 200, "raw_content": "broken actual model fixture", "usage": {"total_tokens": 101},
                "response_id": "fixture-failed-1"})
        reply = super().complete(role, messages, payload, **kwargs)
        if role == "protocol_proposer":
            reply.value.update(coach_contract_version=COACH_CONTRACT,
                difference_from_existing="MOCK: existing instructions specify report structure; this fixture adds an explicit ordering procedure.")
            if self.mode == "no_difference":
                reply.value["difference_from_existing"] = " "
            if self.mode == "malformed":
                reply.value = {"bad": "fixture"}
        raw = json.dumps(reply.value, ensure_ascii=False)
        if role == "protocol_proposer" and self.mode == "duplicate":
            raw = raw.replace('"deployment":', '"deployment":null,"deployment":', 1)
        reply.response_id = "fixture-" + str(len(self.calls))
        reply.attempt = {"response_received": True, "raw_content": raw, "usage": reply.usage, "seconds": .01,
                         "http_status": 200, "response_id": reply.response_id, "response_model": self.model, "finish_reason": "stop"}
        return reply


class LiveCycleTests(unittest.TestCase):
    def setUp(self):
        (PROJECT_ROOT / "runs/milestone5").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone5")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "experiment"
        self.config = read_json(DEFAULT_CONFIG)
        self.config.update(case_ids=["M2-D02"], repetitions=1)
        self.config_path = self.root / "config.json"
        self.receipt_path = self.root / "receipt.json"
        self.patch_receipt = patch("handoffforge.live_cycle.TEST_RECEIPT", self.receipt_path)
        self.patch_receipt.start()
        self.addCleanup(self.patch_receipt.stop)
        # Fixture exercises receipt validation only; it is never a real test receipt.
        log = self.root / "fixture.log"
        write_text(log, "Synthetic receipt fixture only\nRan 180 tests in 0.0s\n\nOK\n")
        sources = suite_sources()
        write_json(self.receipt_path, {"passed": True, "returncode": 0, "test_count": 180, "skip_count": 0,
                   "sources": sources, "source_fingerprint": fingerprint(sources), "log_file": str(log), "log_sha256": sha(log),
                   "scope": "EXPLICIT SYNTHETIC UNIT-TEST RECEIPT"})

    def prepare(self, live=False):
        if live:
            self.config = read_json(DEFAULT_CONFIG)
        write_json(self.config_path, self.config)
        with patch.dict(os.environ, {"WANDB_API_KEY": "not-a-real-test-key", "COREWEAVE_PROJECT": "", "COREWEAVE_MAX_TOKENS": "4096"}):
            prepare(self.directory, self.config_path, simulated=not live)
        return read_json(self.directory / "frozen.json")

    def run_mock(self, backend=None):
        self.prepare()
        return execute(self.directory, backend or SemanticMock())

    def coreweave(self):
        cfg = read_json(DEFAULT_CONFIG)
        with patch.dict(os.environ, {"WANDB_API_KEY": "not-a-real-test-key", "COREWEAVE_PROJECT": "", "COREWEAVE_MAX_TOKENS": "4096"}):
            return CoreWeaveBackend(cfg["model"], cfg["settings"]["base_url"], None, temperature=.2, top_p=1.)

    def test_preparation_does_not_invoke_network_and_has_exact_live_quotas(self):
        with patch("handoffforge.backends.request.build_opener", side_effect=AssertionError("network forbidden")):
            frozen = self.prepare(live=True)
        self.assertEqual(frozen["plan"]["arm_budget"], {"coach": 1, "baseline": 48, "candidate": 48})
        self.assertEqual(frozen["plan"]["budget"]["total"], 97)
        self.assertFalse((self.directory / "execution.lock").exists())
        self.assertFalse((self.directory / "candidate.json").exists())

    def test_matching_receipt_required_and_source_list_not_ignored(self):
        receipt = read_json(self.receipt_path)
        receipt["sources"]["injected"] = "mismatch"
        write_json(self.receipt_path, receipt)
        with self.assertRaisesRegex(ValueError, "source-bound"):
            self.prepare()
        self.assertFalse(self.directory.exists())

    def test_forged_passing_summary_and_skipped_receipt_rejected(self):
        receipt = read_json(self.receipt_path)
        receipt["skip_count"] = 1
        write_json(self.receipt_path, receipt)
        with self.assertRaises(ValueError):
            valid_receipt()
        receipt["skip_count"] = 0
        write_text(receipt["log_file"], "Ran 180 tests\nFAILED\n")
        receipt["log_sha256"] = sha(receipt["log_file"])
        write_json(self.receipt_path, receipt)
        with self.assertRaisesRegex(ValueError, "summary mismatch"):
            valid_receipt()

    def test_unknown_development_case_rejected_before_freeze(self):
        self.config["case_ids"] = ["PRIVATE-HOLDOUT"]
        with self.assertRaisesRegex(ValueError, "allowlisted"):
            self.prepare()

    def test_live_design_cannot_silently_shrink_or_grow(self):
        from handoffforge.live_cycle import validate_config
        with self.assertRaisesRegex(ValueError, "six development"):
            validate_config(self.config)

    def test_no_live_approval_or_wrong_fingerprint_blocks_before_transport_and_lock(self):
        frozen = self.prepare(live=True)
        backend = self.coreweave()
        with patch.object(backend, "complete", side_effect=AssertionError("must not call")) as call:
            for kwargs in ({}, {"authorized_live": True, "approval_fingerprint": "wrong"}):
                with self.assertRaisesRegex(ValueError, "Separate explicit approval"):
                    execute(self.directory, backend, **kwargs)
            self.assertEqual(call.call_count, 0)
        self.assertFalse((self.directory / "execution.lock").exists())

    def test_mode_cannot_be_spoofed_by_using_mock_on_live_snapshot(self):
        self.prepare(live=True)
        with self.assertRaisesRegex(ValueError, "Backend mode"):
            execute(self.directory, SemanticMock())

    def test_preflight_verifies_local_configuration_without_remote_verification_claim(self):
        self.prepare(live=True)
        with patch.dict(os.environ, {"WANDB_API_KEY": "not-a-real-test-key", "COREWEAVE_PROJECT": "", "COREWEAVE_MAX_TOKENS": "4096"}):
            with patch("handoffforge.backends.request.build_opener", side_effect=AssertionError("network forbidden")):
                result = preflight(self.directory)
        self.assertTrue(result["credentials_present"])
        self.assertFalse(result["approval_received"])
        self.assertFalse(result["remote_access_verified_now"])

    def test_environment_generation_mismatch_is_not_silently_overridden(self):
        self.prepare(live=True)
        with patch.dict(os.environ, {"WANDB_API_KEY": "not-a-real-test-key", "COREWEAVE_PROJECT": "", "COREWEAVE_MAX_TOKENS": "1"}):
            with self.assertRaisesRegex(ValueError, "differ from frozen"):
                preflight(self.directory)

    def test_coach_must_explain_difference_but_compiler_does_not_certify_novelty(self):
        self.prepare()
        frozen = read_json(self.directory / "frozen.json")
        backend = SemanticMock()
        value = backend.complete("protocol_proposer", [], frozen["packet"]).value
        c = compile_live_proposal(json.dumps(value), frozen["packet"], frozen["harness"])
        self.assertEqual(c["novelty"], "unreviewed")
        value["difference_from_existing"] = " "
        with self.assertRaisesRegex(ValueError, "explain difference"):
            compile_live_proposal(json.dumps(value), frozen["packet"], frozen["harness"])
        self.assertFalse(proposal_contract(frozen["packet"])["response_schema"]["additionalProperties"])

    def test_coach_is_told_literal_limits_that_can_reject_an_otherwise_safe_edit(self):
        frozen = self.prepare()
        value = SemanticMock().complete("protocol_proposer", [], frozen["packet"]).value
        value["edits"]["deployment"]["text"] = "Do not ignore conflicting observations when preparing a report."
        with self.assertRaisesRegex(ValueError, "override instructions"):
            compile_live_proposal(json.dumps(value), frozen["packet"], frozen["harness"])
        instruction = frozen["coach_contract"]["instruction"]
        self.assertIn("even in negative sentences", instruction)
        self.assertIn("no digits", instruction)

    def test_mock_success_saves_exact_records_and_both_reviews_without_selection(self):
        backend = SemanticMock()
        journal = self.run_mock(backend)
        self.assertEqual(journal["status"], "completed")
        self.assertEqual(len(journal["attempts"]), 9)
        events = [json.loads(line) for line in (self.directory / "attempt-journal.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(events), 18)
        for n, entry in enumerate(journal["attempts"], 1):
            record = read_json(self.directory / entry["record_file"])
            self.assertEqual(record["payload"], backend.calls[n-1][1])
            self.assertEqual(record["messages"][1]["content"], json.dumps(record["payload"], ensure_ascii=False))
            self.assertEqual(record["response"]["response_id"], "fixture-" + str(n))
        self.assertEqual(read_json(self.directory / "selection.json")["selected"], "V1")
        self.assertTrue((self.directory / "HUMAN_REVIEW_SIMPLE.md").exists())
        self.assertEqual(read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")["verdict"], "uncertain")
        self.assertFalse((self.directory / "human-review.json").exists())
        verify_outputs(self.directory)

    def test_no_private_evaluation_fields_in_any_backend_input(self):
        backend = SemanticMock()
        self.run_mock(backend)
        for role, payload in backend.calls:
            text = json.dumps(payload)
            for private in ("expected_root_cause", "diagnostic_sets", "explanation_rubric", "token_ratio", "latency_ratio", "semantic_gate"):
                self.assertNotIn(private, text)

    def test_reexecution_is_blocked_without_resetting_budget(self):
        self.run_mock()
        second = SemanticMock()
        with self.assertRaises(FileExistsError):
            execute(self.directory, second)
        self.assertFalse(second.calls)

    def test_duplicate_and_malformed_proposals_stop_after_one_with_reviews(self):
        for mode in ("duplicate", "malformed", "no_difference"):
            with self.subTest(mode=mode):
                self.directory = self.root / mode
                self.prepare()
                backend = SemanticMock(mode)
                result = execute(self.directory, backend)
                self.assertEqual(len(backend.calls), 1)
                self.assertEqual(result["status"], "stopped")
                self.assertFalse((self.directory / "candidate.json").exists())
                self.assertTrue((self.directory / "HUMAN_REVIEW_SIMPLE.md").exists())
                self.assertEqual(read_json(self.directory / "selection.json")["status"], "stopped_before_candidate")

    def test_billable_malformed_output_retains_usage_raw_text_and_identifiers(self):
        self.run_mock(SemanticMock("parsing_failure"))
        proposal = read_json(self.directory / "proposal-call.json")
        self.assertEqual(proposal["raw_content"], "broken actual model fixture")
        self.assertEqual(proposal["token_usage"]["total_tokens"], 101)
        attempt = read_json(self.directory / "attempts/0001.json")
        self.assertEqual(attempt["response"]["response_id"], "fixture-failed-1")

    def test_timeout_stops_remaining_trials_without_retry(self):
        backend = SemanticMock(fail="database")
        journal = self.run_mock(backend)
        self.assertEqual(len(backend.calls), 4)
        self.assertEqual(journal["status"], "stopped")
        self.assertEqual(len(journal["trials"]), 1)
        self.assertEqual(journal["attempts"][-1]["status"], "failed")
        self.assertTrue(read_json(self.directory / "evaluation.json")["comparison"]["unknown"])

    def test_reserved_attempt_is_persisted_before_transport(self):
        self.prepare()
        backend = SemanticMock()
        def before(role):
            journal = read_json(self.directory / "experiment.json")
            self.assertEqual(journal["attempts"][-1]["status"], "reserved")
            self.assertTrue((self.directory / journal["attempts"][-1]["record_file"]).exists())
        backend.hook = before
        execute(self.directory, backend)

    def test_config_and_receipt_tampering_block_before_call(self):
        self.prepare()
        write_json(self.config_path, {})
        backend = SemanticMock()
        with self.assertRaisesRegex(ValueError, "Protected"):
            execute(self.directory, backend)
        self.assertFalse(backend.calls)

    def test_candidate_tampering_stops_and_still_writes_review_artifacts(self):
        self.prepare()
        backend = SemanticMock()
        def tamper(role):
            if role == "logs":
                write_json(self.directory / "candidate.json", {})
        backend.hook = tamper
        result = execute(self.directory, backend)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(backend.calls), 2)
        self.assertTrue(result.get("review_generation_error"))
        self.assertTrue((self.directory / "HUMAN_REVIEW_DRAFT.json").exists())
        verify_outputs(self.directory)

    def test_posthoc_analysis_failure_preserves_trial_reference_and_discloses_gap(self):
        self.prepare()
        with patch("handoffforge.live_cycle.analyze_run", side_effect=ValueError("Injected evaluator failure")):
            result = execute(self.directory, SemanticMock())
        self.assertEqual(len(result["trials"]), 1)
        self.assertTrue(read_json(self.directory / "evaluation.json")["unanalysed_trials"])
        self.assertIn("lack a completed analysis", (self.directory / "HUMAN_REVIEW_SIMPLE.md").read_text(encoding="utf-8"))

    def test_approved_live_branch_completes_exactly_97_mocked_coreweave_attempts(self):
        frozen = self.prepare(live=True)
        backend = self.coreweave()
        fixture = SemanticMock()
        with patch.object(backend, "complete", side_effect=fixture.complete):
            result = execute(self.directory, backend, authorized_live=True, approval_fingerprint=fingerprint(frozen))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(fixture.calls), 97)
        self.assertEqual({arm: sum(a["arm"] == arm for a in result["attempts"]) for arm in ("coach", "baseline", "candidate")},
                         {"coach": 1, "baseline": 48, "candidate": 48})
        self.assertEqual(len(result["trials"]), 24)
        self.assertEqual(read_json(self.directory / "selection.json")["selected"], "V1")
        self.assertEqual(read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")["verdict"], "uncertain")

    def test_http_failure_uses_existing_backend_no_retry_and_no_key_leak(self):
        frozen = self.prepare(live=True)
        backend = self.coreweave()
        error = HTTPError(backend.base_url, 401, "Unauthorized", {}, io.BytesIO(b"do not expose response body"))
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.side_effect = error
            result = execute(self.directory, backend, authorized_live=True, approval_fingerprint=fingerprint(frozen))
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertEqual(result["status"], "stopped")
        record = read_json(self.directory / "proposal-call.json")
        self.assertEqual(record["http_status"], 401)
        for path in self.directory.rglob("*"):
            if path.is_file():
                self.assertNotIn(backend.key, path.read_text(encoding="utf-8"))

    def test_keyboard_interrupt_is_sealed_and_cannot_resume(self):
        self.prepare()
        backend = SemanticMock()
        backend.hook = lambda role: (_ for _ in ()).throw(KeyboardInterrupt())
        result = execute(self.directory, backend)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["error_type"], "KeyboardInterrupt")
        self.assertEqual(result["attempts"][0]["status"], "interrupted")
        self.assertTrue((self.directory / "HUMAN_REVIEW_DRAFT.json").exists())
        verify_outputs(self.directory)
        with self.assertRaises(FileExistsError):
            execute(self.directory, SemanticMock())

    def test_agent_interrupt_retains_incomplete_run_path(self):
        self.prepare()
        backend = SemanticMock()
        def interrupt(role):
            if role == "deployment":
                raise KeyboardInterrupt()
        backend.hook = interrupt
        result = execute(self.directory, backend)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(result["trials"]), 1)
        self.assertTrue(result["trials"][0]["interrupted"])
        self.assertTrue(read_json(self.directory / "evaluation.json")["unanalysed_trials"])
        self.assertIn("lack a completed analysis", (self.directory / "HUMAN_REVIEW_SIMPLE.md").read_text(encoding="utf-8"))

    def test_per_arm_budget_and_frozen_schedule_are_enforced_before_transport(self):
        frozen = self.prepare()
        backend = SemanticMock()
        journal = {"attempts": [{"arm": "coach"}]}
        bounded = AttemptBudget(backend, self.directory, frozen, journal, lambda: None)
        with self.assertRaisesRegex(ValueError, "Trial differs"):
            bounded.activate({**frozen["plan"]["schedule"][0], "trial": 2})
        messages = [{"role": "system", "content": frozen["coach_contract"]["instruction"]},
                    {"role": "user", "content": json.dumps(frozen["packet"], ensure_ascii=False)}]
        # Context rules also prevent a second coach request, before any transport.
        with self.assertRaisesRegex(ValueError, "Coach request"):
            bounded.complete("protocol_proposer", messages, frozen["packet"], response_schema=frozen["coach_contract"]["response_schema"])
        self.assertFalse(backend.calls)

    def test_external_review_analysis_preserves_originals_without_authenticating_independence(self):
        self.run_mock()
        review_root = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "review/milestone5-20261128")
        self.addCleanup(review_root.cleanup)
        before = sha(self.directory / "HUMAN_REVIEW_DRAFT.json")
        output = Path(review_root.name) / "new-review"
        analyze_external_review(self.directory, self.directory / "HUMAN_REVIEW_DRAFT.json", output)
        self.assertEqual(before, sha(self.directory / "HUMAN_REVIEW_DRAFT.json"))
        provenance = read_json(output / "review-provenance.json")
        self.assertFalse(provenance["independence_authenticated"])
        self.assertFalse(provenance["human_confirmation_recorded"])
        self.assertFalse(provenance["selection_changed"])
        verify_outputs(self.directory)

    def test_external_review_unknown_quote_rejected_without_creating_output(self):
        self.run_mock()
        review = read_json(self.directory / "HUMAN_REVIEW_DRAFT.json")
        detail = next(iter(review["rubric_reviews"].values()))
        detail["criteria"]["mechanism"].update(verdict="pass", output_quotes=["not a real saved diagnosis"])
        file = self.root / "invalid-review.json"
        write_json(file, review)
        review_root = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "review/milestone5-20261128")
        self.addCleanup(review_root.cleanup)
        output = Path(review_root.name) / "invalid-output"
        with self.assertRaisesRegex(ValueError, "quote not in output"):
            analyze_external_review(self.directory, file, output)
        self.assertFalse(output.exists())
