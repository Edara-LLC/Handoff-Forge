"""Offline tests for the new gateway. HTTP and Forge network calls are mocked."""
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from handoffforge.backends import ModelError, NoRedirect
from handoffforge.providers import openrouter as provider
from prototype import experiment as shared
from prototype.openrouter import coach, smoke
from prototype.openrouter.telemetry import inference_event

FAKE_KEY = "local-mock-openrouter-credential"
SETTINGS = {"max_tokens": 4096, "temperature": 0.2, "top_p": 1.0, "timeout": 180,
            "max_request_bytes": 24000, "max_cost_usd": "0.021"}


def http_response(value):
    response = io.BytesIO(json.dumps(value).encode())
    response.status = 200
    return response


def completion(value):
    return {"id": "gen-offline-smoke", "provider": "CoreWeave", "model": provider.MODEL,
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
            "usage": {"prompt_tokens": 950, "completion_tokens": 90, "total_tokens": 1040, "cost": 0.0007384}}


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.schema, self.expected, self.messages = smoke.probe()

    def dispatch(self, *, response=None, error=None, settings=None):
        opener = Mock()
        opener.open.side_effect = error
        opener.open.return_value = http_response(completion(self.expected) if response is None else response)
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), patch.object(
                provider.request, "build_opener", return_value=opener) as factory:
            backend = provider.OpenRouterBackend(**(SETTINGS if settings is None else settings))
            try:
                reply = backend.complete(smoke.ROLE, self.messages, self.expected, response_schema=self.schema)
            finally:
                self.opener = opener
        factory.assert_called_once_with(NoRedirect)
        return reply

    def test_pin_only_one_model_and_use_strict_json(self):
        reply = self.dispatch()
        req, = self.opener.open.call_args.args
        body = json.loads(req.data)
        self.assertEqual(req.full_url, provider.ENDPOINT)
        self.assertEqual(req.get_header("Authorization"), "Bearer " + FAKE_KEY)
        self.assertEqual(body["provider"], provider.routing())
        self.assertEqual(body["provider"]["only"], ["coreweave/fp16"])
        self.assertFalse(body["provider"]["allow_fallbacks"])
        self.assertTrue(body["provider"]["require_parameters"])
        self.assertNotIn("models", body)
        self.assertEqual(body["model"], provider.MODEL)
        self.assertEqual(body["response_format"]["json_schema"]["schema"], self.schema)
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        self.assertEqual({k: body[k] for k in ("temperature", "top_p", "max_tokens")},
                         {"temperature": 0.2, "top_p": 1.0, "max_tokens": 4096})
        self.assertEqual(body["messages"], self.messages)
        self.assertEqual(reply.value, self.expected)
        self.assertEqual(inference_event(reply.attempt)["actual_cost_usd"], "0.0007384")
        self.assertEqual(inference_event(reply.attempt)["api_gateway"], "OpenRouter")
        self.assertNotIn(FAKE_KEY, json.dumps(reply.attempt))
        self.opener.open.assert_called_once()

    def test_coreweave_and_model_must_be_confirmed_by_response(self):
        for override in ({"provider": "Other"}, {"provider": None}, {"model": "other/model"}):
            with self.subTest(override=override), self.assertRaisesRegex(ModelError, "pinned CoreWeave") as caught:
                self.dispatch(response={**completion(self.expected), **override})
            self.opener.open.assert_called_once()
            self.assertEqual(caught.exception.attempt["actual_cost_usd"], "0.0007384")

    def test_requires_consistent_usage_and_actual_cost(self):
        for override in ({"cost": None}, {"cost": 0.1}, {"total_tokens": 1}, {"total_tokens": None}, {"is_byok": True}):
            with self.subTest(override=override), self.assertRaises(ModelError):
                response = completion(self.expected)
                response["usage"].update(override)
                self.dispatch(response=response)
            self.opener.open.assert_called_once()

    def test_rejects_non_json_duplicate_keys_and_truncation(self):
        for text, reason in (("plain text", "stop"), ('{"x":1,"x":2}', "stop"), ("{}", "length")):
            response = completion(self.expected)
            response["choices"] = [{"message": {"content": text}, "finish_reason": reason}]
            with self.subTest(reason=reason, text=text), self.assertRaises(ModelError) as caught:
                self.dispatch(response=response)
            self.opener.open.assert_called_once()
            self.assertEqual(caught.exception.category, "parsing")

    def test_provider_error_is_single_attempt_and_redacted(self):
        error = HTTPError(provider.ENDPOINT, 429, FAKE_KEY, {}, io.BytesIO(FAKE_KEY.encode()))
        with self.assertRaisesRegex(ModelError, "HTTP 429") as caught:
            self.dispatch(error=error)
        self.assertNotIn(FAKE_KEY, str(caught.exception))
        self.opener.open.assert_called_once()

    def test_budget_rejects_before_a_socket_is_opened(self):
        for settings in ({"max_cost_usd": "0.001"}, {"max_request_bytes": 10}, {"wire_sha256": "wrong"}):
            with self.subTest(settings=settings), self.assertRaises(ModelError):
                self.dispatch(settings={**SETTINGS, **settings})
            self.opener.open.assert_not_called()

    def test_requires_the_openrouter_key_and_does_not_fall_back(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "WANDB_API_KEY": "irrelevant"}):
            with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                provider.OpenRouterBackend(**SETTINGS)

    def test_catalog_proves_route_price_and_json_parameters(self):
        endpoint = {"tag": provider.ROUTE, "provider_name": provider.PROVIDER, "model_id": provider.MODEL,
                    "status": 0, "context_length": 128000, "max_completion_tokens": 115200,
                    "pricing": {"prompt": "0.00000071", "completion": "0.00000071"},
                    "supported_parameters": ["structured_outputs", "response_format", "max_tokens", "temperature", "top_p"]}
        self.assertEqual(provider.validate_catalog({"data": {"endpoints": [endpoint]}})["tag"], provider.ROUTE)
        for override in ({"pricing": {"prompt": "0.001", "completion": "0"}}, {"supported_parameters": []},
                         {"status": 1}, {"tag": "other"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                provider.validate_catalog({"data": {"endpoints": [{**endpoint, **override}]}})


class ScopeTests(unittest.TestCase):
    def test_probe_reserves_less_than_two_cents(self):
        schema, _, messages = smoke.probe()
        body = provider.request_body(smoke.ROLE, messages, schema, SETTINGS)
        self.assertLess(provider.reservation(len(body), SETTINGS["max_tokens"]), Decimal(smoke.CAP))

    def test_paid_smoke_cannot_repeat_and_requires_verified_readback(self):
        _, expected, _ = smoke.probe()
        opener = Mock()
        opener.open.return_value = http_response(completion(expected))
        outbox = Mock()
        outbox.deliver.return_value = {"states": {"failed": 1}, "calls_eligible": 1, "conversations": 1}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), patch.object(
                smoke.forge, "verify_route", return_value="forge-fixture"), patch.object(
                smoke.lens_export, "query_spans", return_value=[]), patch.object(
                provider, "get_catalog_route", return_value={"max_completion_tokens": 8192, "context_length": 128000}), patch.object(
                provider.request, "build_opener", return_value=opener), patch.object(smoke, "isolated_outbox", return_value=outbox):
            with self.assertRaisesRegex(ValueError, "authenticated readback"):
                smoke.run(Path(tmp))
            self.assertFalse((Path(tmp) / "verified.json").exists())
            with self.assertRaisesRegex(ValueError, "already consumed"):
                smoke.run(Path(tmp))
            self.assertEqual(smoke.project(Path(tmp))[0][0][1]["records"][0]["communication_events"][0]["api_gateway"],
                             "OpenRouter")
        opener.open.assert_called_once()

    def test_replay_reuses_exact_prompts_data_policies_and_schema(self):
        directory = shared.ROOT_RUNS / "offline-openrouter-in-memory-freeze"
        with patch.object(coach, "verified_smoke", return_value="verified-fake"), patch.object(
                coach, "test_receipt", return_value="passed-fake"):
            new, _ = coach.frozen_for(directory)
        old = shared.read_json(coach.ORIGIN / "frozen-private.json")
        for name in ("coach_instruction", "coach_schema", "policy", "development", "selection", "quality", "regressions",
                     "baseline", "baseline_fingerprint", "holdout_fingerprint", "holdout_schedule", "selection_schedules"):
            self.assertEqual(new[name], old[name], name)
        self.assertEqual(new["settings"]["temperature"], old["settings"]["temperature"])
        self.assertEqual(new["settings"]["max_tokens"], old["settings"]["max_tokens"])
        self.assertLessEqual(new["openrouter_wire"]["bytes"], old["policy"]["max_request_bytes"])

    def test_new_freeze_and_mock_execution_use_existing_admission_and_once_only_gate(self):
        with tempfile.TemporaryDirectory(dir=shared.ROOT_RUNS) as tmp, patch.object(
                coach, "verified_smoke", return_value="verified-fake"), patch.object(
                coach, "test_receipt", return_value="passed-fake"), patch.object(
                coach.replay.engine.adapter, "test_receipt", return_value="passed-fake"), patch.object(
                coach.replay.commands, "checked_test_receipt", return_value="passed-fake"), patch.dict(
                os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}):
            directory = Path(tmp)
            directory.rmdir()
            report = coach.prepare(directory)
            fingerprint = report["plan"]["fingerprint"]
            with self.assertRaisesRegex(ValueError, "Exact OpenRouter authorization"):
                coach.run(directory, "wrong")
            self.assertFalse((directory / "run.lock").exists())
            proposal = {"action": "abstain", "target_example_ref": "wrong"}
            opener = Mock()
            opener.open.return_value = http_response(completion(proposal))
            with patch.object(provider.request, "build_opener", return_value=opener), patch.object(
                    coach.replay.commands, "finish", return_value={"telemetry": {"states": {"verified": 1}}}), patch.object(
                    provider, "get_catalog_route", return_value={"max_completion_tokens": 8192, "context_length": 128000}), patch.object(
                    coach.forge, "verify_route", return_value="local-fixture"):
                coach.run(directory, fingerprint)
            opener.open.assert_called_once()
            state = shared.state_at(directory)
            self.assertEqual(state["counts"], {"agent": 0, "coach": 1})
            self.assertEqual(state["selected"], report["plan"]["initial_parent"])
            self.assertEqual(state["cycles"][0]["decision"], "rejected")
            self.assertFalse((directory / "holdout.lock").exists())
            groups, _, _ = coach.projected_coach(directory)
            self.assertEqual(groups[0][1]["records"][0]["communication_events"][-1]["underlying_provider"], "CoreWeave")
            with self.assertRaisesRegex(ValueError, "already used"):
                coach.preflight(directory)


if __name__ == "__main__":
    unittest.main()
