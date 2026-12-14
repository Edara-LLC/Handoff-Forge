"""Local trace identities, communication counters and explicit unknown usage."""
from datetime import datetime, timezone
import json
import math
import os

from .protocol import TRACE_VERSION


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def json_safe(value):
    """Keep invalid nonfinite model values loggable without accepting them as valid."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def token_usage(raw):
    raw = raw if isinstance(raw, dict) else {}
    def count(key):
        value = raw.get(key)
        return value if type(value) is int and value >= 0 else None
    incoming, outgoing, total = count("prompt_tokens"), count("completion_tokens"), count("total_tokens")
    derived = total is None and incoming is not None and outgoing is not None
    if derived:
        total = incoming + outgoing
    return {"input_tokens": incoming, "output_tokens": outgoing, "total_tokens": total,
            "total_derived": derived, "complete": all(item is not None for item in (incoming, outgoing, total))}


def accounting(trace, calls):
    usage = {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        values = [call["token_usage"][name] for call in calls if call["token_usage"][name] is not None]
        complete = bool(calls) and len(values) == len(calls)
        usage[name] = sum(values) if complete else None
        usage["known_" + name] = sum(values) if values else None
        usage[name + "_complete"] = complete
    usage["complete"] = bool(calls) and all(call["token_usage"]["complete"] for call in calls)
    usage["calls_with_complete_usage"] = sum(call["token_usage"]["complete"] for call in calls)
    usage["calls_with_incomplete_usage"] = len(calls) - usage["calls_with_complete_usage"]
    return {"trace_event_count": trace.sequence, "message_count": trace.message_count,
            "task_message_count": trace.task_count, "handoff_count": trace.handoff_count,
            "final_message_count": trace.final_count, "backend_call_count": len(calls),
            "model_call_count": sum(call["is_model_call"] for call in calls),
            "successful_call_count": sum(call["outcome"] == "completed" for call in calls),
            "failed_call_count": sum(call["outcome"] != "completed" for call in calls),
            "call_seconds": sum(call["seconds"] for call in calls), "token_usage": usage}


class Trace:
    def __init__(self, directory, run_id):
        self.path = directory / "trace.jsonl"
        self.run_id = run_id
        self.sequence = self.message_count = self.task_count = self.handoff_count = self.final_count = 0

    def emit(self, event, sender, recipient, payload, *, call_id=None, message_kind=None):
        sequence = self.sequence + 1
        row = {"trace_version": TRACE_VERSION, "run_id": self.run_id,
               "event_id": f"{self.run_id}:event:{sequence:04d}", "sequence": sequence,
               "timestamp": utc_now(), "event": event, "sender": sender, "recipient": recipient,
               "call_id": call_id, "message_id": (f"{self.run_id}:message:{self.message_count + 1:04d}"
                                                    if message_kind else None),
               "message_kind": message_kind, "payload": json_safe(payload)}
        line = json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        self.sequence = sequence
        if message_kind:
            self.message_count += 1
            self.task_count += message_kind == "task"
            self.handoff_count += message_kind == "report"
            self.final_count += message_kind == "diagnosis"
        return row
