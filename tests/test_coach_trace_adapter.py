"""Offline conversion and SDK-schema checks; never export or invoke inference."""
import copy
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from handoffforge.coach_trace_adapter import convert_saved_coach
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT

SOURCE = PROJECT_ROOT / "runs/milestone5/proposer-v33-20261203"


class AdapterTests(unittest.TestCase):
    def test_actual_saved_request_response_usage_and_compilation_failure_are_preserved(self):
        call = json.loads((SOURCE / "proposal-call.json").read_text(encoding="utf-8"))
        attempt = json.loads((SOURCE / "attempts/0001.json").read_text(encoding="utf-8"))
        bundle = convert_saved_coach(SOURCE)
        self.assertEqual(bundle["messages"], call["messages"])
        self.assertEqual(bundle["output_messages"][0]["content"], call["raw_content"])
        self.assertEqual(bundle["llm"]["response_id"], call["response_id"])
        self.assertEqual(bundle["llm"]["usage"]["total_tokens"], 12770)
        self.assertEqual(bundle["llm"]["started_at"], attempt["response"]["started_at"])
        self.assertEqual(bundle["llm"]["ended_at"], attempt["response"]["ended_at"])
        self.assertEqual(bundle["attributes"]["handoffforge.attempt_id"], attempt["attempt_id"])
        self.assertEqual(bundle["attributes"]["handoffforge.compilation"]["error"], call["error"])
        self.assertFalse(bundle["readback_verified"])
        self.assertFalse(bundle["remote_export_performed"])

    def test_conversion_is_deterministic_readonly_and_cannot_make_network_calls(self):
        original = {p.relative_to(SOURCE): p.read_bytes() for p in SOURCE.rglob("*") if p.is_file()}
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("No network")), patch("socket.create_connection", side_effect=AssertionError("No sockets")):
            self.assertEqual(convert_saved_coach(SOURCE), convert_saved_coach(SOURCE))
        self.assertEqual(original, {p.relative_to(SOURCE): p.read_bytes() for p in SOURCE.rglob("*") if p.is_file()})

    def test_sdk_llm_message_and_usage_constructors_accept_the_offline_projection(self):
        from coreweave.forge.agentlens.tracing import LLM, Message, Usage
        value = copy.deepcopy(convert_saved_coach(SOURCE)["llm"])
        value["input_messages"] = [Message(**m) for m in value["input_messages"]]
        value["output_messages"] = [Message(**m) for m in value["output_messages"]]
        value["usage"] = Usage(**value["usage"])
        for key in ["started_at", "ended_at"]:
            value[key] = datetime.fromisoformat(value[key])
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("No network")):
            self.assertIsNotNone(LLM(**value))

    def clone(self):
        temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "runs/milestone5")
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name) / SOURCE.name
        shutil.copytree(SOURCE, directory)
        return directory

    def test_private_evaluator_and_ledger_contents_are_not_projected(self):
        directory = self.clone()
        frozen = json.loads((directory / "frozen.json").read_text(encoding="utf-8"))
        frozen["answers"] = {"private": "PRIVATE_ANSWER_SENTINEL"}
        frozen["annotations"] = {"private": "PRIVATE_RUBRIC_SENTINEL"}
        (directory / "frozen.json").write_text(json.dumps(frozen), encoding="utf-8")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        manifest["frozen_fingerprint"] = fingerprint(frozen)
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        raw = json.dumps(convert_saved_coach(directory))
        self.assertNotIn("PRIVATE_ANSWER_SENTINEL", raw)
        self.assertNotIn("PRIVATE_RUBRIC_SENTINEL", raw)
        for key in ["Authorization", "WANDB_API_KEY", "feedback-records-private.json"]:
            self.assertNotIn(key, raw)

    def test_record_tampering_or_untrusted_record_path_is_rejected(self):
        directory = self.clone()
        call = json.loads((directory / "proposal-call.json").read_text(encoding="utf-8"))
        call["raw_content"] += "tampered"
        (directory / "proposal-call.json").write_text(json.dumps(call), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "seal mismatch"):
            convert_saved_coach(directory)
        with self.assertRaises(ValueError):
            convert_saved_coach(PROJECT_ROOT / "review")

    def test_attempt_path_cannot_become_a_file_read_or_remote_action(self):
        directory = self.clone()
        journal = json.loads((directory / "experiment.json").read_text(encoding="utf-8"))
        journal["attempts"][0]["record_file"] = "../../.env"
        (directory / "experiment.json").write_text(json.dumps(journal), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "identity"):
            convert_saved_coach(directory)


if __name__ == "__main__":
    unittest.main()
