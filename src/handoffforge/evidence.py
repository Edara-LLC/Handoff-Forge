"""Version 2 post-hoc evidence analysis. Never imported by the agent runner.

ID retention is observable. Semantic fidelity and reasoning require a grounded
review; an ID match is deliberately never promoted to proof of understanding.
"""
from datetime import datetime
import json
from pathlib import Path

from .contracts import CHANNELS, ROLES, require, validate_diagnosis, validate_report
from .evaluation import load_cases, score_diagnosis, validate_answers
from .protocol import fingerprint

EVALUATION_VERSION = "2.0.0"
DEVELOPMENT = Path(__file__).resolve().parents[2] / "data/milestone2/development"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_dataset(directory=DEVELOPMENT):
    directory = Path(directory)
    cases = load_cases(directory / "incidents.json")
    answers = read_json(directory / "answers.json")
    annotations = read_json(directory / "annotations.json")
    validate_answers(cases, answers)
    require(annotations["evaluation_version"] == EVALUATION_VERSION, "Unsupported evaluation version")
    require(annotations["split"] == "development", "Pilot accepts development data only")
    require(set(annotations["cases"]) == set(answers), "Annotation cases mismatch")
    for case in cases:
        key = annotations["cases"][case["id"]]
        sources = {o["id"]: o for channel in CHANNELS.values() for o in case[channel]}
        require(key["expected_root_cause"] == answers[case["id"]]["root_cause"], "Conflicting labels")
        require(bool(key["diagnostic_sets"]), "At least one sufficient set required")
        for group in key["diagnostic_sets"]:
            require(bool(group) and len(set(group)) == len(group) and set(group) <= set(sources), "Invalid sufficient set")
        critical = set().union(*(set(s) for s in key["diagnostic_sets"]))
        require(critical == set(key["diagnostic_evidence_ids"]), "Diagnostic IDs mismatch")
        require(set(key["optional_context_ids"]) == set(sources) - critical, "Optional context mismatch")
        times = {eid: datetime.fromisoformat(o["time"].replace("Z", "+00:00")) for eid, o in sources.items()}
        require(all(t.tzinfo is not None for t in times.values()), "Timestamp must specify zone")
        for chain in key["timeline_checks"]:
            require(all(times[a] <= times[b] for a, b in zip(chain, chain[1:])), "Timeline order mismatch")
        require(len({r["id"] for r in key["explanation_rubric"]}) == len(key["explanation_rubric"]), "Duplicate rubric criterion")
        for rule in key["explanation_rubric"]:
            require(bool(rule["requirement"]) and set(rule["evidence_ids"]) <= set(sources), "Invalid rubric")
        for fact in key.get("facts", []):
            require(fact["evidence_id"] in sources and bool(fact["proposition"]), "Invalid annotated fact")
            require(fact["source_quote"] in "\n".join(str(v) for v in sources[fact["evidence_id"]].values()), "Fact quote not in source")
            require(fact["importance"] in {"diagnostic", "counterevidence", "optional"}, "Invalid fact importance")
        require(len({f["fact_id"] for f in key.get("facts", [])}) == len(key.get("facts", [])), "Duplicate fact ID")
    return cases, answers, annotations


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def set_coverage(ids, annotation):
    """Best coverage of any approved sufficient ID set; semantic status separate."""
    groups = annotation["diagnostic_sets"]
    return max((len(set(group) & ids) / len(group) for group in groups), default=None)


def analyze_run(directory, answer, annotation, review=None):
    """Read-only analysis of completed, failed, or interrupted local runs.

    Trace/model-request input is the delivery authority, never a reconstructed
    report assembled from result.json. Inconsistent records fail closed.
    """
    directory = Path(directory)
    case = read_json(directory / "incident.json")
    validate_answers([case], {case["id"]: answer})
    require(annotation["expected_root_cause"] == answer["root_cause"], "Annotation/answer label mismatch")
    metadata = read_json(directory / "metadata.json")
    state = read_json(directory / "state.json") if (directory / "state.json").exists() else {"status": "incomplete"}
    require(metadata["case_fingerprint"] == fingerprint(case), "Incident integrity mismatch")
    require(state.get("run_id", metadata["run_id"]) == metadata["run_id"], "Terminal identity mismatch")
    protocol = read_json(directory / "protocol.json")
    require(metadata["protocol_fingerprint"] == fingerprint(protocol), "Protocol integrity mismatch")
    events = [json.loads(line) for line in (directory / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    require([e["sequence"] for e in events] == list(range(1, len(events) + 1)), "Trace sequence mismatch")
    require(all(e["run_id"] == metadata["run_id"] for e in events), "Trace identity mismatch")
    def single(rows, description):
        require(len(rows) <= 1, "Duplicate " + description)
        return rows[0] if rows else None
    requests = {}
    responses = {}
    for e in events:
        if e["event"] == "model_request":
            require(e["call_id"] not in requests, "Duplicate model request")
            requests[e["call_id"]] = e
        if e["event"] in {"model_response", "model_call_failed"}:
            require(e["call_id"] not in responses, "Duplicate model response")
            responses[e["call_id"]] = e
    require(set(responses) <= set(requests), "Response without request")
    require(all(event["sequence"] > requests[cid]["sequence"] and event["payload"]["call_id"] == cid
                for cid, event in responses.items()), "Call chronology or identity mismatch")
    contract_failures = []
    for event in responses.values():
        call = event["payload"]
        if call.get("failure_category") == "validation":
            value = call.get("value", {})
            finding_ids = {eid for f in value.get("findings", []) for eid in f.get("evidence_ids", [])}
            hypothesis_ids = {eid for h in value.get("hypotheses", []) for eid in h.get("evidence_ids", [])}
            contract_failures.append({"category": "report_contract_violation" if call["agent"] in ROLES else "diagnosis_contract_violation",
                                      "stage": call["agent"], "call_id": call["call_id"], "event_id": event["event_id"],
                                      "status": "observed_validation_failure", "reason": call.get("error"),
                                      "hypothesis_ids_missing_from_findings": sorted(hypothesis_ids - finding_ids),
                                      "raw_response": call.get("raw_content")})
    coordinator = single([e for e in requests.values() if e["recipient"] == "coordinator"], "Coordinator request")
    received_payload = None
    receipt = None
    if coordinator:
        received_payload = json.loads(coordinator["payload"]["messages"][1]["content"])
        require(set(received_payload) == {"incident", "reports"} and received_payload["incident"] ==
                {"id": case["id"], "summary": case["summary"]}, "Coordinator input boundary mismatch")
        response = responses.get(coordinator["call_id"])
        receipt = bool(response and response["payload"].get("response_received")) or None
    final = single([e for e in events if e["event"] == "diagnosis_delivered"], "final delivery")
    diagnosis = final["payload"] if final and state["status"] == "completed" else None
    received_reports = received_payload.get("reports", []) if received_payload else []
    require(len({r["agent"] for r in received_reports}) == len(received_reports), "Duplicate delivered report")
    received_findings = {r["agent"]: r["findings"] for r in received_reports}
    ledger, anomalies = [], []
    for role in ROLES:
        observations = case[CHANNELS[role]]
        assigned = single([e for e in events if e["event"] == "task_assigned" and e["recipient"] == role], "assignment")
        req = single([e for e in requests.values() if e["recipient"] == role], "specialist request")
        payload = json.loads(req["payload"]["messages"][1]["content"]) if req else None
        if payload and assigned:
            require(payload == assigned["payload"], "Assignment differs from model input")
        if payload:
            require(payload == {"incident": {"id": case["id"], "summary": case["summary"]}, "observations": observations}, "Specialist input boundary mismatch")
        handoff = single([e for e in events if e["event"] == "handoff" and e["sender"] == role], "handoff")
        response = responses.get(req["call_id"]) if req else None
        report = response["payload"].get("value") if response and response["payload"].get("outcome") == "completed" else None
        if report:
            validate_report(report, role, {o["id"] for o in observations})
        if handoff and report != handoff["payload"]:
            anomalies.append({"category": "delivery_gap", "role": role, "handoff_event": handoff["event_id"],
                              "reason": "Recorded handoff differs from the validated specialist model output"})
        if received_payload and report:
            delivered = next((r for r in received_reports if r["agent"] == role), None)
            if delivered != report:
                anomalies.append({"category": "delivery_gap", "role": role,
                                  "handoff_event": handoff["event_id"], "request_event": coordinator["event_id"],
                                  "reason": "Actual Coordinator input differs from the recorded valid handoff"})
        for source in observations:
            eid = source["id"]
            reported = [f for f in report["findings"] if eid in f["evidence_ids"]] if report else []
            delivered = [f for f in received_findings.get(role, []) if eid in f["evidence_ids"]]
            ledger.append({"evidence_id": eid, "role": role, "source": source,
                           "diagnostic": eid in annotation["diagnostic_evidence_ids"],
                           "available_in_model_input": bool(payload) if req else None,
                           "discovered": None, "discovery_note": "Evidence supplied directly; no retrieval or internal attention observed",
                           "reported": bool(reported) if report else None, "report_findings": reported,
                           "included_in_coordinator_input": bool(delivered) if coordinator else None,
                           "received": bool(delivered) if receipt else None,
                           "cited": eid in diagnosis["evidence_ids"] if diagnosis else None,
                           "semantic_fidelity": "unreviewed", "assignment_message_id": assigned["message_id"] if assigned else None,
                           "specialist_call_id": req["call_id"] if req else None,
                           "handoff_message_id": handoff["message_id"] if handoff else None,
                           "coordinator_call_id": coordinator["call_id"] if coordinator else None})
    reported_ids = {r["evidence_id"] for r in ledger if r["reported"]}
    delivered_ids = {r["evidence_id"] for r in ledger if r["included_in_coordinator_input"]}
    cited_ids = set(diagnosis["evidence_ids"]) if diagnosis else set()
    if diagnosis:
        validate_diagnosis(diagnosis, delivered_ids)
        result = read_json(directory / "result.json")
        require(result["diagnosis"] == diagnosis and result["run_id"] == metadata["run_id"], "Result/trace mismatch")
    required = set(annotation["diagnostic_evidence_ids"])
    reached_roles = {r["role"] for r in ledger if r["reported"] is not None}
    applicable = {r["evidence_id"] for r in ledger if r["diagnostic"] and r["role"] in reached_roles}
    findings = contract_failures + anomalies
    for row in ledger:
        # Only universal-in-all-sufficient-sets omissions are automatic flags.
        necessary = all(row["evidence_id"] in group for group in annotation["diagnostic_sets"])
        if necessary and row["available_in_model_input"] and row["reported"] is False:
            findings.append({"category": "specialist_omission", "evidence_id": row["evidence_id"],
                             "role": row["role"], "call_id": row["specialist_call_id"],
                             "status": "observed_id_omission", "reason": "Diagnostic source ID absent from completed report findings; semantic paraphrase may require review"})
    fact_ledger = []
    for fact in annotation.get("facts", []):
        row = next(r for r in ledger if r["evidence_id"] == fact["evidence_id"])
        fact_ledger.append({**fact, "role": row["role"], "specialist_call_id": row["specialist_call_id"],
                            "report_verdict": "unreviewed", "received_faithfully": None})
    semantic = {"explanation_sufficiency": "unreviewed", "mechanism_correct": None, "reviewer": None}
    if review is not None:
        semantic, reviewed_failures = validate_review(review, metadata, ledger, diagnosis, annotation, received_reports)
        findings += reviewed_failures
        for fact in fact_ledger:
            decision = review.get("facts", {}).get(fact["fact_id"])
            if decision:
                fact["report_verdict"] = decision["verdict"]
                fact["review"] = decision
                row = next(r for r in ledger if r["evidence_id"] == fact["evidence_id"])
                fact["received_faithfully"] = (decision["verdict"] == "preserved") if row["received"] is True else None
    fact_applicable = [f for f in fact_ledger if f["importance"] != "optional"]
    fact_reviewed = [f for f in fact_applicable if f["report_verdict"] in {"preserved", "omitted", "distorted"}]
    for row in ledger:
        verdicts = [f["report_verdict"] for f in fact_ledger if f["evidence_id"] == row["evidence_id"]]
        row["semantic_fidelity"] = ("distorted" if "distorted" in verdicts else "partial_or_omitted" if "omitted" in verdicts
                                    else "reviewed_facts_preserved" if verdicts and all(v == "preserved" for v in verdicts)
                                    else "uncertain" if "uncertain" in verdicts else "unreviewed")
        if any(f["category"] == "evidence_distortion" and f.get("stage") == row["role"] and
               row["evidence_id"] in f.get("source_ids", []) for f in findings):
            row["semantic_fidelity"] = "distorted"
    metrics = {
        "specialist_reporting_coverage_ids": ratio(len(reported_ids & required), len(required)) if reached_roles == set(ROLES) else None,
        "reporting_coverage_observed_stages_ids": ratio(len(reported_ids & applicable), len(applicable)),
        "reporting_roles_completed": sorted(reached_roles),
        "delivery_retention_ids": ratio(len(reported_ids & delivered_ids), len(reported_ids)) if coordinator else None,
        "delivery_payloads_intact": not anomalies if coordinator else None,
        "coordinator_receipt_confirmed": receipt,
        "received_sufficient_set_ids": (set_coverage(delivered_ids, annotation) == 1) if receipt else None,
        "final_citation_sufficient_set_coverage_ids": set_coverage(cited_ids, annotation) if diagnosis else None,
        "final_citation_precision_ids": ratio(len(cited_ids & set(answer["relevant_evidence_ids"])), len(cited_ids)) if diagnosis else None,
        "diagnosis_category_correct": diagnosis["root_cause"] == answer["root_cause"] if diagnosis else None,
        "fact_review_coverage": ratio(len(fact_reviewed), len(fact_applicable)),
        "fact_reporting_coverage": ratio(sum(f["report_verdict"] == "preserved" for f in fact_reviewed), len(fact_applicable))
            if fact_applicable and len(fact_reviewed) == len(fact_applicable) else None,
        **semantic,
    }
    if diagnosis and not metrics["diagnosis_category_correct"] and not any(f["category"] == "incorrect_reasoning" for f in findings):
        findings.append({"category": "unresolved_diagnosis_error", "status": "needs_semantic_review",
                         "reason": "Wrong category alone cannot distinguish missing information from reasoning failure"})
    return {"evaluation_version": EVALUATION_VERSION, "run_id": metadata["run_id"], "case_id": case["id"],
            "run_status": state["status"], "operational_failure": state.get("failure_category"),
            "protocol_fingerprint": metadata["protocol_fingerprint"], "annotation_fingerprint": fingerprint(annotation),
            "answer_fingerprint": fingerprint(answer), "metrics": metrics,
            "legacy_scores": score_diagnosis(diagnosis, answer) if diagnosis else None,
            "evidence_ledger": ledger, "fact_ledger": fact_ledger, "findings": findings,
            "primary_break": findings[0]["category"] if findings else None,
            "coordinator_input": received_payload, "review": review,
            "limitations": ["ID metrics do not prove semantic support or mental attention", "Receipt means an associated provider response, not comprehension", "Semantic review is an analyst judgment, not an independent oracle"]}


def validate_review(review, metadata, ledger, diagnosis, annotation, received_reports):
    require(diagnosis is not None, "Cannot review a nonexistent completed diagnosis")
    require(review["run_id"] == metadata["run_id"], "Review identity mismatch")
    require(review["annotation_fingerprint"] == fingerprint(annotation), "Review rubric mismatch")
    require(bool(review["reviewer"]) and bool(review["method"]), "Review provenance missing")
    output_text = json.dumps(diagnosis, ensure_ascii=False)
    ids = {r["evidence_id"] for r in ledger}
    require(set(review["criteria"]) == {c["id"] for c in annotation["explanation_rubric"]}, "Incomplete rubric review")
    for decision in review["criteria"].values():
        require(decision["verdict"] in {"pass", "fail", "uncertain"}, "Invalid verdict")
        require(bool(decision["reason"]) and set(decision["source_ids"]) <= ids, "Review reason or sources missing")
        require(isinstance(decision["output_quotes"], list), "Review quotes must be a list")
        require(all(q and q in output_text for q in decision["output_quotes"]), "Review quote not in output")
        require(decision["verdict"] != "pass" or bool(decision["output_quotes"]), "Passing review needs output quotation")
    verdicts = [c["verdict"] for c in review["criteria"].values()]
    sufficiency = "insufficient" if "fail" in verdicts else "uncertain" if "uncertain" in verdicts else "sufficient"
    failures = []
    facts = {f["fact_id"]: f for f in annotation.get("facts", [])}
    require(set(review.get("facts", {})) <= set(facts), "Review references unknown fact")
    for fid, decision in review.get("facts", {}).items():
        fact = facts[fid]
        row = next(r for r in ledger if r["evidence_id"] == fact["evidence_id"])
        report = next((r for r in received_reports if r["agent"] == row["role"]), None)
        require(report is not None, "Cannot review an unavailable report")
        text = json.dumps(report, ensure_ascii=False)
        require(decision["verdict"] in {"preserved", "omitted", "distorted", "uncertain"} and bool(decision["reason"]), "Invalid fact review")
        require(bool(decision["report_quotes"]) and all(q and q in text for q in decision["report_quotes"]), "Fact review needs actual report quotes")
        if decision["verdict"] in {"omitted", "distorted"} and fact["importance"] != "optional":
            failures.append({"category": "specialist_omission" if decision["verdict"] == "omitted" else "evidence_distortion",
                             "stage": row["role"], "fact_id": fid, "source_ids": [fact["evidence_id"]],
                             "call_id": row["specialist_call_id"], "source_quote": fact["source_quote"],
                             "output_quotes": decision["report_quotes"], "reason": decision["reason"], "status": "analyst_reviewed"})
    for finding in review.get("failures", []):
        require(finding["category"] in {"evidence_distortion", "unaddressed_received_evidence", "citation_only_omission", "incorrect_reasoning"}, "Invalid reviewed failure")
        require(bool(finding["reason"]) and bool(finding["source_ids"]) and set(finding["source_ids"]) <= ids, "Failure needs source trail")
        stage = finding.get("stage", "coordinator")
        reviewed_text = output_text if stage == "coordinator" else json.dumps(next((r for r in received_reports if r["agent"] == stage), {}), ensure_ascii=False)
        require(bool(finding["output_quotes"]) and all(q and q in reviewed_text for q in finding["output_quotes"]), "Failure needs actual output quote")
        if finding["category"] in {"unaddressed_received_evidence", "citation_only_omission", "incorrect_reasoning"}:
            require(all(next(r for r in ledger if r["evidence_id"] == eid)["received"] is True for eid in finding["source_ids"]), "Cannot classify ignored or misreasoned unavailable evidence")
        failures.append({**finding, "status": "analyst_reviewed"})
    return {"explanation_sufficiency": sufficiency,
            "mechanism_correct": {"pass": True, "fail": False, "uncertain": None}[review["criteria"]["mechanism"]["verdict"]],
            "reviewer": review["reviewer"]}, failures
