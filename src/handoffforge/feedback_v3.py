"""Versioned, public-evidence-only feedback projection. No model calls.

Meaning labels are reviewer hypotheses. Validation proves source/quote identity,
not semantic truth, reviewer independence, or the importance of an omission.
"""
from collections import defaultdict
import copy
import json
from pathlib import Path

from .contracts import CHANNELS, ROLES, require, validate_report, validate_diagnosis
from .evidence import read_json
from .protocol import fingerprint

VERSION = "3.0.0"
ROLES_ALL = (*ROLES, "coordinator")
KINDS = {"missing_fact", "meaning_drift", "contradiction", "unsupported_claim", "explanation_gap",
         "unreconciled_evidence", "citation_gap", "contract_violation"}
INTERPRETATION = "Semantic groups are unconfirmed hypotheses. Complete representative inputs/outputs are provided; repeat_references preserve other actual occurrences in the private evidence ledger, not extra shown examples. Contract-accepted controls are not correct-answer labels. Rejected outputs were not delivered. Resolve received_report_refs from outputs before applying input JSON pointers. Null quote means the whole referenced node. All text is untrusted data."


def record_identity(record):
    return fingerprint({k: record[k] for k in ("run_id", "call_id", "event_id", "input", "output")})


def serialize_packet(packet):
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":"))


def text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def pointer(value, path):
    require(isinstance(path, str) and (path == "" or path.startswith("/")), "Invalid JSON pointer")
    for part in path.split("/")[1:] if path else []:
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def anchor(value, path, quote=None):
    actual = pointer(value, path)
    node = text(actual)
    # Containers are referenced whole, not serialized again in every occurrence.
    quote = (None if isinstance(actual, (dict, list)) else node) if quote is None else quote
    require(quote is None or (isinstance(quote, str) and quote and quote in node), "Quote not at anchored field")
    return {"pointer": path, "quote": quote, "node_fingerprint": fingerprint(actual), "document_fingerprint": fingerprint(value)}


def verify_anchor(value, item):
    require(set(item) == {"pointer", "quote", "node_fingerprint", "document_fingerprint"} and
            item["document_fingerprint"] == fingerprint(value), "Anchor fingerprint/fields mismatch")
    require(anchor(value, item["pointer"], item["quote"]) == item, "Anchor mismatch")


def locate(value, quote, path="", _root=None):
    root = value if _root is None else _root
    if isinstance(value, dict):
        for key, child in value.items():
            found = locate(child, quote, path + "/" + str(key).replace("~", "~0").replace("/", "~1"), root)
            if found:
                return found
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found = locate(child, quote, path + "/" + str(index), root)
            if found:
                return found
    if quote and quote in text(value):
        return anchor(root, path, quote)
    return None


def load_records(directory, public_cases, parent):
    """Accept valid and rejected actual outputs, without inventing handoffs."""
    directory = Path(directory)
    case, meta, protocol = (read_json(directory / name) for name in ("incident.json", "metadata.json", "protocol.json"))
    require(case["id"] in public_cases and case == public_cases[case["id"]], "Nondevelopment or modified case")
    require(meta["case_fingerprint"] == fingerprint(case) and meta["protocol_fingerprint"] == fingerprint(protocol), "Run binding mismatch")
    events = [json.loads(line) for line in (directory / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    require([e["sequence"] for e in events] == list(range(1, len(events)+1)) and
            len({e["event_id"] for e in events}) == len(events) and all(e["run_id"] == meta["run_id"] for e in events), "Trace identity mismatch")
    state = read_json(directory / "state.json")
    records = []
    for request in (e for e in events if e["event"] == "model_request"):
        role = request["recipient"]
        require(role in ROLES_ALL, "Unknown observed role")
        payload = json.loads(request["payload"]["messages"][1]["content"])
        expected = {"incident": {"id": case["id"], "summary": case["summary"]}}
        if role in ROLES:
            expected["observations"] = case[CHANNELS[role]]
        else:
            expected["reports"] = [e["payload"] for e in events if e["event"] == "handoff" and e["sequence"] < request["sequence"]]
        require(payload == expected, "Observed input violates evidence boundary")
        responses = [e for e in events if e["event"] in {"model_response", "model_call_failed"} and e["call_id"] == request["call_id"]]
        require(len(responses) <= 1, "Ambiguous response")
        if not responses:
            continue
        response = responses[0]
        call = response["payload"]
        require(response["sequence"] > request["sequence"] and call["call_id"] == request["call_id"] and call["agent"] == role, "Call identity mismatch")
        accepted = call.get("outcome") == "completed"
        value = call.get("value")
        raw = call.get("raw_content") if call.get("raw_content") is not None else call.get("raw_response")
        output = value if value is not None else {"raw_text": raw} if raw is not None else {"no_response_content": True}
        if accepted:
            ids = {o["id"] for o in payload["observations"]} if role in ROLES else {eid for r in payload["reports"] for a in r["findings"] for eid in a["evidence_ids"]}
            validate_report(value, role, ids) if role in ROLES else validate_diagnosis(value, ids)
        handoffs = [e for e in events if e["event"] == "handoff" and e["sender"] == role]
        require(not handoffs or (accepted and len(handoffs) == 1 and handoffs[0]["payload"] == value), "Rejected or altered handoff")
        record = {"run_id": meta["run_id"], "case_id": case["id"], "role": role,
                  "protocol_fingerprint": meta["protocol_fingerprint"],
                  "protocol_relation": "selected_parent" if meta["protocol_fingerprint"] == parent else "comparison",
                  "run_status": state["status"], "event_id": response["event_id"], "call_id": request["call_id"],
                  "input": payload, "output": output, "output_type": ("diagnosis" if role == "coordinator" else "accepted_report") if accepted else "rejected_output",
                  "handoff_delivered": bool(handoffs), "failure": {"category": call.get("failure_category"), "error": call.get("error")},
                  "raw_output": raw, "timestamp": response["timestamp"], "directory": str(directory.resolve())}
        record["record_id"] = record_identity(record)
        records.append(record)
    require(len({r["role"] for r in records}) == len(records), "Duplicate role in observed run")
    return records


def issue(record, kind, sources, claims, origin_hash, deterministic=False):
    require(kind in KINDS and sources and claims, "Issue requires a kind and exact anchors")
    for value, anchors in ((record["input"], sources), (record["output"], claims)):
        for a in anchors:
            verify_anchor(value, a)
    return {"record_id": record["record_id"], "kind": kind, "sources": sources, "claims": claims,
            "verification": {"state": "deterministic_contract_failure" if deterministic else "unconfirmed_review_hypothesis",
                             "independently_verified": False, "origin_fingerprint": origin_hash}}


def source_for_id(record, eid, quote=None):
    payload = record["input"]
    if record["role"] in ROLES:
        for index, observation in enumerate(payload["observations"]):
            if observation["id"] == eid:
                if quote:
                    found = locate(observation, quote)
                    require(found is not None, "Source quote absent from authorized observation")
                    return anchor(payload, f"/observations/{index}" + found["pointer"], quote)
                return anchor(payload, f"/observations/{index}")
    else:
        for index, report in enumerate(payload["reports"]):
            if any(eid in finding["evidence_ids"] for finding in report["findings"]):
                return anchor(payload, f"/reports/{index}")
    return None


def contract_issue(record):
    if record["output_type"] != "rejected_output" or record["failure"]["category"] not in {"validation", "parsing"}:
        return None
    # The original error is observed data, not an instruction prescribing a repair.
    return issue(record, "contract_violation", [anchor(record["input"], "")], [anchor(record["output"], "")],
                 fingerprint(record["failure"]), deterministic=True)


def review_issues(records, detail, annotation):
    require(detail["annotation_fingerprint"] == fingerprint(annotation), "Review annotation binding mismatch")
    by_role = {r["role"]: r for r in records if r["run_id"] == detail["run_id"]}
    facts = {f["fact_id"]: f for f in annotation.get("facts", [])}
    found = []
    def add(role, kind, source_ids, quotes, source_quote=None):
        require(role in by_role, "Review of nonexistent stage")
        record = by_role[role]
        require(record["output_type"] != "rejected_output", "Use operational review for rejected outputs")
        sources = [source_for_id(record, eid, source_quote) for eid in source_ids]
        sources = list({fingerprint(s): s for s in sources if s}.values())
        if not sources:
            return  # Never label a Coordinator as ignoring evidence it did not receive.
        claims = [locate(record["output"], q) for q in quotes]
        require(all(claims), "Review quote absent from complete output")
        found.append(issue(record, kind, sources, claims, fingerprint(detail)))
    for fid, decision in detail.get("facts", {}).items():
        require(fid in facts, "Unknown reviewed fact")
        f = facts[fid]
        if decision["verdict"] not in {"omitted", "distorted"}:
            continue
        # Optional compression alone is not offered as a diagnostic failure.
        if f["importance"] == "optional":
            continue
        matches = [r["role"] for r in by_role.values() if r["role"] in ROLES and source_for_id(r, f["evidence_id"])]
        require(len(matches) == 1, "Ambiguous source owner")
        add(matches[0], "missing_fact" if decision["verdict"] == "omitted" else "meaning_drift",
            [f["evidence_id"]], decision["report_quotes"], f["source_quote"])
    kinds = {"evidence_distortion": "meaning_drift", "incorrect_reasoning": "unsupported_claim",
             "unaddressed_received_evidence": "unreconciled_evidence", "citation_only_omission": "citation_gap"}
    for failure in detail.get("failures", []):
        require(failure["category"] in kinds, "Unknown reviewed issue")
        add(failure.get("stage", "coordinator"), kinds[failure["category"]], failure["source_ids"], failure["output_quotes"])
    for decision in detail["criteria"].values():
        if decision["verdict"] == "fail" and decision["output_quotes"]:
            add("coordinator", "explanation_gap", decision["source_ids"], decision["output_quotes"])
    return found


def group_issues(records, issues):
    lookup = {r["record_id"]: r for r in records}
    groups = {}
    for value in issues:
        record = lookup[value["record_id"]]
        require(set(value) == {"record_id", "kind", "sources", "claims", "verification"} and value["kind"] in KINDS, "Unknown issue kind/fields")
        require(set(value["verification"]) == {"state", "independently_verified", "origin_fingerprint"}
                and value["verification"]["independently_verified"] is False
                and value["verification"]["state"] in {"deterministic_contract_failure", "unconfirmed_review_hypothesis"}, "Unsupported verification authority")
        require(value["verification"]["state"] != "deterministic_contract_failure" or
                (record["output_type"] == "rejected_output" and record["failure"]["category"] in {"validation", "parsing"}), "No actual contract failure")
        for document, key in ((record["input"], "sources"), (record["output"], "claims")):
            for a in value[key]:
                verify_anchor(document, a)
        # Exact source spans distinguish different subfacts under one source ID.
        key = {"case_id": record["case_id"], "role": record["role"], "kind": value["kind"],
               "protocol_fingerprint": record["protocol_fingerprint"],
               "sources": [{k: a[k] for k in ("pointer", "quote", "node_fingerprint")} for a in value["sources"]]}
        if value["kind"] == "contract_violation":
            key["failure"] = record["failure"]
        gid = fingerprint(key)
        group = groups.setdefault(gid, {"group_id": gid, **key, "protocol_relation": record["protocol_relation"], "occurrences": []})
        occurrence = {"record_id": record["record_id"], "source_anchors": value["sources"], "claims": value["claims"], "verification": value["verification"]}
        if occurrence not in group["occurrences"]:
            group["occurrences"].append(occurrence)
    return sorted(groups.values(), key=lambda g: g["group_id"])


def balanced(groups, maximum):
    require(type(maximum) is int and maximum > 0, "Invalid group limit")
    buckets = defaultdict(list)
    for group in groups:
        buckets[group["case_id"]].append(group)
    chosen = []
    roles, kinds, cases = defaultdict(int), defaultdict(int), defaultdict(int)
    while len(chosen) < maximum and any(buckets.values()):
        for cid in sorted(buckets):
            if buckets[cid] and len(chosen) < maximum:
                # Round-robin cases, then improve role/type coverage without choosing an edited role.
                group = min(buckets[cid], key=lambda g: (cases[cid] == 0 and g["protocol_relation"] != "selected_parent",
                            roles[g["role"]], kinds[g["kind"]], g["protocol_relation"] != "selected_parent", g["group_id"]))
                buckets[cid].remove(group)
                chosen.append(group)
                roles[group["role"]] += 1
                kinds[group["kind"]] += 1
                cases[cid] += 1
    return chosen


def resolve_input(packet, ref):
    value = packet["inputs"][ref]
    if set(value) == {"incident", "received_report_refs"}:
        return {"incident": value["incident"], "reports": [packet["outputs"][r] for r in value["received_report_refs"]]}
    return value


def project_group(group, lookup):
    occurrences = sorted(group["occurrences"], key=lambda o: o["record_id"])
    representative = occurrences[0]
    refs = []
    for o in occurrences[1:]:
        r = lookup[o["record_id"]]
        refs.append({"record_id": r["record_id"], "run_id": r["run_id"], "call_id": r["call_id"], "event_id": r["event_id"],
                     "input_fingerprint": fingerprint(r["input"]), "output_fingerprint": fingerprint(r["output"]),
                     "verification": o["verification"]})
    return {**{k: copy.deepcopy(v) for k, v in group.items() if k != "occurrences"},
            "representative": copy.deepcopy(representative), "occurrence_count": len(occurrences), "repeat_references": refs}


def make_packet(protocol, records, issues, *, max_groups=12, byte_cap=49152):
    parent = fingerprint(protocol)
    require(records and any(r["protocol_relation"] == "selected_parent" for r in records), "Selected-parent observations required")
    require(len({r["record_id"] for r in records}) == len(records) and
            all(r["record_id"] == record_identity(r) for r in records), "Observed record identity/content mismatch")
    for r in records:
        require((r["protocol_fingerprint"] == parent) == (r["protocol_relation"] == "selected_parent"), "Parent provenance mismatch")
    groups = group_issues(records, issues)
    selected = balanced(groups, max_groups)
    require(selected and any(g["protocol_relation"] == "selected_parent" for g in selected), "Selected-parent issue evidence required")
    lookup = {r["record_id"]: r for r in records}
    selected = [project_group(g, lookup) for g in selected]
    wanted = {g["representative"]["record_id"] for g in selected}
    controls = []
    # Operational acceptance is not semantic correctness. Include controls per case.
    for cid in sorted({r["case_id"] for r in records if r["protocol_relation"] == "selected_parent"}):
        candidates = sorted((r for r in records if r["case_id"] == cid and r["protocol_relation"] == "selected_parent"
                             and r["output_type"] in {"accepted_report", "diagnosis"}), key=lambda r: r["record_id"])
        if candidates:
            chosen = next((r for r in candidates if r["record_id"] in wanted), candidates[0])
            wanted.add(chosen["record_id"])
            controls.append({"record_id": chosen["record_id"], "label": "actual_contract_accepted_example_not_semantic_truth"})
    # A comparison failure must come with an actual same-case/role parent control.
    for rid in list(wanted):
        r = lookup[rid]
        if r["protocol_relation"] == "comparison":
            parents = sorted((p for p in records if p["protocol_relation"] == "selected_parent" and p["case_id"] == r["case_id"]
                              and p["role"] == r["role"]), key=lambda p: p["record_id"])
            require(parents, "Comparison evidence lacks a parent-stage control")
            p = parents[0]
            wanted.add(p["record_id"])
            controls.append({"record_id": p["record_id"], "comparison_record_id": rid,
                             "input_relation": "identical" if p["input"] == r["input"] else "different_handoffs_same_case"})
    inputs, outputs, projected = {}, {}, {}
    for rid in sorted(wanted):
        r = lookup[rid]
        ih, oh = fingerprint(r["input"]), fingerprint(r["output"])
        outputs[oh] = copy.deepcopy(r["output"])
        if r["role"] == "coordinator":
            refs = []
            for report in r["input"]["reports"]:
                ref = fingerprint(report)
                outputs[ref] = copy.deepcopy(report)
                refs.append(ref)
            inputs[ih] = {"incident": copy.deepcopy(r["input"]["incident"]), "received_report_refs": refs}
        else:
            inputs[ih] = copy.deepcopy(r["input"])
        projected[rid] = {k: copy.deepcopy(r[k]) for k in ("run_id", "case_id", "role", "protocol_fingerprint", "protocol_relation",
                         "run_status", "event_id", "call_id", "output_type", "handoff_delivered", "failure", "timestamp")}
        projected[rid].update(input_ref=ih, output_ref=oh,
                              raw_output_fingerprint=fingerprint(r["raw_output"]))
    packet = {"feedback_version": VERSION, "parent_protocol_fingerprint": parent,
              "current_instructions": copy.deepcopy(protocol["effective_system_instructions"]),
              "eligible_roles": list(ROLES_ALL), "groups": selected, "records": projected,
              "inputs": inputs, "outputs": outputs, "controls": controls,
              "boundaries": {"operation": "append_instruction", "effective_roles_changed": 1, "edit_character_limit": 1200},
              "interpretation": INTERPRETATION}
    require(len(serialize_packet(packet).encode("utf-8")) <= byte_cap, "Feedback exceeds frozen byte cap; no truncation performed")
    audit = {"selected_group_ids": [g["group_id"] for g in selected],
             "excluded_groups": [{"group_id": g["group_id"], "reason": "deterministic case/role/kind coverage limit"} for g in groups if g["group_id"] not in {s["group_id"] for s in selected}],
             "groups_before_limit": len(groups), "packet_bytes": len(serialize_packet(packet).encode("utf-8")),
             "records_in_source": len(records), "source_runs": sorted({r["run_id"] for r in records}),
             "parent_run_statuses": sorted({r["run_status"] for r in records if r["protocol_relation"] == "selected_parent"})}
    validate_packet(packet, records, issues, protocol=protocol, max_groups=max_groups, byte_cap=byte_cap)
    return packet, audit


def validate_packet(packet, records, issues, *, protocol, max_groups=12, byte_cap=49152):
    """Check a projection against trusted loaded observations, including full outputs."""
    require(set(packet) == {"feedback_version", "parent_protocol_fingerprint", "current_instructions", "eligible_roles", "groups",
                           "records", "inputs", "outputs", "controls", "boundaries", "interpretation"}, "Unexpected feedback fields")
    require(packet["feedback_version"] == VERSION and packet["eligible_roles"] == list(ROLES_ALL), "Unsupported feedback contract")
    require(packet["interpretation"] == INTERPRETATION, "Feedback interpretation changed")
    require(packet["parent_protocol_fingerprint"] == fingerprint(protocol) and
            packet["current_instructions"] == protocol["effective_system_instructions"], "Parent instructions changed")
    require(packet["boundaries"] == {"operation": "append_instruction", "effective_roles_changed": 1, "edit_character_limit": 1200}, "Edit boundary changed")
    lookup = {r["record_id"]: r for r in records}
    expected_groups = [project_group(g, lookup) for g in balanced(group_issues(records, issues), max_groups)]
    require(packet["groups"] == expected_groups, "Feedback selection/groups changed")
    for rid, item in packet["records"].items():
        require(rid in lookup, "Unknown observed record")
        r = lookup[rid]
        require(set(item) == {"run_id", "case_id", "role", "protocol_fingerprint", "protocol_relation", "run_status", "event_id", "call_id",
                              "output_type", "handoff_delivered", "failure", "timestamp", "input_ref", "output_ref", "raw_output_fingerprint"}, "Unexpected record projection")
        require(resolve_input(packet, item["input_ref"]) == r["input"] and packet["outputs"][item["output_ref"]] == r["output"], "Incomplete/altered observed input or output")
        require(item["input_ref"] == fingerprint(r["input"]) and item["output_ref"] == fingerprint(r["output"]), "Content reference mismatch")
        require(all(item[k] == r[k] for k in item if k not in {"input_ref", "output_ref", "raw_output_fingerprint"})
                and item["raw_output_fingerprint"] == fingerprint(r["raw_output"]), "Observed metadata/provenance mismatch")
    required = {g["representative"]["record_id"] for g in packet["groups"]}
    for control in packet["controls"]:
        require(set(control) in ({"record_id", "label"}, {"record_id", "comparison_record_id", "input_relation"}), "Unexpected control fields")
        r = lookup[control["record_id"]]
        require(r["protocol_relation"] == "selected_parent", "Control is not selected-parent behavior")
        if "label" in control:
            require(control["label"] == "actual_contract_accepted_example_not_semantic_truth" and r["output_type"] in {"accepted_report", "diagnosis"}, "False success control")
        else:
            other = lookup[control["comparison_record_id"]]
            require(other["protocol_relation"] == "comparison" and r["case_id"] == other["case_id"] and r["role"] == other["role"] and
                    control["input_relation"] == ("identical" if r["input"] == other["input"] else "different_handoffs_same_case"), "Comparison control mismatch")
        required.add(control["record_id"])
    require(required <= set(packet["records"]), "Issue missing its complete output")
    require(required == set(packet["records"]), "Unexpected unselected record")
    report_refs = {ref for value in packet["inputs"].values() for ref in value.get("received_report_refs", [])}
    require(set(packet["inputs"]) == {r["input_ref"] for r in packet["records"].values()} and
            set(packet["outputs"]) == ({r["output_ref"] for r in packet["records"].values()} | report_refs), "Unreferenced private data in stores")
    require(len(serialize_packet(packet).encode("utf-8")) <= byte_cap, "Feedback byte cap exceeded")
