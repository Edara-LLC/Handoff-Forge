"""Bind the unchanged coach-context replay to a new OpenRouter authorization."""
import json
from hashlib import sha256
from pathlib import Path
import shutil

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coach_context import cli as original_replay
from prototype.incident import engine as helpers
from prototype.telemetry import outbox as forge, projection
from . import smoke
from .telemetry import inference_event, isolated_outbox

ORIGIN = shared.ROOT / "runs/prototype/incident-coach-context-replay-20261211"
ORIGIN_FINGERPRINT = "e94ca5c1e1d6103a73afee3b1ad49c5e77169921022bdab39ff4da949e0a58b6"
EXPERIMENT = shared.ROOT / "runs/prototype/incident-coach-context-openrouter-20261212"
RECEIPT = smoke.REVIEW / "OFFLINE_TEST_RECEIPT.json"
CAP = "0.021"
replay = helpers.isolated(original_replay, "prototype.coach_context._openrouter_replay")


def sources():
    paths = [*Path(__file__).parent.rglob("*.py"), *Path(openrouter.__file__).parent.glob("*.py")]
    return {**original_replay.sources(), **{p.relative_to(shared.ROOT).as_posix(): shared.sha(p) for p in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt["source_fingerprint"] == shared.fingerprint(sources()) and receipt["passed"] > 0
                   and receipt["failures"] == receipt["errors"] == 0,
                   "The OpenRouter offline test receipt does not match the sources")
    for filename, digest in receipt["logs"].items():
        path = (RECEIPT.parent / filename).resolve()
        shared.require(path.parent == RECEIPT.parent and shared.sha(path) == digest, "Offline test log changed")
    return shared.sha(RECEIPT)


def verified_smoke():
    receipt = shared.read_json(smoke.SMOKE / "verified.json")
    shared.require(receipt["status"] == "verified" and receipt["attempts"] == 1
                   and receipt["call_sha256"] == shared.sha(smoke.SMOKE / "call.json")
                   and receipt["telemetry_summary_sha256"] == shared.sha(smoke.SMOKE / "telemetry/summary.json")
                   and receipt["telemetry"]["states"] == {"verified": 1},
                   "The authenticated smoke receipt is absent or its sealed artifacts changed")
    return shared.sha(smoke.SMOKE / "verified.json")


def configure(settings, max_request_bytes):
    return {**settings, "base_url": openrouter.BASE_URL, "project": None, "api_gateway": openrouter.GATEWAY,
            "underlying_provider": openrouter.PROVIDER, "routing": openrouter.routing(),
            "max_request_bytes": max_request_bytes, "max_cost_usd": CAP}


def backend_for(frozen):
    settings = frozen["settings"]
    keys = ("max_tokens", "temperature", "top_p", "timeout", "max_request_bytes", "max_cost_usd")
    backend = openrouter.OpenRouterBackend(**{key: settings[key] for key in keys},
                                           wire_sha256=frozen["openrouter_wire"]["sha256"])
    check_backend(backend, frozen)
    return backend


def check_backend(backend, frozen):
    shared.require(not frozen["simulated"] and isinstance(backend, openrouter.OpenRouterBackend)
                   and backend.configuration == frozen["settings"] and backend.model == frozen["model"]
                   and backend.wire_sha256 == frozen["openrouter_wire"]["sha256"],
                   "The backend must use the frozen OpenRouter and CoreWeave route")


replay.runtime.check_backend = check_backend
replay.runtime.sources = replay.engine.adapter.sources = sources
replay.engine.adapter.test_receipt = replay.commands.checked_test_receipt = test_receipt
replay.commands.sources = sources


def projected_coach(directory):
    groups, omitted, unprojected = replay.telemetry.sealed_groups(directory)
    state = shared.state_at(directory)
    attempts = {entry["attempt_id"]: shared.read_json(directory / entry["file"]) for entry in state["attempts"]}
    for _, payload in groups:
        for record in payload["records"]:
            attempt = attempts[record["call"]["call_id"]]
            shared.require(attempt["status"] == "returned", "No JSON response with verified routing to publish")
            record["communication_events"].append(inference_event(attempt["provider"]))
        projection.check_payload(payload)
    return groups, omitted, unprojected


replay.commands.outbox = isolated_outbox(projected_coach)


def frozen_for(directory):
    _, old, old_state = original_replay.runtime.load(ORIGIN)
    manifest = shared.read_json(ORIGIN / "manifest.json")
    shared.require(shared.fingerprint(old) == ORIGIN_FINGERPRINT and old_state["status"] == "completed"
                   and old_state["selected"] == old["baseline_fingerprint"] and not (ORIGIN / "holdout.lock").exists(),
                   "The original sealed coach-context experiment or selected parent changed")
    new = {**old, "experiment": directory.name, "model": openrouter.MODEL,
           "settings": configure(old["settings"], old["policy"]["max_request_bytes"]), "sources": sources(),
           "test_receipt_sha256": test_receipt(), "openrouter_smoke_receipt_sha256": verified_smoke(),
           "previous_inference_fingerprint": ORIGIN_FINGERPRINT}
    _, _, _, packet, _ = original_replay.checked_archive()
    messages = [{"role": "system", "content": new["coach_instruction"]},
                {"role": "user", "content": json.dumps(packet, ensure_ascii=False)}]
    body = openrouter.request_body("prototype_coach", messages, new["coach_schema"], new["settings"])
    reserved = openrouter.reservation(len(body), new["settings"]["max_tokens"])
    bounds = new["policy"]
    shared.require(len(body) <= bounds["max_request_bytes"] and reserved <= openrouter.dollar_value(CAP)
                   and bounds["total"] == bounds["max_coach_attempts"] == bounds["cycles"] == 1
                   and bounds["max_agent_attempts"] == 0, "Prepared coach request exceeds its byte, cost or call limit")
    projection.check_payload({"records": [{"messages": messages}], "request": json.loads(body)})
    new["openrouter_wire"] = {"bytes": len(body), "sha256": sha256(body).hexdigest(),
                              "reservation_usd": format(reserved, "f")}
    return new, manifest


def prepare(path=EXPERIMENT):
    directory = shared.folder(path)
    frozen, manifest = frozen_for(directory)
    directory.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(ORIGIN / "holdout-private.json", directory / "holdout-private.json")
    shared.write(directory / "frozen-private.json", frozen)
    shared.write(directory / "manifest.json", {**manifest, "fingerprint": shared.fingerprint(frozen),
                                               "created_at": utc_now()})
    shared.save_state(directory, shared.new_state(frozen))
    plan = replay.commands.combined_plan(directory, frozen, "agent_lens")
    shared.write(directory / replay.commands.PLAN, plan)
    return preflight(directory)


def preflight(path=EXPERIMENT):
    directory, frozen, _, plan = replay.commands.load_plan(path)
    expected, _ = frozen_for(directory)
    shared.require(frozen == expected and not (directory / replay.commands.AUTH).exists(),
                   "OpenRouter coach freeze changed or authorization was already used")
    report = replay.runtime.preflight(directory)
    return {"plan": plan, "inference": report, "wire_request": frozen["openrouter_wire"],
            "routing": frozen["settings"]["routing"], "max_cost_usd": CAP, "new_inference_attempts": 0}


def run(path, approval):
    report = preflight(path)
    shared.require(approval == report["plan"]["fingerprint"], "Exact OpenRouter authorization fingerprint required")
    _, frozen, _, plan = replay.commands.load_plan(path)
    backend = backend_for(frozen)
    forge.verify_route(plan["telemetry"]["destination"])
    route = openrouter.get_catalog_route()
    shared.require(frozen["policy"]["max_output_tokens"] <= route["max_completion_tokens"]
                   and frozen["openrouter_wire"]["bytes"] + openrouter.CHAT_TEMPLATE_ALLOWANCE + backend.max_tokens
                   <= route["context_length"], "Prepared coach request exceeds catalog limits")
    result = replay.commands.run(path, approval, backend)
    shared.require(result["telemetry"].get("states") == {"verified": 1},
                   "Agent Lens did not verify the coach trace; inspect the sealed experiment and receipts")
    return result
