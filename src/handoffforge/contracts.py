"""Validate incident inputs and agent messages at the communication boundary."""
import math

ROLES = ("logs", "deployment", "database")
CHANNELS = {"logs": "logs", "deployment": "deployments", "database": "database_metrics"}
CAUSES = (
    "connection_pool_exhaustion", "deployment_regression", "slow_query",
    "upstream_dependency", "resource_exhaustion", "insufficient_evidence",
)


def agent_response_schema(role, allowed_evidence_ids=None):
    """Provider-side field/type constraints; client citation validation still applies."""
    if role not in (*ROLES, "coordinator"):
        raise ValueError("Unknown agent role")
    def obj(properties):
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    def array(items):
        return {"type": "array", "items": items}
    text = {"type": "string", "minLength": 1}
    certainty = {"type": "number", "minimum": 0, "maximum": 1}
    references = {**array(text), "minItems": 1}
    allowed = sorted(set(allowed_evidence_ids)) if allowed_evidence_ids is not None else None
    if allowed:
        references = {**array({"type": "string", "enum": allowed}), "minItems": 1}
    elif allowed == []:
        references = {**array(text), "maxItems": 0, "minItems": 0}
    cause = {"type": "string", "enum": list(CAUSES)}
    if role == "coordinator":
        if allowed == []:
            cause = {"type": "string", "enum": ["insufficient_evidence"]}
        return obj({"root_cause": cause, "confidence": certainty, "summary": text,
                    "evidence_ids": {**references, "minItems": 0},
                    "recommended_actions": {**array(text), "minItems": 1},
                    "uncertainty": {**array(text), "minItems": 1}})
    findings = array(obj({"summary": text, "evidence_ids": references}))
    hypotheses = array(obj({"root_cause": cause, "confidence": certainty,
                            "rationale": text, "evidence_ids": references}))
    if allowed == []:
        findings["maxItems"] = hypotheses["maxItems"] = 0
    return obj({"agent": {"type": "string", "enum": [role]}, "findings": findings,
                "hypotheses": hypotheses, "recommended_checks": array(text)})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value, name):
    require(isinstance(value, str) and bool(value.strip()), f"{name} must be nonempty text")


def strings(value, name, *, allow_empty=False):
    require(isinstance(value, list), f"{name} must be a list")
    require(allow_empty or bool(value), f"{name} must not be empty")
    for item in value:
        nonempty(item, name)
    require(len(set(value)) == len(value), f"{name} contains duplicates")


def confidence(value):
    require(type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1,
            "confidence must be a finite number between 0 and 1")


def validate_case(case):
    require(isinstance(case, dict), "incident must be a JSON object")
    allowed = {"id", "summary", *CHANNELS.values()}
    require(set(case) == allowed, f"incident fields must be exactly {sorted(allowed)}; keep answers separate")
    nonempty(case["id"], "id")
    nonempty(case["summary"], "summary")
    seen = set()
    for channel in CHANNELS.values():
        require(isinstance(case[channel], list), f"{channel} must be a list")
        for observation in case[channel]:
            require(isinstance(observation, dict), "each observation must be an object")
            nonempty(observation.get("id"), "observation.id")
            require(observation["id"] not in seen, "evidence IDs must be unique across the incident")
            seen.add(observation["id"])
            if channel == "database_metrics":
                nonempty(observation.get("metric"), "metric")
                value = observation.get("value")
                require(type(value) in (int, float) and math.isfinite(value), "metric value must be finite")
            else:
                nonempty(observation.get("message"), "message")
    return case


def citations(value, allowed, name, *, allow_empty=False):
    strings(value, name, allow_empty=allow_empty)
    require(set(value) <= set(allowed), f"{name} cites evidence unavailable to this agent")


def validate_report(report, role, allowed):
    require(isinstance(report, dict), "report must be a JSON object")
    require(set(report) == {"agent", "findings", "hypotheses", "recommended_checks"}, "invalid report fields")
    require(report["agent"] == role, "report agent does not match assigned role")
    require(isinstance(report["findings"], list), "findings must be a list")
    for finding in report["findings"]:
        require(isinstance(finding, dict) and set(finding) == {"summary", "evidence_ids"}, "invalid finding")
        nonempty(finding["summary"], "finding.summary")
        citations(finding["evidence_ids"], allowed, "finding.evidence_ids")
    require(isinstance(report["hypotheses"], list), "hypotheses must be a list")
    finding_ids = {e for finding in report["findings"] for e in finding["evidence_ids"]}
    for hypothesis in report["hypotheses"]:
        require(isinstance(hypothesis, dict) and set(hypothesis) ==
                {"root_cause", "confidence", "rationale", "evidence_ids"}, "invalid hypothesis")
        require(hypothesis["root_cause"] in CAUSES, "unknown hypothesis root_cause")
        confidence(hypothesis["confidence"])
        nonempty(hypothesis["rationale"], "hypothesis.rationale")
        citations(hypothesis["evidence_ids"], finding_ids, "hypothesis.evidence_ids")
    strings(report["recommended_checks"], "recommended_checks", allow_empty=True)
    return report


def validate_diagnosis(diagnosis, allowed):
    require(isinstance(diagnosis, dict), "diagnosis must be a JSON object")
    require(set(diagnosis) == {"root_cause", "confidence", "summary", "evidence_ids",
                               "recommended_actions", "uncertainty"}, "invalid diagnosis fields")
    require(diagnosis["root_cause"] in CAUSES, "unknown diagnosis root_cause")
    confidence(diagnosis["confidence"])
    nonempty(diagnosis["summary"], "diagnosis.summary")
    citations(diagnosis["evidence_ids"], allowed, "diagnosis.evidence_ids",
              allow_empty=diagnosis["root_cause"] == "insufficient_evidence")
    strings(diagnosis["recommended_actions"], "recommended_actions")
    strings(diagnosis["uncertainty"], "uncertainty")
    return diagnosis
