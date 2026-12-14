"""Boundary-aware, public-evidence projection; semantic attribution stays provisional."""
import copy

from .contracts import ROLES, require
from .feedback_v3 import locate, pointer, resolve_input, serialize_packet
from .protocol import fingerprint

BOUNDARIES = {
    "specialist_output": "An issue observed between authorized specialist evidence and its actual report, including rejected reports. Semantic loss remains a review judgment.",
    "coordinator_synthesis": "An issue observed at the received-reports/final-answer boundary. Only received meaning is recoverable here; upstream omissions must not be blamed on synthesis.",
    "inherited_distortion": "A prior unconfirmed source review links a specialist distortion to the actual report received by the Coordinator. This is propagation context, not proof of a new Coordinator invention.",
    "citation_only_omission": "Received IDs absent from final citations. This verifies an ID difference, not failed delivery, semantic omission or a requirement to cite every clue.",
}

# Selectors into measurements already computed by the unchanged evaluators.
# No expected answers, case rubrics, thresholds, weights or new score are supplied.
METRICS = {
    "fact_reporting_coverage": {"family": "source_fact_fidelity", "path": "metrics.fact_reporting_coverage", "direction": "increase", "note": "Reviewed specialist fact preservation; alone cannot measure Coordinator synthesis."},
    "distortion_count": {"family": "claim_consistency", "path": "reviewed_failure_counts.evidence_distortion", "direction": "decrease", "note": "Existing grounded semantic findings; attribute origin and propagation separately."},
    "incorrect_reasoning_count": {"family": "claim_consistency", "path": "reviewed_failure_counts.incorrect_reasoning", "direction": "decrease", "note": "Existing grounded semantic findings, not an automated truth oracle."},
    "unaddressed_received_count": {"family": "claim_consistency", "path": "reviewed_failure_counts.unaddressed_received_evidence", "direction": "decrease", "note": "Review only information actually received at the targeted boundary."},
    "explanation_sufficiency": {"family": "uncertainty_and_explanation", "path": "metrics.explanation_sufficiency", "direction": "improve", "note": "Existing reviewed explanation outcome; unknowns remain unknown."},
    "mechanism_correct": {"family": "uncertainty_and_explanation", "path": "metrics.mechanism_correct", "direction": "improve", "note": "Existing reviewed mechanism outcome, not category accuracy alone."},
    "completed_investigations": {"family": "report_contract_compliance", "path": "comparison.totals[arm].completed", "direction": "increase", "note": "Existing completion count; does not establish semantic correctness."},
    "citation_precision": {"family": "citation_fidelity", "path": "metrics.final_citation_precision_ids", "direction": "increase", "note": "Existing ID metric, not semantic fidelity."},
    "citation_set_coverage": {"family": "citation_fidelity", "path": "metrics.final_citation_sufficient_set_coverage_ids", "direction": "increase", "note": "Existing ID metric, distinct from delivery and meaning."},
}


def enrich_context(base, records, review, *, byte_cap=49152):
    """Project only exact public records/quotes; never forward reviewer prose/rubrics."""
    packet = copy.deepcopy(base)
    packet["interface_version"] = "3.2.0"
    packet["boundary_types"] = BOUNDARIES.copy()
    packet["measurement_catalog"] = copy.deepcopy(METRICS)
    lookup = {(r["run_id"], r["role"]): r for r in records}
    original_lookup = {r["record_id"]: r for r in records}
    upstream_audit = {}
    group_audit = {}

    def intern(store, value, prefix):
        for ref, existing in packet[store].items():
            if existing == value:
                return ref
        index = 1
        while prefix+str(index) in packet[store]:
            index += 1
        ref = prefix+str(index)
        packet[store][ref] = copy.deepcopy(value)
        return ref

    def add_upstream(actual):
        for ref, item in packet["records"].items():
            if item["run_id"] == actual["run_id"] and item["role"] == actual["role"]:
                return ref
        ref = "U"+str(len(upstream_audit)+1)
        require(ref not in packet["records"], "Upstream record alias collision")
        item = {k: copy.deepcopy(actual[k]) for k in ("run_id", "case_id", "role", "protocol_relation", "run_status", "event_id", "call_id", "output_type", "handoff_delivered", "failure", "timestamp")}
        item.update(input_ref=intern("inputs", actual["input"], "IU"), output_ref=intern("outputs", actual["output"], "OU"))
        packet["records"][ref] = item
        upstream_audit[ref] = {"record_id": actual["record_id"], "input_fingerprint": fingerprint(actual["input"]), "output_fingerprint": fingerprint(actual["output"]), "protocol_fingerprint": actual["protocol_fingerprint"]}
        return ref

    for group in packet["groups"]:
        item = packet["records"][group["record_ref"]]
        actual = lookup[(item["run_id"], item["role"])]
        require(actual["record_id"] in original_lookup and actual["input"] == resolve_input(packet, item["input_ref"])
                and actual["output"] == packet["outputs"][item["output_ref"]], "Boundary record differs from actual trace")
        attribution = {"type": "specialist_output" if group["role"] in ROLES else "coordinator_synthesis", "basis": "observed_role_boundary", "semantic_origin_proven": False}
        if group["role"] == "coordinator" and group["kind"] == "citation_gap":
            ids = set()
            for span in group["source_spans"]:
                node = pointer(actual["input"], span["pointer"])
                if isinstance(node, dict) and "findings" in node:
                    ids.update(e for finding in node["findings"] for e in finding["evidence_ids"])
            missing = sorted(ids - set(actual["output"]["evidence_ids"]))
            require(missing, "Citation-only observation has no received ID difference")
            attribution.update(type="citation_only_omission", basis="verified_received_vs_final_ids", received_ids_not_finally_cited=missing)
        elif group["role"] == "coordinator":
            detail = review.get("rubric_reviews", {}).get(actual["run_id"], {})
            local = [failure for failure in detail.get("failures", []) if failure.get("stage", "coordinator") == "coordinator"
                     and failure.get("category") == "incorrect_reasoning"
                     and any(locate(actual["output"], q) is not None for q in failure.get("output_quotes", []))]
            links = []
            for failure in detail.get("failures", []):
                role = failure.get("stage")
                if role not in ROLES or failure.get("category") != "evidence_distortion":
                    continue
                shared = set(failure.get("source_ids", [])) & {eid for value in local for eid in value["source_ids"]}
                if not shared:
                    continue
                upstream = lookup[(actual["run_id"], role)]
                require(upstream["case_id"] == actual["case_id"] and upstream["protocol_fingerprint"] == actual["protocol_fingerprint"], "Upstream origin mismatch")
                received = next((r for r in actual["input"]["reports"] if r["agent"] == role), None)
                require(received == upstream["output"], "Upstream output was not the delivered report")
                quotes = failure.get("output_quotes", [])
                require(quotes and all(q and locate(received, q) is not None for q in quotes), "Upstream reviewed quote absent from received report")
                require(all(any(eid == o["id"] for o in upstream["input"]["observations"]) for eid in shared), "Unknown upstream evidence reference")
                links.append({"record_ref": add_upstream(upstream), "evidence_ids": sorted(shared), "reviewed_received_quotes": quotes})
            if links:
                attribution.update(type="inherited_distortion", basis="unconfirmed_review_plus_verified_handoff", upstream_links=links)
        group["boundary_attribution"] = attribution
        group_audit[group["id"]] = {"attribution": copy.deepcopy(attribution), "record_id": actual["record_id"], "semantic_labels_independently_verified": False}
    packet["boundary_context_rule"] = "Upstream records explain origin to the coach only; they do not become the target agent's input. Ground a proposed edit in the chosen group's own record input/output. IDs alone do not establish preserved meaning. A matching review label is not causal proof. The owner-declined candidate and private evaluator answers are not supplied."
    size = len(serialize_packet(packet).encode("utf-8"))
    require(size <= byte_cap, "Boundary context exceeds frozen byte cap; no truncation")
    return packet, {"packet_bytes": size, "v31_packet_bytes": len(serialize_packet(base).encode("utf-8")), "boundary_groups": group_audit, "added_upstream_records": upstream_audit}
