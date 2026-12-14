"""Versioned execution/communication contract, independent of provider transport."""
import hashlib
import json

PROTOCOL_VERSION = "1.0.0"
TRACE_VERSION = "1.0.0"
MESSAGE_COUNT_DEFINITION = (
    "Delivered specialist task assignments + specialist reports + final user diagnosis. "
    "Excludes initial user request, system prompts, provider input/output messages, and trace bookkeeping."
    " Delivery means recorded local dispatch, not network acknowledgement or UI display."
)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def make_snapshot(harness, *, roles, channels, causes, instructions, report_shape, diagnosis_shape, response_schemas=None):
    version = harness.get("protocol_version", PROTOCOL_VERSION)
    if version != PROTOCOL_VERSION:
        raise ValueError(f"Unsupported protocol_version {version!r}; supported: {PROTOCOL_VERSION}")
    return {"protocol_version": version, "trace_version": TRACE_VERSION,
            "topology": "specialists_to_coordinator", "execution_order": [*roles, "coordinator"],
            "evidence_channels": channels, "cause_identifiers": list(causes),
            "effective_system_instructions": instructions, "report_shape": report_shape,
            "diagnosis_shape": diagnosis_shape, "message_count_definition": MESSAGE_COUNT_DEFINITION,
            "response_schemas": response_schemas,
            "runtime_citation_constraint": "Enum of assigned evidence IDs; Coordinator enum uses only delivered findings",
            "terminal_state_authority": "state.json"}
