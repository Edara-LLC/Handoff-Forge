"""Regressions for terminal state, completion evidence and protocol accounting."""
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from handoffforge.backends import CoreWeaveBackend, DemoBackend, LiveBackend, ModelError
from handoffforge.evaluation import evaluate, load_cases, score_saved_run, summarize_rows, validate_answers
from handoffforge.runner import PROJECT_ROOT, RunFailed, load_harness, run_incident, write_json
from handoffforge.storage import write_text
from handoffforge.tracing import Trace, accounting, token_usage
from handoffforge.verification import verify_live
from handoffforge.contracts import agent_response_schema


class MilestoneTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=PROJECT_ROOT)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.case = load_cases()[0]
        self.answers = json.loads((PROJECT_ROOT / "data/answers.json").read_text())

    def directory(self):
        return next(path for path in self.root.iterdir() if path.is_dir())

    def events(self):
        return [json.loads(line) for line in (self.directory() / "trace.jsonl").read_text().splitlines()]

    def assert_failed_without_result(self):
        directory = self.directory()
        state = json.loads((directory / "state.json").read_text())
        self.assertEqual(state["status"], "failed")
        self.assertFalse((directory / "result.json").exists())
        self.assertFalse((directory / "failure.json").exists())
        self.assertFalse(any(event["event"] == "run_completed" for event in self.events()))
        return state

    def test_late_report_render_failure_has_only_failed_terminal_state(self):
        with patch("handoffforge.runner.render_report", side_effect=OSError("simulated rendering failure")):
            with self.assertRaises(RunFailed) as failure:
                run_incident(self.case, DemoBackend(), self.root)
        self.assertEqual(failure.exception.category, "infrastructure")
        self.assert_failed_without_result()

    def test_result_persistence_failure_cannot_commit_success(self):
        def interrupted(path, value):
            if path.name == "result.json":
                raise OSError("simulated disk write failure")
            return write_json(path, value)
        with patch("handoffforge.runner.write_json", side_effect=interrupted):
            with self.assertRaises(RunFailed):
                run_incident(self.case, DemoBackend(), self.root)
        self.assert_failed_without_result()

    def test_terminal_commit_failure_removes_prepared_result(self):
        def interrupted(path, value):
            if path.name == "state.json" and value["status"] == "completed":
                raise OSError("simulated final commit failure")
            return write_json(path, value)
        with patch("handoffforge.runner.write_json", side_effect=interrupted):
            with self.assertRaises(RunFailed):
                run_incident(self.case, DemoBackend(), self.root)
        self.assert_failed_without_result()

    def test_atomic_replace_failure_keeps_previous_state_and_cleans_temporary(self):
        target = self.root / "state.json"
        write_text(target, "previous")
        with patch("handoffforge.storage.os.replace", side_effect=OSError("simulated rename failure")):
            with self.assertRaises(OSError):
                write_text(target, "replacement")
        self.assertEqual(target.read_text(), "previous")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_run_id_call_ids_message_ids_counts_and_snapshot(self):
        result = run_incident(self.case, DemoBackend(), self.root)
        events = self.events()
        self.assertTrue(all(event["run_id"] == result["run_id"] for event in events))
        self.assertEqual(len({event["event_id"] for event in events}), len(events))
        messages = [event for event in events if event["message_id"]]
        self.assertEqual(len({event["message_id"] for event in messages}), 7)
        count = result["accounting"]
        self.assertEqual((count["message_count"], count["task_message_count"], count["handoff_count"],
                          count["final_message_count"], count["backend_call_count"], count["model_call_count"]), (7, 3, 3, 1, 4, 0))
        self.assertEqual(count["trace_event_count"], len(events))
        for call in result["calls"]:
            matching = [event for event in events if event["call_id"] == call["call_id"]]
            self.assertEqual([event["event"] for event in matching], ["model_request", "model_response"])
        disk_result = json.loads((self.directory() / "result.json").read_text())
        self.assertNotIn("status", disk_result)
        self.assertEqual(disk_result["terminal_state_file"], "state.json")
        protocol = json.loads((self.directory() / "protocol.json").read_text())
        self.assertEqual(protocol["protocol_version"], "1.0.0")
        self.assertIn("coordinator", protocol["effective_system_instructions"])
        self.assertEqual(protocol["terminal_state_authority"], "state.json")

    def test_effective_protocol_changes_when_prompt_changes(self):
        harness = load_harness()
        first = run_incident(self.case, DemoBackend(), self.root, harness)
        harness["prompts"]["coordinator"] += "\nConsider counterevidence explicitly."
        second = run_incident(self.case, DemoBackend(), self.root, harness)
        self.assertNotEqual(first["protocol_fingerprint"], second["protocol_fingerprint"])

    def test_unsupported_protocol_is_rejected_without_call(self):
        harness = load_harness()
        harness["protocol_version"] = "999.0.0"
        with patch.object(DemoBackend, "complete") as complete:
            with self.assertRaisesRegex(ValueError, "Unsupported protocol"):
                run_incident(self.case, DemoBackend(), self.root, harness)
        complete.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    def test_billable_malformed_completion_keeps_metadata_usage_output_and_latency(self):
        backend = LiveBackend("requested-model", "http://localhost:8080/v1")
        envelope = {"id": "response-malformed", "model": "returned-model", "choices": [
            {"finish_reason": "stop", "message": {"content": "{malformed completion"}}],
            "usage": {"prompt_tokens": 123, "completion_tokens": 17, "total_tokens": 140}}
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(envelope).encode())
            with self.assertRaises(RunFailed) as failure:
                run_incident(self.case, backend, self.root)
        self.assertEqual(failure.exception.category, "parsing")
        self.assertEqual(opener.return_value.open.call_count, 1)
        state = self.assert_failed_without_result()
        response = next(event["payload"] for event in self.events() if event["event"] == "model_response")
        self.assertEqual((response["response_id"], response["response_model"], response["finish_reason"]),
                         ("response-malformed", "returned-model", "stop"))
        self.assertEqual(response["raw_content"], "{malformed completion")
        self.assertEqual(response["usage"]["total_tokens"], 140)
        self.assertGreaterEqual(response["seconds"], 0)
        self.assertGreaterEqual(response["transport_seconds"], 0)
        self.assertEqual(state["accounting"]["token_usage"]["total_tokens"], 140)
        self.assertEqual(state["accounting"]["failed_call_count"], 1)

    @patch.dict(os.environ, {}, clear=True)
    def test_timeout_record_and_unknown_usage_are_retained_without_retry(self):
        backend = LiveBackend("requested-model", "http://localhost:8080/v1")
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError("simulated")
            with self.assertRaises(RunFailed):
                run_incident(self.case, backend, self.root)
        self.assertEqual(opener.return_value.open.call_count, 1)
        state = self.assert_failed_without_result()
        self.assertEqual(state["failure_category"], "provider")
        call = next(event["payload"] for event in self.events() if event["event"] == "model_call_failed")
        self.assertFalse(call["response_received"])
        self.assertGreaterEqual(call["seconds"], 0)
        self.assertIsNone(state["accounting"]["token_usage"]["total_tokens"])
        self.assertFalse(state["accounting"]["token_usage"]["complete"])

    @patch.dict(os.environ, {}, clear=True)
    def test_mocked_four_call_http_run_preserves_boundaries_model_and_token_totals(self):
        backend = LiveBackend("same-model", "http://localhost:8080/v1")
        requests = []
        roles = ("logs", "deployment", "database", "coordinator")
        def respond(req, timeout):
            body = json.loads(req.data)
            role = roles[len(requests)]
            requests.append(body)
            constrained = body["response_format"]
            self.assertEqual(constrained["type"], "json_schema")
            self.assertTrue(constrained["json_schema"]["strict"])
            schema = constrained["json_schema"]["schema"]
            self.assertFalse(schema["additionalProperties"])
            if role == "coordinator":
                self.assertEqual(set(schema["required"]), {"root_cause", "confidence", "summary", "evidence_ids", "recommended_actions", "uncertainty"})
            else:
                self.assertEqual(schema["properties"]["agent"]["enum"], [role])
                self.assertEqual(set(schema["required"]), {"agent", "findings", "hypotheses", "recommended_checks"})
            payload = json.loads(body["messages"][1]["content"])
            value = DemoBackend().complete(role, body["messages"], payload).value
            packet = {"id": "response-" + role, "model": "same-model", "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
            return io.BytesIO(json.dumps(packet).encode())
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.side_effect = respond
            result = run_incident(self.case, backend, self.root)
        self.assertEqual(len(requests), 4)
        self.assertEqual({body["model"] for body in requests}, {"same-model"})
        coordinator = json.loads(requests[-1]["messages"][1]["content"])
        self.assertEqual(set(coordinator), {"incident", "reports"})
        self.assertEqual(coordinator["reports"], result["reports"])
        self.assertNotIn("required_evidence_ids", json.dumps(requests))
        usage = result["accounting"]["token_usage"]
        self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]), (400, 80, 480))
        self.assertTrue(usage["complete"])
        self.assertTrue(all(call["token_usage"]["total_derived"] for call in result["calls"]))
        protocol = json.loads((self.directory() / "protocol.json").read_text())
        self.assertIn("Coordinator", protocol["runtime_citation_constraint"])
        for role, request_body in zip(roles, requests):
            actual_schema = request_body["response_format"]["json_schema"]["schema"]
            self.assertEqual(set(protocol["response_schemas"][role]["required"]), set(actual_schema["required"]))
            if role == "coordinator":
                allowed = {eid for report in result["reports"] for finding in report["findings"] for eid in finding["evidence_ids"]}
                actual_ids = actual_schema["properties"]["evidence_ids"]["items"]["enum"]
            else:
                channel = {"logs": "logs", "deployment": "deployments", "database": "database_metrics"}[role]
                allowed = {item["id"] for item in self.case[channel]}
                actual_ids = actual_schema["properties"]["findings"]["items"]["properties"]["evidence_ids"]["items"]["enum"]
            self.assertEqual(set(actual_ids), allowed)

    def test_unknown_and_invalid_token_counts_do_not_become_zero(self):
        self.assertIsNone(token_usage(None)["input_tokens"])
        self.assertIsNone(token_usage({"prompt_tokens": True})["input_tokens"])
        self.assertIsNone(token_usage({"completion_tokens": -1})["output_tokens"])
        result = run_incident(self.case, DemoBackend(), self.root)
        self.assertIsNone(result["accounting"]["token_usage"]["total_tokens"])
        self.assertFalse(result["accounting"]["token_usage"]["complete"])

    @patch.dict(os.environ, {}, clear=True)
    def test_invalid_diagnosis_preserves_completion_and_is_validation_failure(self):
        backend = LiveBackend("model", "http://localhost:8080/v1")
        packet = {"id": "invalid-schema", "model": "model", "choices": [
            {"finish_reason": "stop", "message": {"content": '{"agent":"wrong"}'}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 8}}
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(packet).encode())
            with self.assertRaises(RunFailed):
                run_incident(self.case, backend, self.root)
        state = self.assert_failed_without_result()
        self.assertEqual(state["failure_category"], "validation")
        response = next(event["payload"] for event in self.events() if event["event"] == "model_response")
        self.assertEqual(response["response_id"], "invalid-schema")
        self.assertEqual(response["token_usage"]["total_tokens"], 13)

    def test_evaluation_separates_failure_types_wrong_predictions_and_completion(self):
        success = {"status": "completed", "scores": {"root_cause_correct": True, "required_evidence_recall": 1.0, "evidence_precision": 1.0}}
        wrong = copy.deepcopy(success)
        wrong["scores"]["root_cause_correct"] = False
        failed = [{"status": "failed", "failure_category": category, "scores": {"root_cause_correct": None}}
                  for category in ("provider", "parsing", "validation", "infrastructure")]
        summary = summarize_rows([success, wrong, *failed])
        self.assertEqual(summary["diagnosis_accuracy_completed"], .5)
        self.assertEqual(summary["completion_rate"], 2 / 6)
        self.assertEqual(summary["overall_task_success"], 1 / 6)
        self.assertEqual(summary["failure_counts"], dict.fromkeys(("provider", "parsing", "validation", "infrastructure"), 1))
        self.assertIsNone(summarize_rows(failed)["diagnosis_accuracy_completed"])

    def test_saved_diagnosis_can_be_scored_without_inference(self):
        result = run_incident(self.case, DemoBackend(), self.root)
        with patch.object(DemoBackend, "complete", side_effect=AssertionError("No model call allowed")):
            score = score_saved_run(result["output_dir"], self.answers)
        self.assertTrue(score["rows"][0]["scores"]["root_cause_correct"])
        self.assertTrue(Path(score["score_file"]).exists())
        state = json.loads((self.directory() / "state.json").read_text())
        state["status"] = "running"
        write_json(self.directory() / "state.json", state)
        with self.assertRaisesRegex(ValueError, "committed"):
            score_saved_run(result["output_dir"], self.answers)

    def test_complementary_case_has_cross_partition_critical_evidence_without_labels_in_inputs(self):
        cases = load_cases(PROJECT_ROOT / "data/communication_incidents.json")
        answers = json.loads((PROJECT_ROOT / "data/communication_answers.json").read_text())
        validate_answers(cases, answers)
        required = set(answers["COMM-001"]["required_evidence_ids"])
        for channel in ("logs", "deployments", "database_metrics"):
            ids = {item["id"] for item in cases[0][channel]}
            self.assertTrue(required & ids)
            self.assertFalse(required <= ids)
        self.assertNotIn("root_cause", json.dumps(cases))
        # This checks fixture structure, not experimental communication dependence.

    def test_bounded_verification_calls_five_times_then_replays_without_inference(self):
        from handoffforge.backends import Reply
        class Stub(DemoBackend):
            is_model = True
            max_tokens = 4096
            configuration = {"base_url": "http://localhost/v1", "project": "test/project"}
            roles = []
            catalogue_reads = 0
            def list_models(self):
                self.catalogue_reads += 1
                return [self.model]
            def complete(self, role, messages, payload):
                self.roles.append(role)
                return Reply({"ok": True}) if role == "smoke" else super().complete(role, messages, payload)
        backend = Stub()
        journal = self.root / "verification.json"
        first = verify_live(backend, self.case, self.answers, journal_path=journal)
        second = verify_live(backend, self.case, self.answers, journal_path=journal)
        self.assertEqual(backend.roles, ["smoke", "logs", "deployment", "database", "coordinator"])
        self.assertEqual(backend.catalogue_reads, 1)
        self.assertEqual(first, second)
        self.assertEqual(first["reserved_completion_calls"], 5)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(backend.max_tokens, 4096)

    def test_failed_smoke_cannot_be_automatically_retried_or_start_agents(self):
        class Stub(DemoBackend):
            is_model = True
            max_tokens = 4096
            configuration = {}
            attempted = 0
            def list_models(self):
                return [self.model]
            def complete(self, *args):
                self.attempted += 1
                raise ModelError("Simulated invalid output", category="parsing", attempt={"response_id": "failed-smoke"})
        backend = Stub()
        journal = self.root / "verification.json"
        with self.assertRaises(ModelError):
            verify_live(backend, self.case, self.answers, journal_path=journal)
        with self.assertRaisesRegex(RuntimeError, "no automatic"):
            verify_live(backend, self.case, self.answers, journal_path=journal)
        self.assertEqual(backend.attempted, 1)
        saved = json.loads(journal.read_text())
        self.assertEqual(saved["reserved_completion_calls"], 1)
        self.assertEqual(saved["smoke"]["attempt"]["response_id"], "failed-smoke")
        self.assertEqual(saved["incident"]["status"], "not_started")

    def test_catalogue_mismatch_never_spends_a_completion(self):
        class Stub(DemoBackend):
            is_model = True
            max_tokens = 4096
            configuration = {}
            def list_models(self):
                return []
        backend = Stub()
        with patch.object(backend, "complete") as complete:
            with self.assertRaisesRegex(ValueError, "absent"):
                verify_live(backend, self.case, self.answers, journal_path=self.root / "verification.json")
        complete.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    def test_completion_artifacts_redact_the_configured_key(self):
        secret = "dummy-key-for-redaction-test"
        backend = LiveBackend("model", "http://localhost/v1", api_key=secret)
        packet = {"id": "safe-id", "model": "model", "choices": [
            {"finish_reason": "stop", "message": {"content": secret + " malformed output"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4}}
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(packet).encode())
            with self.assertRaises(RunFailed):
                run_incident(self.case, backend, self.root)
        for path in self.directory().iterdir():
            self.assertNotIn(secret, path.read_text())

    @patch.dict(os.environ, {}, clear=True)
    def test_catalogue_uses_get_and_does_not_submit_chat_completions(self):
        backend = LiveBackend("selected", "http://localhost/v1")
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"data":[{"id":"selected"}]}')
            self.assertEqual(backend.list_models(), ["selected"])
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.full_url, "http://localhost/v1/models")

    def test_saved_invalid_citations_are_not_scored_as_valid_predictions(self):
        result = run_incident(self.case, DemoBackend(), self.root)
        path = self.directory() / "result.json"
        saved = json.loads(path.read_text())
        saved["diagnosis"]["evidence_ids"] = ["invented-id"]
        write_json(path, saved)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            score_saved_run(result["output_dir"], self.answers)

    def test_partial_usage_exposes_known_subtotal_without_claiming_complete_total(self):
        trace = Trace(self.root, "usage-test")
        calls = [{"token_usage": token_usage(raw), "is_model_call": True, "outcome": "completed", "seconds": .1}
                 for raw in ({"prompt_tokens": 10, "completion_tokens": 4}, None)]
        usage = accounting(trace, calls)["token_usage"]
        self.assertEqual(usage["known_input_tokens"], 10)
        self.assertEqual(usage["known_total_tokens"], 14)
        self.assertIsNone(usage["input_tokens"])
        self.assertIsNone(usage["total_tokens"])
        self.assertFalse(usage["complete"])
        self.assertEqual(usage["calls_with_incomplete_usage"], 1)

    def test_smoke_schema_failure_is_recorded_and_does_not_start_incident(self):
        from handoffforge.backends import Reply
        class Stub(DemoBackend):
            is_model = True
            max_tokens = 4096
            configuration = {}
            def list_models(self):
                return [self.model]
            def complete(self, *args):
                return Reply({"ok": 1})
        journal = self.root / "verification.json"
        with self.assertRaisesRegex(ValueError, "Smoke output"):
            verify_live(Stub(), self.case, self.answers, journal_path=journal)
        saved = json.loads(journal.read_text())
        self.assertEqual(saved["smoke"]["status"], "failed")
        self.assertEqual(saved["smoke"]["failure_category"], "validation")
        self.assertEqual(saved["incident"]["status"], "not_started")

    def test_failed_incident_preserves_location_and_no_retry_after_smoke(self):
        from handoffforge.backends import Reply
        class Stub(DemoBackend):
            is_model = True
            max_tokens = 4096
            configuration = {}
            attempted = 0
            def list_models(self):
                return [self.model]
            def complete(self, role, *args):
                self.attempted += 1
                if role == "smoke":
                    return Reply({"ok": True})
                raise ModelError("Simulated provider failure")
        backend = Stub()
        journal = self.root / "verification.json"
        with self.assertRaises(RunFailed):
            verify_live(backend, self.case, self.answers, journal_path=journal)
        saved = json.loads(journal.read_text())
        self.assertEqual(saved["reserved_completion_calls"], 5)
        self.assertEqual(saved["incident"]["status"], "failed")
        self.assertTrue((Path(saved["incident"]["run_dir"]) / "state.json").exists())
        with self.assertRaisesRegex(RuntimeError, "no automatic"):
            verify_live(backend, self.case, self.answers, journal_path=journal)
        self.assertEqual(backend.attempted, 2)

    @patch.dict(os.environ, {"WANDB_API_KEY": "dummy-key", "COREWEAVE_MODEL": "selected-model", "COREWEAVE_PROJECT": ""}, clear=True)
    def test_blank_coreweave_project_uses_provider_default_without_project_header(self):
        backend = CoreWeaveBackend()
        self.assertIsNone(backend.project)
        self.assertIsNone(backend.configuration["project"])
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"data":[{"id":"selected-model"}]}')
            self.assertEqual(backend.list_models(), ["selected-model"])
        req = opener.return_value.open.call_args.args[0]
        self.assertIsNone(req.get_header("Openai-project"))

    @patch.dict(os.environ, {"WANDB_API_KEY": "dummy-key", "COREWEAVE_MODEL": "selected-model", "COREWEAVE_PROJECT": "invalid-project-format"}, clear=True)
    def test_nonempty_project_still_requires_entity_project_format(self):
        with self.assertRaisesRegex(ValueError, "entity/project"):
            CoreWeaveBackend()

    @patch.dict(os.environ, {}, clear=True)
    def test_public_configuration_template_never_contains_an_api_key(self):
        from handoffforge.environment import load_env
        load_env(PROJECT_ROOT / ".env.example")
        # Assert a boolean so an accidental secret cannot be printed by unittest.
        self.assertTrue(not bool(os.getenv("WANDB_API_KEY")), "Public template must not contain a configured API key")

    @patch.dict(os.environ, {}, clear=True)
    def test_analysis_only_json_is_still_rejected_without_fallback_or_retry(self):
        backend = LiveBackend("model", "http://localhost/v1")
        packet = {"id": "analysis-only-fixture", "model": "model", "choices": [
            {"finish_reason": "stop", "message": {"content": '{"analysis":"not a specialist report"}'}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 9}}
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(packet).encode())
            with self.assertRaises(RunFailed):
                run_incident(self.case, backend, self.root)
        self.assertEqual(opener.return_value.open.call_count, 1)
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(json.loads(req.data)["response_format"]["type"], "json_schema")
        state = self.assert_failed_without_result()
        self.assertEqual(state["failure_category"], "validation")
        saved = next(event["payload"] for event in self.events() if event["event"] == "model_response")
        self.assertEqual(saved["response_id"], "analysis-only-fixture")
        self.assertEqual(saved["token_usage"]["total_tokens"], 17)

    def test_schema_for_empty_evidence_requires_empty_reports_or_abstention(self):
        specialist = agent_response_schema("database", [])
        self.assertEqual(specialist["properties"]["findings"]["maxItems"], 0)
        self.assertEqual(specialist["properties"]["hypotheses"]["maxItems"], 0)
        coordinator = agent_response_schema("coordinator", [])
        self.assertEqual(coordinator["properties"]["root_cause"]["enum"], ["insufficient_evidence"])
        self.assertEqual(coordinator["properties"]["evidence_ids"]["maxItems"], 0)

    def test_schema_permits_only_citations_from_assigned_partition(self):
        schema = agent_response_schema("logs", ["L1", "L2"])
        for field in ("findings", "hypotheses"):
            ids = schema["properties"][field]["items"]["properties"]["evidence_ids"]["items"]["enum"]
            self.assertEqual(ids, ["L1", "L2"])
            self.assertNotIn("...", ids)
            self.assertNotIn("D1", ids)

    def test_schema_encodes_confidence_range_and_required_nonempty_fields(self):
        report = agent_response_schema("logs", ["L1"])
        hypothesis = report["properties"]["hypotheses"]["items"]["properties"]
        self.assertEqual(hypothesis["confidence"], {"type": "number", "minimum": 0, "maximum": 1})
        self.assertEqual(hypothesis["evidence_ids"]["minItems"], 1)
        self.assertEqual(hypothesis["rationale"]["minLength"], 1)
        diagnosis = agent_response_schema("coordinator", ["L1"])
        self.assertEqual(diagnosis["properties"]["confidence"]["maximum"], 1)
        self.assertEqual(diagnosis["properties"]["recommended_actions"]["minItems"], 1)
        self.assertEqual(diagnosis["properties"]["uncertainty"]["minItems"], 1)
        self.assertEqual(diagnosis["properties"]["evidence_ids"]["minItems"], 0)


if __name__ == "__main__":
    unittest.main()
