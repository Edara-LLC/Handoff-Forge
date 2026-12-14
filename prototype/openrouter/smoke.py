"""One paid synthetic request through OpenRouter, followed by authenticated trace readback."""
import json
from pathlib import Path

from handoffforge import lens_export
from handoffforge.backends import ModelError
from handoffforge.providers import openrouter
from handoffforge.tracing import token_usage, utc_now
from prototype import experiment as shared
from prototype.coach_context import cli as replay, context
from prototype.telemetry import outbox as forge, projection
from prototype.universal.coach import TEXT_LIMITS
from .telemetry import inference_event, isolated_outbox

REVIEW = shared.ROOT / "review/openrouter-20261212"
SMOKE = REVIEW / "smoke"
ROLE = "openrouter_smoke"
CAP = "0.02"
RUN_ID = "openrouter-coreweave-smoke-20261212"


def probe():
    # Use the coach's exact schema shape with a synthetic selector and no historical inputs.
    schema = context.schema(replay.TASK, {"allowed_targets": {"TEST-1@probe": {}}})
    effect = {"metric": "none", "direction": "none", "explanation": ""}
    expected = {"action": "abstain", "approach": "none", "reviewed_prior_attempt_refs": [],
                **{name: "" for name in TEXT_LIMITS}, "target_example_ref": "none",
                "communication_effect": effect, "task_effect": effect,
                "amendment": {"decision_step": "", "report_step": ""}}
    expected["observed_failure"] = "Synthetic transport check."
    messages = [{"role": "system", "content": "Return the exact JSON object from the user. Return only JSON."},
                {"role": "user", "content": json.dumps(expected)}]
    return schema, expected, messages


def project(directory):
    saved = shared.read_json(directory / "call.json")
    attempt = saved["attempt"]
    wire = attempt["wire_request"]
    fp = shared.fingerprint(wire["response_format"])
    call = {"agent": ROLE, "call_id": RUN_ID, "requested_model": wire["model"],
            "response_model": attempt["response_model"], "response_id": attempt["response_id"],
            "started_at": attempt["started_at"], "ended_at": attempt["ended_at"],
            "finish_reason": attempt["finish_reason"], "raw_content": attempt["raw_content"],
            "token_usage": token_usage(attempt["usage"]), "outcome": "returned"}
    settings = {name: wire[name] for name in ("max_tokens", "temperature", "top_p")}
    metadata = {"run_id": RUN_ID, "case_id": "HandoffForge | OpenRouter to CoreWeave synthetic smoke test",
                "protocol_version": "transport-smoke-1", "protocol_fingerprint": fp, "provider_settings": settings}
    record = {"call": call, "messages": wire["messages"], "request_event_id": RUN_ID + ":request",
              "protocol_fingerprint": fp, "provider_settings": settings, "response_format": wire["response_format"],
              "communication_events": [inference_event(attempt)], "message_ids": []}
    payload = {"metadata": metadata, "records": [record], "source_digest": shared.sha(directory / "call.json")}
    projection.check_payload(payload)
    return [("smoke", payload)], [], []


def run(directory=SMOKE):
    old = shared.read_json(shared.POLICY)["settings"]
    backend = openrouter.OpenRouterBackend(**{key: old[key] for key in ("max_tokens", "temperature", "top_p", "timeout")},
                                           max_request_bytes=8000, max_cost_usd=CAP)
    schema, expected, messages = probe()
    body = openrouter.request_body(ROLE, messages, schema, backend.configuration)
    reserved = openrouter.reservation(len(body), backend.max_tokens)
    shared.require(reserved <= backend.cost_cap and len(body) <= backend.max_request_bytes,
                   "Synthetic smoke test exceeds its $0.02 budget or byte limit")
    key = forge.verify_route(forge.SCOPE)
    route = openrouter.get_catalog_route()
    shared.require(backend.max_tokens <= route["max_completion_tokens"]
                   and len(body) + openrouter.CHAT_TEMPLATE_ALLOWANCE + backend.max_tokens <= route["context_length"],
                   "Smoke test exceeds the catalog limits")
    preflight = {"authorized_attempts": 1, "retries": 0, "setup_at": utc_now(), "catalog_route": route,
                 "budget_cap_usd": CAP, "reserved_cost_usd": format(reserved, "f"), "request_bytes": len(body),
                 "inference_endpoint": openrouter.ENDPOINT, "agent_lens": forge.SCOPE}
    directory = Path(directory)
    with replay.commands.execution_lock(directory):
        shared.require(not (directory / "attempt.lock").exists(), "The smoke test's one attempt is already consumed")
        shared.require(not lens_export.query_spans(forge.PROJECT, "handoffforge-" + RUN_ID, key),
                       "A trace already exists for this smoke test")
        shared.write(directory / "preflight.json", preflight)
        shared.exclusive(directory / "attempt.lock")
        shared.write(directory / "state.json", {"status": "dispatch_reserved", "attempts": 1})
        try:
            reply = backend.complete(ROLE, messages, expected, response_schema=schema)
        except ModelError as error:
            shared.write(directory / "call.json", {"attempt": error.attempt, "error": str(error)})
            shared.write(directory / "state.json", {"status": "inference_failed", "attempts": 1})
            raise
        shared.write(directory / "call.json", {"attempt": reply.attempt, "response": reply.value})
        shared.write(directory / "state.json", {"status": "response_saved", "attempts": 1})
        shared.require(reply.value == expected, "Pinned provider's response failed the structured output smoke check")
        seals = {name: shared.sha(directory / name) for name in ("call.json", "state.json")}
        result = isolated_outbox(project).deliver(directory, forge.SCOPE, 1, 1, seals)
        shared.require(result["states"] == {"verified": 1} and result["calls_eligible"] == result["conversations"] == 1,
                       "Agent Lens could not verify the one new conversation by authenticated readback")
        receipt = {"status": "verified", "attempts": 1, "structured_output": "exact_probe_match",
                   "provider_response_id": reply.response_id, "api_gateway": openrouter.GATEWAY,
                   "underlying_provider": reply.attempt["underlying_provider"], "usage": token_usage(reply.usage),
                   "cost_usd": reply.attempt["actual_cost_usd"], "latency_seconds": reply.attempt["seconds"],
                   "call_sha256": seals["call.json"], "telemetry_summary_sha256": shared.sha(directory / "telemetry/summary.json"),
                   "telemetry": result}
        shared.write(directory / "verified.json", receipt)
        return receipt
