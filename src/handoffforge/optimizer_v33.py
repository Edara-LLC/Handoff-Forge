"""Two-phase semantic optimizer. Proposal admission never promotes a protocol."""
from collections import Counter
import copy
import difflib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
from uuid import uuid4

from .backends import CoreWeaveBackend, json_response_format
from .communication_cycle import paired_comparison, sha, verify_outputs
from .contracts import CHANNELS, ROLES, agent_response_schema, require
from .evidence import analyze_run, read_json, validate_dataset
from .feedback_v3 import contract_issue, load_records, make_packet, review_issues, serialize_packet
from .live_cycle import append_event, make_backend, redact, suite_sources as prior_sources
from .optimization import snapshot
from .proposer_v33 import INSTRUCTION, VERSION, compile_proposal, schema
from .proposer_v31 import project_context
from .feedback_v32 import enrich_context
from .protocol import fingerprint
from .reviews_v33 import render
from .runner import PROJECT_ROOT, RunFailed, build_messages, load_harness, run_incident
from .storage import write_json, write_text
from .tracing import json_safe, token_usage, utc_now

WORK = PROJECT_ROOT / "review/next-iteration-20261203"
TEST_RECEIPT = WORK / "tests.json"
DEFAULT_CONFIG = PROJECT_ROOT / "configs/proposer-v33.json"
PURPOSE_CHECKS = ("communication_purpose", "grounded_weakness", "adds_meaningful_behavior", "evidence_boundaries", "task_transfer", "measurement_fit")


def sources():
    result = prior_sources()
    for name in ("semantic_optimizer.py", "semantic_optimizer_v31.py", "semantic_optimizer_v32.py", "semantic_optimizer_v33.py"):
        result[str((PROJECT_ROOT / name).resolve())] = sha(PROJECT_ROOT / name)
    return result


def run_checks():
    before = sources()
    command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
    result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=1200)
    log = result.stdout + result.stderr
    TEST_RECEIPT.parent.mkdir(parents=True, exist_ok=True)
    write_text(TEST_RECEIPT.with_suffix(".log"), log)
    count = re.search(r"Ran (\d+) tests?", log)
    skip = re.search(r"OK \(skipped=(\d+)\)", log)
    receipt = {"version": VERSION, "passed": result.returncode == 0 and count is not None and before == sources(),
               "returncode": result.returncode, "test_count": int(count[1]) if count else 0,
               "skip_count": int(skip[1]) if skip else 0, "sources": before, "source_fingerprint": fingerprint(before),
               "log_file": str(TEST_RECEIPT.with_suffix(".log")), "log_sha256": sha(TEST_RECEIPT.with_suffix(".log")),
               "python": sys.version, "command": command, "recorded_at": utc_now(), "real_inference_calls": 0}
    write_json(TEST_RECEIPT, receipt)
    return receipt


def test_receipt():
    r = read_json(TEST_RECEIPT)
    require(r["passed"] is True and r["version"] == VERSION and r["returncode"] == 0 and r["test_count"] >= 310
            and r["skip_count"] == 0 and r["sources"] == sources() and r["source_fingerprint"] == fingerprint(sources())
            and sha(r["log_file"]) == r["log_sha256"], "Matching current v3 full-suite receipt required")
    log = Path(r["log_file"]).read_text(encoding="utf-8")
    require(re.search(r"Ran " + str(r["test_count"]) + r" tests?", log) and re.search(r"\nOK\s*$", log), "Receipt/log summary mismatch")
    return r


def verify_historical(directory):
    """Verify listed historical bytes, not equality to a later source catalogue."""
    directory = Path(directory).resolve()
    f = read_json(directory / "frozen.json")
    require(fingerprint(f) == read_json(directory / "manifest.json")["frozen_fingerprint"], "Historical frozen fingerprint changed")
    for field in ("source_hashes", "protected_files"):
        for name, expected in f.get(field, {}).items():
            require(Path(name).is_file() and sha(name) == expected, "Historical referenced file changed: " + name)
    verify_outputs(directory)
    return f


def protect_previous_proposal():
    """A Phase A seal has no trial outcome seal. Verify its actual listed bytes."""
    d = PROJECT_ROOT / "runs/milestone5/next-semantic-v3-20261129"
    f = read_json(d / "frozen.json")
    manifest = read_json(d / "manifest.json")
    require(fingerprint(f) == manifest["frozen_fingerprint"], "Previous V3 freeze changed")
    for field in ("source_hashes", "protected_files"):
        for name, expected in f[field].items():
            require(Path(name).is_file() and sha(name) == expected, "Previous V3 referenced file changed: " + name)
    for mapping in (manifest["prepared_assets"], read_json(d / "proposal-seal.json")):
        for name, expected in mapping.items():
            path = (d / name).resolve()
            require(path.is_relative_to(d.resolve()) and sha(path) == expected, "Previous V3 sealed asset changed")
    j = read_json(d / "experiment.json")
    require(len(j["attempts"]) == 1 and j["phase_a"] == "stopped" and j["phase_b"] == "not_started"
            and not j["trials"] and read_json(d / "selection.json")["selected"] == "V1", "Previous V3 once-only state changed")
    protected = {str(p.resolve()): sha(p) for p in d.rglob("*") if p.is_file()}
    for p in (PROJECT_ROOT / "review/semantic-optimizer-v3-20261129/tests.json", PROJECT_ROOT / "review/semantic-optimizer-v3-20261129/tests.log"):
        protected[str(p.resolve())] = sha(p)
    return protected


def protect_v31_owner_disposition():
    """Preserve the candidate/template; owner disposition is a separate record."""
    d = PROJECT_ROOT / "runs/milestone5/proposer-v31-20261129"
    f = read_json(d / "frozen.json")
    manifest = read_json(d / "manifest.json")
    require(fingerprint(f) == manifest["frozen_fingerprint"], "V3.1 freeze changed")
    for field in ("source_hashes", "protected_files"):
        for name, digest in f[field].items():
            require(Path(name).is_file() and sha(name) == digest, "V3.1 referenced file changed: " + name)
    for mapping in (manifest["prepared_assets"], read_json(d / "proposal-seal.json")):
        for name, digest in mapping.items():
            p = (d / name).resolve()
            require(p.is_relative_to(d.resolve()) and sha(p) == digest, "V3.1 sealed asset changed")
    c = read_json(d / "candidate.json")
    binding = {"frozen_fingerprint": fingerprint(f), "proposal_sha256": sha(d / "proposal-call.json"),
               "candidate_sha256": sha(d / "candidate.json"), "candidate_protocol_fingerprint": c["protocol_fingerprint"]}
    owner = PROJECT_ROOT / "review/owner-dispositions/candidate-3a4630c55a541889.json"
    disposition = read_json(owner)
    require(disposition["record_type"] == "owner_disposition" and disposition["decision"] == "do_not_advance_to_phase_b"
            and disposition["candidate_binding"] == binding and disposition["independent_human_review"] is False
            and disposition["reviewer_attestation"] is None, "Owner disposition identity/type mismatch")
    template = read_json(d / "PURPOSE_REVIEW_TEMPLATE.json")
    require(template["binding"] == binding and template["reviewer"] == template["independence_attestation"] == ""
            and template["verdict"] == "uncertain" and all(v["verdict"] == "uncertain" for v in template["checks"].values()), "V3.1 human review template changed")
    j = read_json(d / "experiment.json")
    require(len(j["attempts"]) == 1 and j["phase_a"] == "awaiting_proposal_review" and j["phase_b"] == "not_started"
            and not j["trials"] and read_json(d / "selection.json")["selected"] == "V1"
            and not (d / "purpose-review.json").exists(), "V3.1 state changed")
    protected = {str(p.resolve()): sha(p) for p in d.rglob("*") if p.is_file()}
    for name in ("V31_CANDIDATE_DECISION_SUMMARY.md", "V31_CANDIDATE_PURPOSE_ASSESSMENT.md", "V31_CANDIDATE_REVIEW_EVIDENCE.json", "review/proposer-v31-20261129/tests.json", "review/proposer-v31-20261129/tests.log"):
        p = PROJECT_ROOT / name
        protected[str(p.resolve())] = sha(p)
    protected[str(owner.resolve())] = sha(owner)
    return protected


def protect_v32_owner_disposition():
    """Verify the sealed V3.2 candidate and owner-withheld testing decision."""
    d = PROJECT_ROOT / "runs/milestone5/proposer-v32-20261130"
    f = read_json(d / "frozen.json")
    manifest = read_json(d / "manifest.json")
    require(fingerprint(f) == manifest["frozen_fingerprint"], "V3.2 freeze changed")
    for field in ("source_hashes", "protected_files"):
        for name, expected in f[field].items():
            require(Path(name).is_file() and sha(name) == expected, "V3.2 protected bytes changed: " + name)
    for mapping in (manifest["prepared_assets"], read_json(d / "proposal-seal.json")):
        for name, expected in mapping.items():
            path = (d / name).resolve()
            require(path.is_relative_to(d.resolve()) and sha(path) == expected, "V3.2 sealed asset changed")
    candidate = read_json(d / "candidate.json")
    binding = {"frozen_fingerprint": fingerprint(f), "proposal_sha256": sha(d / "proposal-call.json"),
               "candidate_sha256": sha(d / "candidate.json"), "candidate_protocol_fingerprint": candidate["protocol_fingerprint"]}
    owner = PROJECT_ROOT / "review/owner-dispositions/candidate-3096e5b428466096.json"
    disposition = read_json(owner)
    require(disposition["record_type"] == "owner_disposition" and disposition["decision"] == "do_not_advance_to_phase_b"
            and disposition["candidate_binding"] == binding and disposition["independent_human_review"] is False
            and disposition["reviewer_attestation"] is None, "V3.2 owner disposition mismatch")
    template = read_json(d / "PURPOSE_REVIEW_TEMPLATE.json")
    require(template["binding"] == binding and template["reviewer"] == template["independence_attestation"] == ""
            and template["verdict"] == "uncertain" and all(row["verdict"] == "uncertain" for row in template["checks"].values()),
            "V3.2 independent review template changed")
    journal = read_json(d / "experiment.json")
    require(len(journal["attempts"]) == 1 and journal["phase_a"] == "awaiting_proposal_review" and journal["phase_b"] == "not_started"
            and not journal["trials"] and read_json(d / "selection.json")["selected"] == "V1"
            and (d / "phase-a.lock").exists() and not (d / "purpose-review.json").exists(), "V3.2 once-only state changed")
    protected = {str(path.resolve()): sha(path) for path in d.rglob("*") if path.is_file()}
    protected[str(owner.resolve())] = sha(owner)
    for name in ("INFERENCE_RECEIPT.json", "PHASE_A_EXECUTION_REPORT.md"):
        path = PROJECT_ROOT / "review/proposer-v32-phase-a-20261130" / name
        protected[str(path.resolve())] = sha(path)
    return protected


def build_feedback(config, harness):
    origin = (PROJECT_ROOT / config["source_experiment"]).resolve()
    require(origin.is_relative_to((PROJECT_ROOT / "runs").resolve()), "Evidence source path escape")
    old = verify_historical(origin)
    evaluation = read_json(origin / "evaluation.json")
    review_path = (PROJECT_ROOT / config["review_file"]).resolve()
    review = read_json(review_path)
    require(review["binding"] == {"candidate_protocol_fingerprint": read_json(origin / "candidate.json")["protocol_fingerprint"],
            "evaluation_fingerprint": fingerprint(evaluation), "frozen_fingerprint": fingerprint(old)}, "Review origin binding mismatch")
    parent = fingerprint(snapshot(harness))
    require(old["protocol"] == snapshot(harness) and read_json(origin / "selection.json")["selected"] == "V1", "Selected parent changed")
    cases = {c["id"]: c for c in validate_dataset()[0]}
    records, issues = [], []
    for row in evaluation["rows"]:
        directory = Path(row["run_dir"]).resolve()
        require(directory.is_relative_to(origin), "Evidence trial path escape")
        current = load_records(directory, cases, parent)
        records += current
        issues += [value for r in current if (value := contract_issue(r)) is not None]
        detail = review["rubric_reviews"].get(row["analysis"]["run_id"])
        if detail:
            analyze_run(directory, old["answers"][row["case_id"]], old["annotations"][row["case_id"]], detail)
            issues += review_issues(current, detail, old["annotations"][row["case_id"]])
    base, base_audit = make_packet(snapshot(harness), records, issues, max_groups=config["feedback"]["max_groups"], byte_cap=65536)
    packet, compact_audit = project_context(base, harness, byte_cap=config["feedback"]["byte_cap"])
    packet, boundary_audit = enrich_context(packet, records, review, byte_cap=config["feedback"]["byte_cap"])
    packet["interface_version"] = VERSION
    # Controls originate from a set traversal. Canonicalize their display order
    # without changing membership, payloads or the role-support selection.
    packet["controls"] = sorted(packet["controls"], key=lambda item: json.dumps(item, sort_keys=True))
    audit = {"source_projection": base_audit, **compact_audit, "boundary_projection": boundary_audit, "packet_bytes": boundary_audit["packet_bytes"]}
    protected = {str(p.resolve()): sha(p) for p in origin.rglob("*") if p.is_file()}
    protected[str(review_path)] = sha(review_path)
    parent_path = Path(old["parent_authority"]["selection_file"])
    require(read_json(parent_path)["selected"] == "V1", "Parent authority is not selected V1")
    protected[str(parent_path)] = sha(parent_path)
    protected.update(protect_previous_proposal())
    protected.update(protect_v31_owner_disposition())
    protected.update(protect_v32_owner_disposition())
    return packet, audit, records, issues, protected, str(parent_path)


def design(case_ids, repetitions=2, seed=41):
    require(case_ids and len(set(case_ids)) == len(case_ids) and type(repetitions) is int and repetitions == 2, "Require unique cases with two repetitions")
    rng = random.Random(seed)
    pairs = []
    for cid in sorted(case_ids):
        first = rng.choice(["baseline", "candidate"])
        for repetition in (1, 2):
            arm = first if repetition == 1 else ("candidate" if first == "baseline" else "baseline")
            pairs.append([{"case_id": cid, "repetition": repetition, "arm": arm},
                          {"case_id": cid, "repetition": repetition, "arm": "candidate" if arm == "baseline" else "baseline"}])
    rng.shuffle(pairs)
    return {"case_ids": list(case_ids), "repetitions": repetitions, "schedule_seed": seed,
            "schedule": [entry for pair in pairs for entry in pair],
            "budget": {"coach": 1, "baseline": 4*len(case_ids)*repetitions, "candidate": 4*len(case_ids)*repetitions,
                       "total": 1+8*len(case_ids)*repetitions},
            "thresholds": {"token_ratio": 1.25, "latency_ratio": 2.0}, "holdout": "not_provisioned"}


def prepare(directory, config_path=DEFAULT_CONFIG, *, simulated=False):
    receipt = test_receipt()
    config = read_json(config_path)
    require(set(config) == {"version", "source_experiment", "review_file", "feedback", "case_ids", "repetitions", "seed", "model", "settings"}
            and config["version"] == VERSION, "Invalid v3 configuration")
    plan = design(config["case_ids"], config["repetitions"], config["seed"])
    require(simulated or (len(plan["case_ids"]) == 6 and plan["budget"]["total"] == 97), "Live design must retain the six-case 97-attempt ceiling")
    previous = read_json(PROJECT_ROOT / "configs/milestone5-development.json")
    require(config["model"] == previous["model"] and config["settings"] == previous["settings"], "Model/settings changed")
    directory = Path(directory).resolve()
    require(directory.is_relative_to((PROJECT_ROOT / "runs/milestone5").resolve()), "Use a new milestone5 experiment directory")
    cases, answers, annotations = validate_dataset()
    cases = {c["id"]: c for c in cases}
    require(set(plan["case_ids"]) <= set(cases), "Only allowlisted public development cases")
    harness = load_harness()
    packet, audit, records, issues, protected, parent_path = build_feedback(config, harness)
    for p in (Path(config_path), TEST_RECEIPT, Path(receipt["log_file"])):
        protected[str(p.resolve())] = sha(p)
    frozen = {"optimizer_version": VERSION, "execution_kind": "mock" if simulated else "live", "plan": plan,
              "model": config["model"], "settings": config["settings"], "harness": harness, "protocol": snapshot(harness),
              "packet": packet, "coach_contract": {"instruction": INSTRUCTION, "schema": schema(packet)},
              "feedback_audit": audit, "source_hashes": sources(), "protected_files": protected, "test_receipt": receipt,
              "parent_authority": parent_path, "cases": {cid: cases[cid] for cid in plan["case_ids"]},
              "answers": {cid: answers[cid] for cid in plan["case_ids"]},
              "annotations": {cid: annotations["cases"][cid] for cid in plan["case_ids"]},
              "phase_policy": {"proposal_requires_user_authorization": True, "independent_purpose_review_required": True,
                               "agent_trials_require_separate_authorization": True, "automatic_promotion": False}}
    if not simulated:
        make_backend(frozen)  # Local presence/settings only, no remote request.
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "frozen.json", frozen)
    write_json(directory / "proposer-input.json", packet)
    write_json(directory / "proposer-contract.json", frozen["coach_contract"])
    write_json(directory / "feedback-audit.json", audit)
    write_json(directory / "feedback-records-private.json", {"records": records, "issues": issues})
    write_json(directory / "manifest.json", {"version": VERSION, "experiment_id": directory.name,
               "created_at": utc_now(), "frozen_fingerprint": fingerprint(frozen), "status": "prepared_phase_a_not_authorized",
               "prepared_assets": {n: sha(directory / n) for n in ("proposer-input.json", "proposer-contract.json", "feedback-audit.json", "feedback-records-private.json")}})
    write_json(directory / "experiment.json", {"version": VERSION, "phase_a": "not_started", "phase_b": "not_started", "attempts": [], "trials": []})
    write_json(directory / "selection.json", {"selected": "V1", "protocol_fingerprint": fingerprint(frozen["protocol"]), "automatic_promotion": False})
    return directory


def check(directory):
    directory = Path(directory)
    f = read_json(directory / "frozen.json")
    require(f["optimizer_version"] == VERSION and fingerprint(f) == read_json(directory / "manifest.json")["frozen_fingerprint"], "Frozen v3 inputs changed")
    require(f["source_hashes"] == sources(), "Current source/configuration/test catalogue changed")
    require(read_json(directory / "proposer-input.json") == f["packet"] and read_json(directory / "proposer-contract.json") == f["coach_contract"], "Proposer input/contract changed")
    for name, digest in read_json(directory / "manifest.json")["prepared_assets"].items():
        path = (directory / name).resolve()
        require(path.is_relative_to(directory.resolve()) and sha(path) == digest, "Prepared evidence asset changed")
    for name, expected in f["protected_files"].items():
        require(Path(name).is_file() and sha(name) == expected, "Protected evidence/receipt/parent changed: " + name)
    require(test_receipt() == f["test_receipt"], "Current receipt differs from frozen receipt")
    require(read_json(f["parent_authority"])["selected"] == "V1", "Parent selection changed")
    require(read_json(directory / "selection.json")["selected"] == "V1", "Experiment-local parent selection changed")
    return f


def lock(path):
    with Path(path).open("x", encoding="utf-8") as stream:
        stream.write("Once only. Do not unlock, resume or regenerate.\n")
        stream.flush()
        os.fsync(stream.fileno())


def proposal_binding(directory):
    directory = Path(directory)
    f = check(directory)
    seal = read_json(directory / "proposal-seal.json")
    for name, digest in seal.items():
        path = (directory / name).resolve()
        require(path.is_relative_to(directory.resolve()) and sha(path) == digest, "Proposal/candidate seal changed")
    candidate = read_json(directory / "candidate.json")
    return {"frozen_fingerprint": fingerprint(f), "proposal_sha256": sha(directory / "proposal-call.json"),
            "candidate_sha256": sha(directory / "candidate.json"), "candidate_protocol_fingerprint": candidate["protocol_fingerprint"]}


def record_purpose_review(directory, review, *, confirmed=False):
    require(confirmed is True, "Explicit independent human-review confirmation required")
    directory = Path(directory)
    require(set(review) == {"binding", "reviewer", "reviewer_type", "independence_attestation", "verdict", "checks"}
            and review["binding"] == proposal_binding(directory), "Purpose review identity/fields mismatch")
    require(review["reviewer_type"] == "independent_human" and isinstance(review["reviewer"], str) and review["reviewer"].strip()
            and isinstance(review["independence_attestation"], str) and review["independence_attestation"].strip(),
            "Independent human attestation required; implementing-AI draft cannot unlock trials")
    require(review["verdict"] in {"approve", "reject", "uncertain"} and isinstance(review["checks"], dict)
            and set(review["checks"]) == set(PURPOSE_CHECKS), "Incomplete purpose review")
    candidate = read_json(directory / "candidate.json")
    proposal_text = json.dumps(candidate["proposal"], ensure_ascii=False)
    for decision in review["checks"].values():
        require(isinstance(decision, dict) and set(decision) == {"verdict", "reason", "proposal_quotes"} and decision["verdict"] in {"pass", "fail", "uncertain"}
                and isinstance(decision["reason"], str) and decision["reason"].strip() and isinstance(decision["proposal_quotes"], list) and decision["proposal_quotes"]
                and all(isinstance(q, str) and q and q in proposal_text for q in decision["proposal_quotes"]), "Purpose decision needs actual proposal quotes")
    require(review["verdict"] != "approve" or all(c["verdict"] == "pass" for c in review["checks"].values()), "Cannot approve unresolved purpose checks")
    path = directory / "purpose-review.json"
    require(not (directory / "purpose-review-receipt.json").exists(), "Purpose receipt already exists")
    with path.open("x", encoding="utf-8") as stream:
        json.dump({"review": review, "explicit_human_confirmation": True, "independence_authenticated": False,
                   "note": "Identity/independence is a human attestation, not cryptographic authentication", "recorded_at": utc_now()}, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    write_json(directory / "purpose-review-receipt.json", {"review_sha256": sha(path), "proposal_binding": review["binding"], "explicit_confirmation": True})
    return read_json(path)


def trial_binding(directory):
    directory = Path(directory)
    binding = proposal_binding(directory)
    r = read_json(directory / "purpose-review.json")
    confirmation = read_json(directory / "purpose-review-receipt.json")
    require(confirmation == {"review_sha256": sha(directory / "purpose-review.json"), "proposal_binding": binding, "explicit_confirmation": True}, "Confirmed purpose review changed")
    require(r["explicit_human_confirmation"] is True and r["review"]["binding"] == binding and
            r["review"]["reviewer_type"] == "independent_human" and r["review"]["verdict"] == "approve"
            and all(c["verdict"] == "pass" for c in r["review"]["checks"].values()), "Independent purpose review has not passed")
    require(set(r["review"]["checks"]) == set(PURPOSE_CHECKS), "Purpose checks changed")
    return fingerprint({"proposal_binding": binding, "purpose_review_sha256": sha(directory / "purpose-review.json"),
                        "agent_budget": {"baseline": check(directory)["plan"]["budget"]["baseline"],
                                         "candidate": check(directory)["plan"]["budget"]["candidate"]}})


class Budget:
    def __init__(self, backend, directory, frozen, journal, phase):
        require(phase in {"A", "B"}, "Unknown inference phase")
        self.backend, self.directory, self.frozen, self.journal, self.phase = backend, Path(directory), frozen, journal, phase
        self.active, self.roles, self.reports = None, [], []

    def __getattr__(self, key):
        return getattr(self.backend, key)

    def persist(self):
        write_json(self.directory / "experiment.json", self.journal)

    def activate(self, entry):
        index = entry["trial"]
        require(index == (self.active["trial"]+1 if self.active else 1) and
                entry == {**self.frozen["plan"]["schedule"][index-1], "trial": index}, "Unexpected/retried schedule entry")
        self.active, self.roles, self.reports = entry, [], []

    def complete(self, role, messages, payload, **kwargs):
        f = check(self.directory)
        require((f["execution_kind"] == "live") == self.backend.is_model, "Backend mode changed")
        require(self.backend.model == f["model"] and self.backend.configuration == f["settings"], "Backend settings changed")
        if self.phase == "A":
            authorization = read_json(self.directory / "proposal-authorization.json")
            require(authorization["frozen_fingerprint"] == fingerprint(f) and authorization["explicit_proposal_authorization"] is True,
                    "Explicit proposal authorization is missing")
            require(role == "protocol_proposer" and not self.journal["attempts"], "Phase A permits exactly one coach attempt and no agents")
            arm = "coach"
            expected = [{"role": "system", "content": f["coach_contract"]["instruction"]}, {"role": "user", "content": serialize_packet(f["packet"])}]
            require(payload == f["packet"] and messages == expected and kwargs == {"response_schema": f["coach_contract"]["schema"]}, "Coach request differs from frozen contract")
        else:
            require(role != "protocol_proposer" and self.active is not None, "Phase B cannot propose or run an unscheduled role")
            authorization = read_json(self.directory / "trial-authorization.json")
            require(authorization["binding"] == trial_binding(self.directory) and authorization["explicit_trial_authorization"] is True,
                    "Separate trial authorization/purpose binding missing")
            expected_role = (*ROLES, "coordinator")[len(self.roles)] if len(self.roles) < 4 else None
            require(role == expected_role, "Duplicate, retried or unexpected role")
            arm = self.active["arm"]
            candidate = read_json(self.directory / "candidate.json")
            case = f["cases"][self.active["case_id"]]
            permitted = {"incident": {"id": case["id"], "summary": case["summary"]},
                         **({"reports": self.reports} if role == "coordinator" else {"observations": case[CHANNELS[role]]})}
            harness = f["harness"] if arm == "baseline" else candidate["harness"]
            ids = {i for r in self.reports for a in r["findings"] for i in a["evidence_ids"]} if role == "coordinator" else {o["id"] for o in case[CHANNELS[role]]}
            require(payload == permitted and messages == build_messages(role, harness["prompts"][role], payload) and
                    kwargs == {"response_schema": agent_response_schema(role, ids)}, "Agent input/evidence/instruction changed")
        attempts = self.journal["attempts"]
        require(len(attempts) < f["plan"]["budget"]["total"] and sum(a["arm"] == arm for a in attempts) < f["plan"]["budget"][arm], "Inference attempt budget exhausted")
        number = len(attempts)+1
        item = {"number": number, "attempt_id": uuid4().hex, "phase": self.phase, "arm": arm, "role": role,
                "trial": self.active, "status": "reserved", "started_at": utc_now(), "record_file": f"attempts/{number:04d}.json"}
        record = {**item, "messages": messages, "payload": payload, "response_schema": kwargs["response_schema"],
                  "request_fingerprint": fingerprint(messages), "simulated": not self.backend.is_model}
        (self.directory / "attempts").mkdir(exist_ok=True)
        attempts.append(item)
        write_json(self.directory / item["record_file"], record)
        self.persist()
        append_event(self.directory, {"event": "attempt_reserved", **item})
        if self.phase == "B":
            self.roles.append(role)
        started = time.perf_counter()
        try:
            reply = self.backend.complete(role, messages, payload, **kwargs)
            record["response"] = redact(json_safe(reply.attempt or {"response_received": True, "raw_content": json.dumps(reply.value, ensure_ascii=False),
                                              "usage": reply.usage, "response_id": reply.response_id}), self.backend)
            record["value"] = redact(json_safe(reply.value), self.backend)
            item["status"] = "returned"
            if role in ROLES:
                self.reports.append(copy.deepcopy(reply.value))
            return reply
        except BaseException as exc:
            item["status"] = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
            record.update(error_type=type(exc).__name__, error=redact(str(exc), self.backend), response=redact(json_safe(getattr(exc, "attempt", {})), self.backend))
            raise
        finally:
            item.update(ended_at=utc_now(), seconds=round(time.perf_counter()-started, 6))
            record.update(item)
            record["token_usage"] = token_usage(record.get("response", {}).get("usage"))
            write_json(self.directory / item["record_file"], record)
            self.persist()
            append_event(self.directory, {"event": "attempt_finished", **item})


def backend_check(frozen, backend, authorized, binding, expected):
    require((frozen["execution_kind"] == "live") == getattr(backend, "is_model", True), "Backend mode differs from frozen mode")
    require(authorized is True and binding == expected, "Separate explicit authorization bound to this phase is required")
    require(backend.model == frozen["model"] and backend.configuration == frozen["settings"], "Frozen model/settings mismatch")
    require((isinstance(backend, CoreWeaveBackend) and backend.name == "coreweave") if backend.is_model else backend.name == "demo", "Unexpected backend")


def empty_evaluation(f, simulated):
    return {"rows": [], "comparison": paired_comparison([], f["plan"]["schedule"], f["plan"]["thresholds"]), "simulated": simulated}


def propose(directory, backend, *, authorized=False, approval_fingerprint=None):
    directory = Path(directory)
    f = check(directory)
    backend_check(f, backend, authorized, approval_fingerprint, fingerprint(f))
    lock(directory / "phase-a.lock")
    write_json(directory / "proposal-authorization.json", {"frozen_fingerprint": fingerprint(f), "explicit_proposal_authorization": True, "recorded_at": utc_now()})
    j = read_json(directory / "experiment.json")
    require(not j["attempts"], "Proposal already attempted")
    j["phase_a"] = "running"
    bounded = Budget(backend, directory, f, j, "A")
    bounded.persist()
    messages = [{"role": "system", "content": f["coach_contract"]["instruction"]}, {"role": "user", "content": serialize_packet(f["packet"])}]
    call = {"messages": messages, "response_format": json_response_format("protocol_proposer", f["coach_contract"]["schema"]),
            "started_at": utc_now(), "simulated": not backend.is_model, "outcome": "failed"}
    write_json(directory / "proposal-call.json", call)
    candidate = None
    try:
        reply = bounded.complete("protocol_proposer", messages, f["packet"], response_schema=f["coach_contract"]["schema"])
        call.update(redact(json_safe(reply.attempt or {"response_received": True, "raw_content": json.dumps(reply.value, ensure_ascii=False), "usage": reply.usage}), backend))
        call["value"] = redact(json_safe(reply.value), backend)
        candidate = compile_proposal(call["raw_content"], f["packet"], f["harness"])
        require(candidate["proposal"] == reply.value, "Saved raw/parsed coach response differs")
        candidate["simulated"] = not backend.is_model
        write_json(directory / "candidate.json", candidate)
        role = candidate["changed_roles"][0]
        write_text(directory / "protocol.diff", "".join(difflib.unified_diff(f["harness"]["prompts"][role].splitlines(True),
                   candidate["harness"]["prompts"][role].splitlines(True), fromfile="parent/"+role, tofile=candidate["candidate_id"]+"/"+role)))
        call["outcome"] = "compiled_awaiting_purpose_review"
        j["phase_a"] = "awaiting_proposal_review"
    except BaseException as exc:
        call.update(redact(json_safe(getattr(exc, "attempt", {})), backend))
        call.update(error_type=type(exc).__name__, error=redact(str(exc), backend))
        j["phase_a"] = "stopped"
    finally:
        call.update(ended_at=utc_now(), token_usage=token_usage(call.get("usage")))
        write_json(directory / "proposal-call.json", call)
        bounded.persist()
        evaluation = empty_evaluation(f, not backend.is_model)
        phase_output = directory / "phase-a-review"
        render(directory, f, evaluation, candidate if (directory / "candidate.json").exists() else None, output=phase_output)
        names = ["proposal-call.json", "candidate.json", "protocol.diff"]
        write_json(directory / "proposal-seal.json", {n: sha(directory / n) for n in names if (directory / n).exists()})
        if (directory / "candidate.json").exists():
            write_json(directory / "PURPOSE_REVIEW_TEMPLATE.json", {"binding": proposal_binding(directory), "reviewer": "",
                "reviewer_type": "independent_human", "independence_attestation": "", "verdict": "uncertain",
                "checks": {k: {"verdict": "uncertain", "reason": "", "proposal_quotes": []} for k in PURPOSE_CHECKS}})
    return j


def trials(directory, backend, *, authorized=False, approval_binding=None):
    directory = Path(directory)
    f = check(directory)
    expected = trial_binding(directory)  # Missing/uncertain/rejected review fails before any agent transport.
    backend_check(f, backend, authorized, approval_binding, expected)
    lock(directory / "phase-b.lock")
    write_json(directory / "trial-authorization.json", {"binding": expected, "explicit_trial_authorization": True, "recorded_at": utc_now()})
    j = read_json(directory / "experiment.json")
    require(j["phase_a"] == "awaiting_proposal_review" and j["phase_b"] == "not_started", "Unexpected phase state")
    j["phase_b"] = "running"
    bounded = Budget(backend, directory, f, j, "B")
    bounded.persist()
    candidate = read_json(directory / "candidate.json")
    rows = []
    try:
        for index, entry in enumerate(f["plan"]["schedule"], 1):
            check(directory)
            bounded.activate({**entry, "trial": index})
            j["active_trial"] = bounded.active
            bounded.persist()
            root = directory / "trials"
            before = set(root.iterdir()) if root.exists() else set()
            try:
                harness = f["harness"] if entry["arm"] == "baseline" else candidate["harness"]
                result = run_incident(f["cases"][entry["case_id"]], bounded, root, harness)
                run_dir = result["output_dir"]
            except RunFailed as exc:
                run_dir = str(exc.run_dir)
            except BaseException:
                created = [p for p in root.iterdir() if p.is_dir() and p not in before] if root.exists() else []
                if len(created) == 1:
                    j["trials"].append({**entry, "trial": index, "run_dir": str(created[0].resolve()), "interrupted": True})
                bounded.persist()
                raise
            trial = {**entry, "trial": index, "run_dir": str(run_dir)}
            j["trials"].append(trial)
            bounded.persist()
            a = analyze_run(run_dir, f["answers"][entry["case_id"]], f["annotations"][entry["case_id"]])
            events = [json.loads(l) for l in (Path(run_dir) / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
            rows.append({**trial, "analysis": a, "calls": [e["payload"] for e in events if e["event"] in {"model_response", "model_call_failed"}]})
            write_json(directory / f"analysis-{index:02d}.json", a)
            require(a["operational_failure"] not in {"provider", "infrastructure"}, "Stopped after provider/infrastructure failure")
        check(directory)
        trial_binding(directory)
        j["phase_b"] = "completed"
        j.pop("active_trial", None)
    except BaseException as exc:
        j.update(phase_b="stopped", error_type=type(exc).__name__, error=redact(str(exc), backend))
    finally:
        bounded.persist()
        comparison = paired_comparison(rows, f["plan"]["schedule"], f["plan"]["thresholds"])
        unanalysed = [t for t in j["trials"] if t["run_dir"] not in {r["run_dir"] for r in rows}]
        evaluation = {"rows": rows, "comparison": comparison, "simulated": not backend.is_model, "unanalysed_trials": unanalysed}
        write_json(directory / "evaluation.json", evaluation)
        render(directory, f, evaluation, candidate)
        write_json(directory / "selection.json", {"selected": "V1", "protocol_fingerprint": fingerprint(f["protocol"]),
                   "objective_gate": "failed" if comparison["failures"] else "inconclusive" if comparison["unknown"] else "passed",
                   "status": "awaiting_final_independent_review", "automatic_promotion": False})
        write_json(directory / "outcome-seal.json", {str(p.relative_to(directory)): sha(p) for p in directory.rglob("*") if p.is_file() and p.name != "outcome-seal.json"})
    return j


def preflight(directory):
    f = check(directory)
    if f["execution_kind"] == "live":
        make_backend(f)
    return {"experiment": str(Path(directory).resolve()), "optimizer_version": VERSION, "frozen_fingerprint": fingerprint(f),
            "source_fingerprint": fingerprint(f["source_hashes"]), "test_count": f["test_receipt"]["test_count"],
            "phase_a_started": (Path(directory) / "phase-a.lock").exists(), "phase_b_started": (Path(directory) / "phase-b.lock").exists(),
            "phase_a_authorized": (Path(directory) / "proposal-authorization.json").exists(),
            "phase_b_authorized": (Path(directory) / "trial-authorization.json").exists(),
            "recorded_attempts": len(read_json(Path(directory) / "experiment.json")["attempts"]),
            "credentials_and_configuration_checked_locally": f["execution_kind"] == "live", "remote_access_verified": False,
            "budget": f["plan"]["budget"], "model_calls": 0, "holdout": "not_provisioned"}


def analyze_reviews(directory, external, output):
    directory, output = Path(directory), Path(output).resolve()
    require(output.is_relative_to((PROJECT_ROOT / "review").resolve()), "Use a new review output directory")
    f = check(directory)
    verify_outputs(directory)
    evaluation = read_json(directory / "evaluation.json")
    candidate = read_json(directory / "candidate.json")
    expected = {"frozen_fingerprint": fingerprint(f), "candidate_protocol_fingerprint": candidate["protocol_fingerprint"], "evaluation_fingerprint": fingerprint(evaluation)}
    require(external["binding"] == expected, "External review binding mismatch")
    all_ids = {r["analysis"]["run_id"] for r in evaluation["rows"]}
    all_ids.update(read_json(Path(t["run_dir"]) / "metadata.json")["run_id"] for t in evaluation.get("unanalysed_trials", []))
    complete = {r["analysis"]["run_id"] for r in evaluation["rows"] if r["analysis"]["run_status"] == "completed"}
    require(set(external["trial_run_ids"]) == all_ids and len(external["trial_run_ids"]) == len(all_ids)
            and set(external["rubric_reviews"]) == complete, "Review must cover all operational trials and exactly real diagnoses")
    output.mkdir(parents=True, exist_ok=False)
    draft = render(directory, f, evaluation, candidate, external["rubric_reviews"], output)
    write_json(output / "provenance.json", {"source_experiment": str(directory.resolve()), "review_fingerprint": fingerprint(external),
               "independence_authenticated": False, "human_confirmation_recorded": False, "selection_changed": False})
    return draft
