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

from handoffforge.backends import CoreWeaveBackend, DemoBackend, LiveBackend, ModelError, Reply
from handoffforge.cli import main
from handoffforge.contracts import validate_case, validate_diagnosis, validate_report
from handoffforge.environment import load_env
from handoffforge.evaluation import evaluate, load_cases, score_diagnosis
from handoffforge.runner import PROJECT_ROOT, load_harness, run_incident


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT)
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.cases = load_cases()
        self.answers = json.loads((PROJECT_ROOT / "data/answers.json").read_text(encoding="utf-8"))

    def run_case(self, backend=None, index=0):
        return run_incident(self.cases[index], backend or DemoBackend(), self.output)

    def test_demo_suite_and_persisted_outputs(self):
        result = evaluate(self.cases, self.answers, DemoBackend(), self.output)
        self.assertEqual((result["completed"], result["failed"], result["accuracy"]), (6, 0, 1.0))
        self.assertEqual(result["required_evidence_recall"], 1.0)
        self.assertTrue((Path(result["output_dir"]) / "evaluation.md").exists())

    def test_specialist_partitioning_and_coordinator_handoffs(self):
        class Spy(DemoBackend):
            calls = []

            def complete(self, role, messages, payload):
                self.calls.append((role, copy.deepcopy(payload)))
                return super().complete(role, messages, payload)

        spy = Spy()
        result = self.run_case(spy)
        self.assertEqual([role for role, _ in spy.calls], ["logs", "deployment", "database", "coordinator"])
        for (_, payload), channel in zip(spy.calls, ("logs", "deployments", "database_metrics")):
            self.assertEqual(payload["observations"], self.cases[0][channel])
            self.assertEqual(set(payload), {"incident", "observations"})
        coordinator_payload = spy.calls[-1][1]
        self.assertEqual(set(coordinator_payload), {"incident", "reports"})
        self.assertEqual(coordinator_payload["reports"], result["reports"])

    def test_answers_are_not_sent_or_written_into_agent_traces(self):
        result = self.run_case()
        trace = (Path(result["output_dir"]) / "trace.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("required_evidence_ids", trace)
        self.assertNotIn("relevant_evidence_ids", trace)
        self.assertNotIn('"expected"', trace)
        events = [json.loads(line) for line in trace.splitlines()]
        self.assertEqual([row["sequence"] for row in events], list(range(1, len(events) + 1)))
        self.assertEqual(sum(row["event"] == "handoff" for row in events), 3)
        self.assertEqual(events[-1]["event"], "run_outputs_ready")
        self.assertEqual(json.loads((Path(result["output_dir"]) / "state.json").read_text())["status"], "completed")

    def test_ground_truth_in_incident_is_rejected(self):
        case = copy.deepcopy(self.cases[0])
        case["expected"] = "connection_pool_exhaustion"
        with self.assertRaisesRegex(ValueError, "keep answers separate"):
            validate_case(case)

    def test_duplicate_evidence_ids_are_rejected(self):
        case = copy.deepcopy(self.cases[0])
        case["database_metrics"][0]["id"] = "L1"
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_case(case)

    def test_cross_partition_evidence_and_nonfinite_confidence_rejected(self):
        payload = {"observations": self.cases[0]["logs"]}
        report = DemoBackend().complete("logs", [], payload).value
        report["hypotheses"][0]["evidence_ids"] = ["M1"]
        with self.assertRaisesRegex(ValueError, "unavailable"):
            validate_report(report, "logs", {"L1", "L2"})
        report["hypotheses"][0]["evidence_ids"] = ["L1"]
        for invalid in (True, float("nan"), float("inf"), 1.1, -0.1):
            report["hypotheses"][0]["confidence"] = invalid
            with self.assertRaises(ValueError):
                validate_report(report, "logs", {"L1", "L2"})

    def test_bad_model_output_fails_with_durable_trace(self):
        class BadBackend(DemoBackend):
            def complete(self, role, messages, payload):
                return Reply({"agent": "made-up"})

        with self.assertRaisesRegex(RuntimeError, "trace saved"):
            self.run_case(BadBackend())
        directory = next(self.output.iterdir())
        self.assertEqual(json.loads((directory / "state.json").read_text())["status"], "failed")
        self.assertFalse((directory / "failure.json").exists())
        self.assertFalse((directory / "result.json").exists())
        events = [json.loads(row) for row in (directory / "trace.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["event"], "run_failed")

    def test_failure_counts_against_suite_accuracy(self):
        class Broken(DemoBackend):
            def complete(self, *args):
                raise ModelError("Provider unavailable")

        result = evaluate(self.cases[:1], {"INC-001": self.answers["INC-001"]}, Broken(), self.output)
        self.assertEqual((result["completed"], result["failed"], result["accuracy"]), (0, 1, 0))
        self.assertIsNone(result["evidence_precision"])

    def test_coordinator_cannot_invent_citations(self):
        diagnosis = self.run_case()["diagnosis"]
        diagnosis["evidence_ids"] = ["NONEXISTENT"]
        with self.assertRaisesRegex(ValueError, "unavailable"):
            validate_diagnosis(diagnosis, {"L1", "M1"})

    def test_empty_observations_and_conflicting_reports_abstain(self):
        empty = {"id": "EMPTY", "summary": "No telemetry.", "logs": [], "deployments": [], "database_metrics": []}
        self.assertEqual(run_incident(empty, DemoBackend(), self.output)["diagnosis"]["root_cause"], "insufficient_evidence")
        reports = [{"agent": "logs", "hypotheses": [
            {"root_cause": "slow_query", "confidence": .9, "evidence_ids": ["L1"], "rationale": "Slow query"},
            {"root_cause": "upstream_dependency", "confidence": .9, "evidence_ids": ["L2"], "rationale": "Timeout"}]}]
        self.assertEqual(DemoBackend.coordinate(reports)["root_cause"], "insufficient_evidence")

    def test_scorer_penalizes_wrong_diagnosis_and_missing_evidence(self):
        score = score_diagnosis({"root_cause": "slow_query", "evidence_ids": ["L2"]}, self.answers["INC-001"])
        self.assertFalse(score["root_cause_correct"])
        self.assertEqual(score["required_evidence_recall"], 0)

    def test_answer_key_mismatch_prevents_inference(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            evaluate(self.cases, {}, DemoBackend(), self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_prompt_change_changes_harness_fingerprint(self):
        harness = load_harness()
        first = run_incident(self.cases[0], DemoBackend(), self.output, harness)
        harness["prompts"]["coordinator"] += "\nState competing hypotheses."
        second = run_incident(self.cases[0], DemoBackend(), self.output, harness)
        self.assertNotEqual(first["harness_fingerprint"], second["harness_fingerprint"])

    @patch.dict(os.environ, {}, clear=True)
    def test_env_file_loading_and_process_precedence(self):
        env_file = self.output / ".env"
        env_file.write_text('# local config\nWANDB_API_KEY="example-secret"\nCOREWEAVE_PROJECT=team/test\n', encoding="utf-8")
        os.environ["COREWEAVE_PROJECT"] = "existing/project"
        load_env(env_file)
        self.assertEqual(os.environ["WANDB_API_KEY"], "example-secret")
        self.assertEqual(os.environ["COREWEAVE_PROJECT"], "existing/project")

    @patch.dict(os.environ, {"WANDB_API_KEY": "example-secret", "COREWEAVE_PROJECT": "team/project",
                            "COREWEAVE_MODEL": "example-model"}, clear=True)
    def test_coreweave_http_contract_and_credentials_stay_out_of_config(self):
        backend = CoreWeaveBackend()
        envelope = {"id": "completion-1", "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 5}}
        response = io.BytesIO(json.dumps(envelope).encode())
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = response
            reply = backend.complete("logs", [{"role": "user", "content": "example"}], {})
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.inference.wandb.ai/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer example-secret")
        self.assertEqual(req.get_header("Openai-project"), "team/project")
        self.assertEqual(json.loads(req.data)["response_format"], {"type": "json_object"})
        self.assertEqual(reply.value, {"ok": True})
        self.assertEqual(reply.usage["prompt_tokens"], 100)
        self.assertNotIn("example-secret", json.dumps(backend.configuration))

    @patch.dict(os.environ, {}, clear=True)
    def test_coreweave_missing_settings_fail_before_network(self):
        with self.assertRaisesRegex(ValueError, "WANDB_API_KEY"):
            CoreWeaveBackend()

    @patch.dict(os.environ, {}, clear=True)
    def test_http_failures_and_truncated_completions_not_accepted(self):
        backend = LiveBackend("test-model", "http://localhost:8080/v1")
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError("http://localhost", 401, "unauthorized", {}, None)
            with self.assertRaisesRegex(ModelError, "HTTP 401"):
                backend.complete("logs", [], {})
        envelope = {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]}
        with patch("handoffforge.backends.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(envelope).encode())
            with self.assertRaisesRegex(ModelError, "did not finish"):
                backend.complete("logs", [], {})

    @patch.dict(os.environ, {}, clear=True)
    def test_credential_redirects_and_insecure_remote_urls_rejected(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            LiveBackend("test", "http://example.org/v1")
        with self.assertRaisesRegex(ValueError, "credentials"):
            LiveBackend("test", "https://user:password@example.org/v1")

    def test_unknown_case_returns_nonzero(self):
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(main(["demo", "--case", "unknown", "--output", str(self.output)]), 1)
        self.assertIn("Unknown case", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
