"""Optional Agent Lens batch export and authenticated readback; zero inference.

Only recorded real requests/responses are eligible. No answer keys, evaluator
annotations, environment dumps, synthetic supervisors or tool calls are sent.
"""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from urllib import error, request

from .backends import NoRedirect
from .contracts import require
from .evidence import DEVELOPMENT, read_json
from .evaluation import load_cases
from .runner import PROJECT_ROOT
from .protocol import fingerprint
from .storage import write_json

TRACE_BASE = "https://trace.wandb.ai"


def saved_calls(directory):
    directory = Path(directory)
    metadata = read_json(directory / "metadata.json")
    case = read_json(directory / "incident.json")
    require(metadata["case_fingerprint"] == fingerprint(case), "Incident integrity mismatch")
    public_cases = [c for p in (PROJECT_ROOT / "data/incidents.json", PROJECT_ROOT / "data/communication_incidents.json",
                               DEVELOPMENT / "incidents.json") for c in load_cases(p)]
    require(any(fingerprint(c) == fingerprint(case) for c in public_cases), "Export accepts known public development cases only; holdout excluded")
    require(metadata["backend"] == "coreweave", "Only real CoreWeave runs may be exported")
    events = [json.loads(l) for l in (directory / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    require([e["sequence"] for e in events] == list(range(1, len(events) + 1)), "Trace sequence mismatch")
    require(all(e["run_id"] == metadata["run_id"] for e in events), "Trace identity mismatch")
    inputs = {e["call_id"]: e for e in events if e["event"] == "model_request"}
    require(len(inputs) == sum(e["event"] == "model_request" for e in events), "Duplicate request records")
    calls = []
    for event in events:
        if event["event"] not in {"model_response", "model_call_failed"}: continue
        call = event["payload"]
        require(call["is_model_call"] and event["call_id"] in inputs, "Not a recorded real call")
        req = inputs[event["call_id"]]
        require(not req["payload"]["simulated"], "Cannot export demo as real execution")
        calls.append({"call": call, "messages": req["payload"]["messages"], "request_event_id": req["event_id"],
                      "protocol_fingerprint": metadata["protocol_fingerprint"],
                      "provider_settings": metadata["provider_settings"],
                      "response_format": req["payload"]["response_format"],
                      "communication_events": [e for e in events if e.get("message_id") and
                                               (e["sender"] == call["agent"] or e["recipient"] == call["agent"])],
                      "message_ids": [e["message_id"] for e in events if e.get("message_id") and
                                      (e["sender"] == call["agent"] or e["recipient"] == call["agent"])]})
    require(bool(calls) and len({c["call"]["call_id"] for c in calls}) == len(calls), "Missing or duplicate call records")
    # Refuse partial transport records: these cannot support exact span readback.
    require(len(calls) == len(inputs), "Outstanding request without final local call record")
    return metadata, calls


def query_spans(project, conversation_id, key):
    query = {"project_id": project, "include_details": True, "limit": 100,
             "query": {"$expr": {"$eq": [{"$getField": "conversation_id"}, {"$literal": conversation_id}]}}}
    auth = base64.b64encode(("api:" + key).encode()).decode()
    req = request.Request(TRACE_BASE + "/agents/spans/query", data=json.dumps(query).encode(),
                          headers={"Content-Type": "application/json", "Authorization": "Basic " + auth})
    try:
        with request.build_opener(NoRedirect).open(req, timeout=30) as response:
            result = json.load(response)
    except error.HTTPError as exc:
        status = exc.code; exc.close()
        raise RuntimeError(f"Agent Lens readback HTTP {status}") from None
    except (error.URLError, OSError, ValueError):
        raise RuntimeError("Agent Lens readback unavailable or malformed") from None
    return result["spans"]


def plain_messages(messages):
    normalized = []
    for message in messages:
        content = message["content"]
        try:
            parts = json.loads(content)
        except (ValueError, TypeError):
            parts = None
        if isinstance(parts, list) and all(isinstance(p, dict) and p.get("type") == "text" for p in parts):
            content = "".join(p["content"] for p in parts)
        normalized.append({"role": message["role"], "content": content})
    return normalized


def verify_spans(spans, records):
    require(len(spans) == 2 * len(records), "Remote invocation/LLM span count mismatch")
    checks = []
    for record in records:
        call = record["call"]
        def call_identity(span):
            explicit = span.get("custom_attrs_string", {}).get("handoffforge.call_id")
            if explicit:
                return explicit
            # The read API omits custom columns unless explicitly projected;
            # include_details retains the canonical attributes in raw_span_dump.
            raw = json.loads(span.get("raw_span_dump") or "{}").get("attributes", {})
            return raw.get("handoffforge", {}).get("call_id") or raw.get("handoffforge.call_id")
        matches = [s for s in spans if call_identity(s) == call["call_id"]]
        roots = [s for s in matches if s["operation_name"] == "invoke_agent"]
        llms = [s for s in matches if s["operation_name"] == "chat"]
        require(len(roots) == len(llms) == 1, "Remote per-call hierarchy mismatch")
        root, llm = roots[0], llms[0]
        require(root["agent_name"] == call["agent"] and llm["parent_span_id"] == root["span_id"], "Remote agent identity or parent mismatch")
        require(llm["trace_id"] == root["trace_id"], "Remote trace identity mismatch")
        require(plain_messages(llm["input_messages"]) == record["messages"], "Remote request message mismatch")
        expected_output = [{"role": "assistant", "content": call["raw_content"]}] if call.get("raw_content") is not None else []
        require(plain_messages(llm["output_messages"]) == expected_output, "Remote output message mismatch")
        require(llm["response_id"] == (call.get("response_id") or None), "Remote provider response ID mismatch")
        require(llm["request_model"] == call["requested_model"], "Remote requested model mismatch")
        require(llm["response_model"] == (call.get("response_model") or None), "Remote returned model mismatch")
        raw_request = json.loads(llm.get("raw_span_dump") or "{}").get("attributes", {}).get("gen_ai", {}).get("request", {})
        for option in ("temperature", "top_p", "max_tokens"):
            expected = record.get("provider_settings", {}).get(option)
            if expected is None:
                require(option not in raw_request, "Unknown local sampling setting became an asserted remote setting")
            else:
                require(llm.get("request_" + option) == expected and raw_request.get(option) == expected, "Remote generation setting mismatch")
        for field in ("started_at", "ended_at"):
            # OTel nanoseconds -> backend microseconds may lose submicro precision.
            a = datetime.fromisoformat(llm[field].replace("Z", "+00:00"))
            if a.tzinfo is None:
                a = a.replace(tzinfo=timezone.utc)  # Trace server serializes OTel UTC as naive ISO.
            b = datetime.fromisoformat(call[field].replace("Z", "+00:00"))
            require(abs((a-b).total_seconds()) < 0.00001, "Remote original timestamp mismatch")
        for field in ("input_tokens", "output_tokens"):
            known = call["token_usage"][field]
            if known is not None: require(llm[field] == known, "Remote token usage mismatch")
        raw = json.loads(llm.get("raw_span_dump") or "{}").get("attributes", {})
        custom = raw.get("handoffforge", {})
        require(custom.get("protocol_fingerprint") == record["protocol_fingerprint"], "Remote protocol fingerprint mismatch")
        def decoded(value):
            return json.loads(value) if isinstance(value, str) else value
        require(decoded(custom.get("response_format")) == record["response_format"], "Remote response schema mismatch")
        require(decoded(custom.get("message_ids")) == record["message_ids"], "Remote delivery IDs mismatch")
        require(decoded(custom.get("original_usage")) == call["token_usage"], "Remote original usage mismatch")
        if custom.get("communication_events") is not None:
            require(decoded(custom["communication_events"]) == record.get("communication_events", []), "Remote communication event mismatch")
        checks.append({"call_id": call["call_id"], "agent": call["agent"], "trace_id": llm["trace_id"],
                       "invocation_span_id": root["span_id"], "llm_span_id": llm["span_id"],
                       "messages_usage_timestamps_and_ids_match": True})
    return checks


def export_saved_run(directory, project, output):
    metadata, records = saved_calls(directory)
    return _export_model_records(metadata, records, project, output,
                                 source_digest=__import__("hashlib").sha256((Path(directory) / "trace.jsonl").read_bytes()).hexdigest())


def _export_model_records(metadata, records, project, output, *, source_digest):
    from coreweave.forge.agentlens import tracing
    from coreweave.forge.agentlens.tracing import LLM, Message, Usage
    require(len(project.split("/")) == 2 and all(project.split("/")), "Project must be entity/project")
    key = os.environ.get("WANDB_API_KEY")
    require(bool(key), "WANDB_API_KEY is required")
    conversation_id = "handoffforge-" + metadata["run_id"]
    receipt = {"status": "pending", "run_id": metadata["run_id"], "project": project,
               "conversation_id": conversation_id, "span_count": 2 * len(records), "inference_calls": 0,
               "url": f"https://forge.coreweave.com/agent-lens/{project}",
               "source_trace_sha256": source_digest,
               "sdk_version": tracing.__version__, "limitations": ["Batch import has sibling invocations grouped by conversation, each with one chat child; no fabricated supervisor", "Failure state stored as custom attributes; batch SDK does not mark OTel ERROR automatically", "Readback verifies Forge storage, not browser rendering"]}
    # Exact secret-value check before any remote side effect; no env contents exported.
    require(key not in json.dumps([metadata, records]), "Credential detected in export payload")
    write_json(output, receipt)
    try:
        spans = query_spans(project, conversation_id, key)
        if not spans:
            session = tracing.init(project, api_key=key, autopatch_integrations=False, service_name="handoffforge-batch")
            try:
                for record in records:
                    call = record["call"]
                    inputs = [Message(**m) for m in record["messages"]]
                    outputs = [Message(role="assistant", content=call["raw_content"])] if call.get("raw_content") is not None else []
                    usage = call["token_usage"]
                    # SDK defaults missing usage to zero; preserve actual unknown state in custom attributes.
                    span = LLM(model=call["requested_model"], provider_name="coreweave", response_id=call.get("response_id") or "",
                               response_model=call.get("response_model") or "", input_messages=inputs, output_messages=outputs,
                               usage=Usage(input_tokens=usage["input_tokens"] or 0, output_tokens=usage["output_tokens"] or 0,
                                           total_tokens=usage["total_tokens"]),
                               finish_reasons=[call["finish_reason"]] if call.get("finish_reason") else [],
                               started_at=datetime.fromisoformat(call["started_at"]), ended_at=datetime.fromisoformat(call["ended_at"]),
                               request_max_tokens=metadata["provider_settings"].get("max_tokens"),
                               request_temperature=metadata["provider_settings"].get("temperature"),
                               request_top_p=metadata["provider_settings"].get("top_p"))
                    attrs = {"handoffforge.run_id": metadata["run_id"], "handoffforge.case_id": metadata["case_id"],
                             "handoffforge.call_id": call["call_id"], "handoffforge.protocol_fingerprint": metadata["protocol_fingerprint"],
                             "handoffforge.request_event_id": record["request_event_id"],
                             "handoffforge.message_ids": json.dumps(record["message_ids"]),
                             "handoffforge.communication_events": json.dumps(record.get("communication_events", [])),
                             "handoffforge.response_format": json.dumps(record["response_format"]),
                             "handoffforge.usage_complete": usage["complete"],
                             "handoffforge.original_usage": json.dumps(usage),
                             "handoffforge.outcome": call["outcome"], "handoffforge.failure_category": call.get("failure_category", "")}
                    tracing.log_turn(conversation_id=conversation_id, conversation_name=metadata["case_id"], agent_name=call["agent"],
                                     model=call["requested_model"], agent_version=metadata["protocol_version"], messages=inputs,
                                     output_messages=outputs, spans=[span], started_at=span.started_at, ended_at=span.ended_at,
                                     attributes=attrs)
                receipt["flush_returned"] = session.force_flush()
            finally:
                session.shutdown()
            # Only readback is retried; inference is never invoked by this module.
            for attempt in range(4):
                spans = query_spans(project, conversation_id, key)
                if len(spans) >= receipt["span_count"]: break
                time.sleep(2)
        receipt["checks"] = verify_spans(spans, records)
        receipt["status"] = "verified_by_readback"
        write_json(Path(output).with_suffix(".remote.json"), {"spans": spans})
    except Exception as exc:
        receipt.update(status="failed_or_unverified", error_type=type(exc).__name__, error=str(exc).replace(key, "[REDACTED]"))
        write_json(output, receipt)
        raise RuntimeError("Agent Lens export/readback failed; inspect sanitized receipt") from None
    write_json(output, receipt)
    return receipt


def export_optimization(directory, project):
    """Export saved real proposal/trials and a zero-LLM controller record.

    Control metadata gets a content-addressed conversation so later human
    decisions/rollback can be appended without rewriting older Forge records.
    """
    from .optimization import check_integrity, digest, verify_outputs
    directory = Path(directory); frozen = check_integrity(directory)
    journal = read_json(directory / "experiment.json")
    require(journal["simulated"] is False and journal["status"] in {"completed", "stopped"}, "Only terminal real experiments may be exported")
    verify_outputs(directory)
    output = directory / "exports"; output.mkdir(exist_ok=True)
    trial_receipts = []
    for trial in journal["trials"]:
        trial_receipts.append(export_saved_run(trial["run_dir"], project, output / f"trial-{trial['trial']}.json"))
    proposal = read_json(directory / "proposal-call.json")
    require(proposal["simulated"] is False, "Cannot export a mocked proposal as real")
    call = {k: v for k, v in proposal.items() if k not in {"messages", "response_format", "provider_settings"}}
    call["is_model_call"] = True
    metadata = {"run_id": directory.name + "-proposal", "case_id": "protocol-proposal", "protocol_version": "1.0.0",
                "protocol_fingerprint": frozen["packet"]["base_protocol_fingerprint"], "provider_settings": proposal["provider_settings"]}
    record = {"call": call, "messages": proposal["messages"], "response_format": proposal["response_format"],
              "provider_settings": proposal["provider_settings"], "protocol_fingerprint": metadata["protocol_fingerprint"],
              "request_event_id": proposal["call_id"], "message_ids": []}
    proposal_receipt = _export_model_records(metadata, [record], project, output / "proposal.json", source_digest=digest(directory / "proposal-call.json"))
    evaluation = read_json(directory / "evaluation.json") if (directory / "evaluation.json").exists() else None
    bundle = {"record_type": "deterministic_controller_record", "experiment_id": directory.name,
              "frozen_fingerprint": fingerprint(frozen), "base_protocol_fingerprint": metadata["protocol_fingerprint"],
              "candidate": read_json(directory / "candidate.json") if (directory / "candidate.json").exists() else None,
              "protocol_diff": (directory / "protocol.diff").read_text(encoding="utf-8") if (directory / "protocol.diff").exists() else None,
              "evaluation_comparison": evaluation["comparison"] if evaluation else None,
              "evaluation_results": [{"trial": r["trial"], "case_id": r["case_id"], "run_id": r["analysis"]["run_id"],
                                      "status": r["analysis"]["run_status"], "metrics": r["analysis"]["metrics"]}
                                     for r in evaluation["rows"]] if evaluation else [],
              "selection": read_json(directory / "selection.json"),
              "human_review": read_json(directory / "human-review.json") if (directory / "human-review.json").exists() else None,
              "trials": journal["trials"], "attempts": journal["attempts"], "inference_calls_for_export": 0}
    from coreweave.forge.agentlens import tracing
    conversation = "handoffforge-controller-" + directory.name + "-" + fingerprint(bundle)[:16]
    key = os.environ.get("WANDB_API_KEY")
    require(key and key not in json.dumps(bundle), "Credential missing or detected in controller record")
    receipt_path = output / ("controller-" + fingerprint(bundle)[:16] + ".json")
    receipt = {"status": "pending", "conversation_id": conversation, "inference_calls": 0,
               "record_type": "deterministic_controller_record", "url": f"https://forge.coreweave.com/agent-lens/{project}"}
    write_json(receipt_path, receipt)
    try:
        spans = query_spans(project, conversation, key)
        if not spans:
            session = tracing.init(project, api_key=key, autopatch_integrations=False, service_name="handoffforge-controller")
            try:
                tracing.log_turn(conversation_id=conversation, agent_name="handoffforge-controller-record", spans=[],
                                 attributes={"handoffforge.controller_record": json.dumps(bundle), "handoffforge.is_model_call": False})
                session.force_flush()
            finally: session.shutdown()
            for _ in range(4):
                spans = query_spans(project, conversation, key)
                if spans: break
                time.sleep(2)
        require(len(spans) == 1 and spans[0]["operation_name"] == "invoke_agent", "Controller span count/type mismatch")
        attrs = json.loads(spans[0]["raw_span_dump"])["attributes"]["handoffforge"]
        stored = attrs["controller_record"]
        require((json.loads(stored) if isinstance(stored, str) else stored) == bundle and attrs["is_model_call"] is False, "Controller record readback mismatch")
        receipt.update(status="verified_by_readback", llm_spans=0)
        write_json(receipt_path.with_suffix(".remote.json"), {"spans": spans})
    except Exception as exc:
        receipt.update(status="failed_or_unverified", error_type=type(exc).__name__)
        write_json(receipt_path, receipt)
        raise RuntimeError("Controller Forge export unverified; local records remain authoritative") from None
    write_json(receipt_path, receipt)
    return {"proposal": proposal_receipt["status"], "trials": [r["status"] for r in trial_receipts], "controller": receipt["status"],
            "inference_calls_for_export": 0, "visual_confirmation": False}
