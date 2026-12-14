"""Evidence-linked novelty/preservation/prediction contract; no supplied solution."""
import copy
import json

from .contracts import require
from .feedback_v3 import anchor, pointer, resolve_input
from .feedback_v32 import METRICS
from .optimization import parse_proposal, snapshot
from .protocol import fingerprint
from .proposer_v31 import INSTRUCTION as PRIOR_INSTRUCTION, compile_proposal as compile_v31, schema as schema_v31

VERSION = "3.2.0"
INSTRUCTION = PRIOR_INSTRUCTION + (
    " This is proposer contract 3.2. Read boundary_attribution before choosing your own role and weakness. "
    "Separate specialist reporting loss, synthesis of information actually received, inherited distortion, "
    "and citation-only omission. Attribution is provisional unless an explicitly stated structural fact was verified. "
    "Upstream context is for your analysis; the target agent will still see only its existing authorized input. "
    "Do not propose that an agent recover source facts absent from that input. Do not mistake agreeing hypotheses "
    "or zero-confidence labels for a substantive conflict. Do not treat a comparison-only failure as proof of a parent defect. "
    "grounding must identify one directly supporting group and exact input/output pointers and quotes within "
    "that group's own record and cited spans. Explain the specific loss-to-behavior link and why the chosen "
    "role can act using its existing input. Whole outputs remain available; a snippet alone cannot prove an omission. "
    "novelty_delta must compare against the COMPLETE effective instruction, including shared output constraints, "
    "quote the relevant existing rule exactly, and explain the existing behavior, the genuinely new operation, why the old rule is insufficient, and "
    "the visible difference expected. Labels or synonyms for an existing rule do not justify novelty. "
    "information_preservation must explain compatibility with corroboration, counterevidence, relevant "
    "information and the current evidence boundaries, including a regression risk. Explain relevance and "
    "limitations without assuming every optional detail must always be cited. You devise the procedure; "
    "no agent instruction, preferred operation or role is prescribed here. "
    "observable_prediction must select an existing metric_id, its catalog direction and matching family, "
    "and state a concrete falsifiable source/output difference plus how it will be checked before trials. "
    "The catalog names existing measurements, not new scoring rules. Do not invent a new score or assume "
    "an unreviewed value is success. If measurement fit is uncertain, explain that uncertainty. "
    "Explain transfer through the same operation on a different task's information, not just a task label. "
    "Structure and exact anchors cannot establish semantic merit. Independent purpose review remains mandatory."
)


def schema(packet):
    value = copy.deepcopy(schema_v31(packet))
    fields = value["properties"]
    fields["contract_version"]["enum"] = [VERSION]
    string = {"type": "string", "minLength": 1, "maxLength": 4000}
    def obj(items):
        return {"type": "object", "properties": items, "required": list(items), "additionalProperties": False}
    span = obj({"pointer": {"type": "string", "maxLength": 4000}, "quote": string})
    fields["grounding"] = obj({"group_id": {"type": "string", "enum": [g["id"] for g in packet["groups"]]}, "input_span": span, "output_span": span,
                               "loss_to_behavior": string, "why_target_can_act": string})
    fields["novelty_delta"] = obj({"existing_rule_quote": string, "existing_behavior": string, "new_operation": string,
                                  "why_insufficient": string, "visible_difference": string})
    fields["information_preservation"] = obj({"corroboration": string, "counterevidence": string, "relevance_and_limits": string, "regression_risk": string})
    prediction = fields["observable_prediction"]
    prediction["properties"]["metric_id"] = {"type": "string", "enum": list(METRICS)}
    prediction["properties"]["direction"] = {"type": "string", "enum": ["increase", "decrease", "improve"]}
    prediction["required"] = list(prediction["properties"])
    value["required"] = list(fields)
    return value


def _shape(value, spec, path="proposal"):
    """Same strict object checks; empty string is valid only for a root pointer."""
    kind = spec["type"]
    require({"object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str)}[kind], "Invalid type: "+path)
    if kind == "object":
        require(set(value) == set(spec["required"]), "Invalid fields: "+path)
        for key, child in spec["properties"].items():
            _shape(value[key], child, path+"."+key)
    elif kind == "array":
        require(len(value) >= spec.get("minItems", 0) and all(isinstance(v, str) for v in value), "Missing/invalid references")
        require(len(set(value)) == len(value), "Duplicate references")
        for v in value:
            _shape(v, spec["items"], path+"[]")
    else:
        require(spec.get("minLength", 0) <= len(value) <= spec.get("maxLength", 10000)
                and (value.strip() or (path.endswith(".pointer") and value == "")), "Empty/oversized field: "+path)
    require("enum" not in spec or value in spec["enum"], "Unknown reference/value: "+path)


def _span(document, spec, allowed):
    path = spec["pointer"]
    require(path == "" or path.startswith("/"), "Invalid grounding JSON pointer")
    scopes = [scope for scope in allowed if scope["pointer"] == "" or path == scope["pointer"] or path.startswith(scope["pointer"]+"/")]
    require(scopes, "Grounding pointer is outside supporting group span")
    require(any(scope["quote"] is None or spec["quote"] in scope["quote"] or scope["quote"] in spec["quote"] for scope in scopes),
            "Grounding quotation is unrelated to supporting group quote")
    # Reject Python negative-index behavior: array JSON pointers are nonnegative.
    node = document
    for token in path.split("/")[1:] if path else []:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            require(token.isdigit() and (token == "0" or not token.startswith("0")), "Invalid array grounding pointer")
            node = node[int(token)]
        else:
            node = node[token]
    return anchor(document, path, spec["quote"])


def validate_grounding(proposal, packet, harness):
    role = proposal["target_role"]
    link = proposal["grounding"]
    require(link["group_id"] in proposal["group_ids"], "Grounding must use a directly supporting group")
    group = next(g for g in packet["groups"] if g["id"] == link["group_id"])
    require(group["role"] == role, "Grounding role mismatch")
    record = packet["records"][group["record_ref"]]
    require(record["role"] == role, "Grounding record role mismatch")
    actual_input = resolve_input(packet, record["input_ref"])
    actual_output = packet["outputs"][record["output_ref"]]
    try:
        source = _span(actual_input, link["input_span"], group["source_spans"])
        claim = _span(actual_output, link["output_span"], group["claim_spans"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Grounding pointer is absent from target's actual input/output") from exc
    quote = proposal["novelty_delta"]["existing_rule_quote"]
    require(len(quote.strip()) >= 12 and quote in snapshot(harness)["effective_system_instructions"][role], "Novelty reference must be exact within the complete effective instruction")
    prediction = proposal["observable_prediction"]
    metric = METRICS[prediction["metric_id"]]
    require(prediction["measurement"] == metric["family"] and prediction["direction"] == metric["direction"], "Prediction metric/family/direction mismatch")
    require(packet["measurement_catalog"] == METRICS, "Measurement catalog changed")
    return {"group_id": group["id"], "record_ref": group["record_ref"], "input_anchor": source, "output_anchor": claim,
            "boundary_attribution": copy.deepcopy(group["boundary_attribution"]), "metric_id": prediction["metric_id"],
            "semantic_fit": "unreviewed; exact quotes and a catalog selector do not prove novelty or causal fit"}


def compile_proposal(raw, packet, harness):
    proposal = parse_proposal(raw)
    _shape(proposal, schema(packet))
    grounded = validate_grounding(proposal, packet, harness)
    bridge = copy.deepcopy(proposal)
    bridge["contract_version"] = "3.1.0"
    for key in ("grounding", "novelty_delta", "information_preservation"):
        bridge.pop(key)
    bridge["observable_prediction"].pop("metric_id")
    bridge["observable_prediction"].pop("direction")
    candidate = compile_v31(json.dumps(bridge, ensure_ascii=False), packet, harness)
    candidate.update(proposal=proposal, proposal_contract_version=VERSION, raw_proposal_fingerprint=fingerprint(raw), grounding_validation=grounded)
    return candidate


def diagnose(raw, packet, harness):
    errors = []
    try:
        proposal = parse_proposal(raw)
        _shape(proposal, schema(packet))
        validate_grounding(proposal, packet, harness)
    except (ValueError, TypeError, KeyError, StopIteration) as exc:
        errors.append(str(exc))
    try:
        compile_proposal(raw, packet, harness)
    except (ValueError, TypeError, KeyError, StopIteration) as exc:
        if str(exc) not in errors:
            errors.append(str(exc))
    return {"structural_errors": errors, "semantic_purpose": "unreviewed; novelty, preservation and prediction merit require independent judgment"}
