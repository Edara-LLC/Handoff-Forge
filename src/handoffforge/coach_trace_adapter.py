"""Offline V3.3 coach-to-Agent-Lens conversion. No SDK, network or inference calls."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from .backends import json_response_format
from .contracts import require
from .feedback_v3 import serialize_packet
from .protocol import fingerprint
from .runner import PROJECT_ROOT


def convert_saved_coach(directory):
    directory = Path(directory).resolve()
    require(directory.is_relative_to((PROJECT_ROOT / "runs/milestone5").resolve()), "Coach experiment outside allowlisted root")
    def load(name):
        path = (directory / name).resolve()
        require(path.is_relative_to(directory) and path.is_file() and path.stat().st_size < 4_000_000,
                "Invalid fixed artifact path")
        return json.loads(path.read_text(encoding="utf-8"))
    def digest(name):
        path = (directory / name).resolve()
        require(path.is_relative_to(directory), "Source digest path escape")
        return hashlib.sha256(path.read_bytes()).hexdigest()
    frozen, manifest, journal = load("frozen.json"), load("manifest.json"), load("experiment.json")
    require(manifest["experiment_id"] == directory.name, "Experiment directory/identity mismatch")
    call, attempt, seal = load("proposal-call.json"), load("attempts/0001.json"), load("proposal-seal.json")
    require(frozen["optimizer_version"] == "3.3.0" and frozen["execution_kind"] == "live"
            and fingerprint(frozen) == manifest["frozen_fingerprint"], "Unsupported or altered coach freeze")
    require(len(journal["attempts"]) == 1 and not journal["trials"] and journal["phase_b"] == "not_started"
            and journal["phase_a"] in {"stopped", "awaiting_proposal_review"}, "Only one terminal Phase A is supported")
    item = journal["attempts"][0]
    require(item["record_file"] == "attempts/0001.json" and item["phase"] == "A" and item["role"] == "protocol_proposer"
            and attempt["attempt_id"] == item["attempt_id"] and not attempt["simulated"] and not call["simulated"],
            "Attempt identity or execution mode mismatch")
    require(seal["proposal-call.json"] == digest("proposal-call.json"), "Proposal seal mismatch")
    expected = [{"role": "system", "content": frozen["coach_contract"]["instruction"]},
                {"role": "user", "content": serialize_packet(frozen["packet"])}]
    require(call["messages"] == attempt["messages"] == expected and attempt["payload"] == frozen["packet"]
            and attempt["response_schema"] == frozen["coach_contract"]["schema"]
            and call["response_format"] == json_response_format("protocol_proposer", frozen["coach_contract"]["schema"]),
            "Saved request differs from frozen public contract")
    response = attempt["response"]
    require(call["raw_content"] == response["raw_content"] and call.get("value") == attempt.get("value")
            and call["response_id"] == response["response_id"] and call["usage"] == response["usage"]
            and call["token_usage"] == attempt["token_usage"], "Saved response/accounting mismatch")
    require(call["requested_model"] == call["response_model"] == frozen["model"], "Model identity mismatch")
    settings = {key: frozen["settings"][key] for key in ["base_url", "timeout", "max_tokens", "temperature", "top_p"]}
    url = urlsplit(settings["base_url"])
    require(url.scheme == "https" and not (url.username or url.password or url.query or url.fragment), "Unsafe provider metadata URL")
    # Explicit whitelist only: never copy frozen answers, criteria, ledger, paths or headers.
    parent = fingerprint(frozen["protocol"])
    compilation = {"outcome": call["outcome"], "error_type": call.get("error_type"), "error": call.get("error"),
                   "provider_succeeded": call["http_status"] == 200 and call["finish_reason"] == "stop"}
    attrs = {"handoffforge.experiment_id": directory.name, "handoffforge.attempt_id": item["attempt_id"],
             "handoffforge.parent_protocol_fingerprint": parent, "handoffforge.frozen_fingerprint": fingerprint(frozen),
             "handoffforge.compilation": compilation, "handoffforge.http_status": call["http_status"],
             "handoffforge.provider_seconds": call["seconds"], "handoffforge.attempt_seconds": attempt["seconds"],
             "handoffforge.original_usage": call["token_usage"],
             "handoffforge.artifact_sha256": {name: digest(name) for name in ["proposal-call.json", "attempts/0001.json", "proposal-seal.json"]}}
    usage = call["token_usage"]
    llm = {"model": call["requested_model"], "provider_name": "coreweave", "response_id": call["response_id"],
           "response_model": call["response_model"], "input_messages": call["messages"],
           "output_messages": [{"role": "assistant", "content": call["raw_content"]}],
           "usage": {"input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"], "total_tokens": usage["total_tokens"]},
           "finish_reasons": [call["finish_reason"]], "started_at": response["started_at"], "ended_at": response["ended_at"],
           "request_max_tokens": settings["max_tokens"], "request_temperature": settings["temperature"], "request_top_p": settings["top_p"]}
    return {"format_version": "saved-coach-offline-1.0", "remote_export_performed": False,
            "readback_verified": False, "inference_calls_for_conversion": 0,
            "conversation_id": "handoffforge-coach-" + directory.name + "-" + item["attempt_id"],
            "agent_name": "protocol_proposer", "agent_version": frozen["optimizer_version"],
            "messages": call["messages"], "output_messages": llm["output_messages"], "llm": llm,
            "response_format": call["response_format"], "provider_settings": settings, "attributes": attrs,
            "provenance": {"experiment_id": directory.name, "attempt_id": item["attempt_id"],
                           "provider_started_at": response["started_at"], "provider_ended_at": response["ended_at"],
                           "controller_started_at": call["started_at"], "controller_ended_at": call["ended_at"],
                           "note": "Conversation ID is deterministically derived, not an existing remote trace ID. No agent investigations or delivery events are invented."}}
