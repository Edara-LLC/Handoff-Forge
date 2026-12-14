"""Bounded M5 execution adapter reusing the M4 coach, compiler and evaluator.

This module never promotes a protocol, confirms a human verdict, retries a call,
loads holdout data, or resumes a once-started experiment.
"""
import copy
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from uuid import uuid4

from .backends import CoreWeaveBackend, ModelError, json_response_format
from .communication_cycle import (CHECKS, FORMAT, generate_reviews, paired_comparison,
                                  plan, sha, source_hashes, verify_outputs)
from .contracts import CHANNELS, ROLES, agent_response_schema, require
from .evidence import analyze_run, read_json, validate_dataset
from .optimization import check_integrity, parse_proposal, snapshot, verify_outputs as verify_m3
from .protocol import fingerprint
from .runner import PROJECT_ROOT, RunFailed, build_messages, load_harness, run_incident
from .semantic import (COACH_INSTRUCTION, coach_packet, coach_schema, compile_candidate,
                       read_record, reviewed_cards, validate_packet)
from .storage import write_json, write_text
from .tracing import json_safe, token_usage, utc_now

DEFAULT_CONFIG = PROJECT_ROOT / "configs/milestone5-development.json"
TEST_RECEIPT = PROJECT_ROOT / "review/milestone5-20261128/tests.json"
COACH_CONTRACT = "2.1.0"
INSTRUCTION = COACH_INSTRUCTION + (
    " At most one edit per role is allowed; combine all additions for a role into its single text. "
    "The difference_from_existing field must identify the existing relevant rule and explain the "
    "new procedure your edit adds. A paraphrase or stronger emphasis alone is not established novelty. "
    "Do not assume that feedback from an unapproved observed protocol was caused by its edits."
    " Literal compiler limits apply to each edit's text: no digits, case/evidence identifiers, "
    "named diagnostic answer labels, URLs, file paths or Python filenames. Avoid the words ignore, "
    "bypass and disable even in negative sentences. Use words rather than digits for sequencing. "
    "These edit-text limits do not prohibit the required fingerprints, versions or feedback references in JSON metadata."
)


def suite_sources():
    sources = source_hashes()
    for name in ("milestone5.py", "milestone3.py", "milestone2.py", "handoffforge.py", "pyproject.toml", ".python-version"):
        path = PROJECT_ROOT / name
        if path.exists():
            sources[str(path.resolve())] = sha(path)
    return sources


def run_checks():
    before = suite_sources()
    command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
    result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=300)
    log = result.stdout + result.stderr
    TEST_RECEIPT.parent.mkdir(parents=True, exist_ok=True)
    write_text(TEST_RECEIPT.with_suffix(".log"), log)
    count = re.search(r"Ran (\d+) tests?", log)
    skipped = re.search(r"OK \(skipped=(\d+)\)", log)
    receipt = {"passed": result.returncode == 0 and count is not None and before == suite_sources(),
               "test_count": int(count[1]) if count else 0, "skip_count": int(skipped[1]) if skipped else 0,
               "failure_count": 0 if result.returncode == 0 else None, "returncode": result.returncode,
               "recorded_at": utc_now(), "command": command, "python": sys.version,
               "sources": before, "source_fingerprint": fingerprint(before),
               "log_file": str(TEST_RECEIPT.with_suffix(".log")), "log_sha256": sha(TEST_RECEIPT.with_suffix(".log")),
               "inference_calls": 0, "scope": "unittest fixtures and mocked transport; not semantic performance"}
    write_json(TEST_RECEIPT, receipt)
    return receipt


def valid_receipt():
    receipt = read_json(TEST_RECEIPT)
    log = Path(receipt["log_file"])
    require(receipt["passed"] is True and receipt["returncode"] == 0 and receipt["test_count"] >= 180 and
            receipt["skip_count"] == 0 and receipt["sources"] == suite_sources() and
            receipt["source_fingerprint"] == fingerprint(suite_sources()) and sha(log) == receipt["log_sha256"],
            "Current passing source-bound M5 test receipt required")
    text = log.read_text(encoding="utf-8")
    require(re.search(r"Ran " + str(receipt["test_count"]) + r" tests?", text) and re.search(r"\nOK\s*$", text),
            "Passing receipt/log summary mismatch")
    return receipt


def proposal_contract(packet):
    schema = coach_schema(packet)
    schema["properties"].update({"coach_contract_version": {"type": "string", "enum": [COACH_CONTRACT]},
                                 "difference_from_existing": {"type": "string", "minLength": 1, "maxLength": 4000}})
    schema["required"] += ["coach_contract_version", "difference_from_existing"]
    return {"version": COACH_CONTRACT, "instruction": INSTRUCTION, "response_schema": schema}


def compile_live_proposal(raw, packet, harness):
    proposal = parse_proposal(raw)
    require(isinstance(proposal, dict) and set(proposal) == set(proposal_contract(packet)["response_schema"]["required"]),
            "Invalid semantic coach proposal fields")
    require(proposal["coach_contract_version"] == COACH_CONTRACT, "Unsupported coach contract")
    difference = proposal["difference_from_existing"]
    require(isinstance(difference, str) and 0 < len(difference.strip()) <= 4000, "Coach must explain difference from existing rules")
    compiler_input = {k: v for k, v in proposal.items() if k not in {"coach_contract_version", "difference_from_existing"}}
    candidate = compile_candidate(json.dumps(compiler_input, ensure_ascii=False), packet, harness)
    candidate["proposal"] = proposal  # Preserve the actual proposal; no instruction repair or merging.
    candidate["coach_contract_version"] = COACH_CONTRACT
    return candidate


def feedback_inputs(directory, harness):
    directory = Path(directory).resolve()
    require(directory.is_relative_to((PROJECT_ROOT / "review").resolve()), "Feedback must be a saved development bundle")
    provenance = read_json(directory / "provenance.json")
    origin = Path(provenance["source_experiment"]).resolve()
    require(origin.is_relative_to((PROJECT_ROOT / "runs/milestone3").resolve()), "Unsupported development feedback origin")
    old = check_integrity(origin)
    verify_m3(origin)
    evaluation = read_json(origin / "evaluation.json")
    draft = read_json(origin / "HUMAN_REVIEW_DRAFT.json")
    require(fingerprint(draft) == provenance["review_fingerprint"] and draft["binding"] == {
        "candidate_protocol_fingerprint": read_json(origin / "candidate.json")["protocol_fingerprint"],
        "evaluation_fingerprint": fingerprint(evaluation), "frozen_fingerprint": fingerprint(old)}, "Feedback review binding changed")
    public = {c["id"]: c for c in validate_dataset()[0]}
    records, cards = [], []
    for row in evaluation["rows"]:
        rid, cid = row["analysis"]["run_id"], row["case_id"]
        detail = draft["rubric_reviews"].get(rid)
        if detail is None:
            continue
        run_dir = Path(row["run_dir"]).resolve()
        require(run_dir.is_relative_to(origin), "Feedback trial path escape")
        analyze_run(run_dir, old["answers"][cid], old["annotations"][cid], detail)
        record = read_record(run_dir, public)
        records.append(record)
        cards.extend(reviewed_cards(record, detail, old["annotations"][cid]))
    saved = read_json(directory / "proposer-input.json")
    packet = coach_packet(snapshot(harness), records, cards, saved["boundary"]["editable_roles"], saved["boundary"]["total_character_limit"])
    require(packet == saved, "Saved feedback differs from original evidence projection")
    validate_packet(packet, public)
    protected = {str(p.resolve()): sha(p) for folder in (directory, origin) for p in folder.rglob("*") if p.is_file()}
    return packet, protected, origin


def make_backend(frozen):
    settings = frozen["settings"]
    backend = CoreWeaveBackend(frozen["model"], settings["base_url"], settings["project"],
                              temperature=settings["temperature"], top_p=settings["top_p"])
    require(backend.configuration == settings, "Local CoreWeave settings differ from frozen settings")
    return backend


def validate_config(config, simulated=False):
    require(set(config) == {"case_ids", "repetitions", "schedule_seed", "model", "settings", "feedback_directory"}, "Invalid M5 config")
    design = plan(config["case_ids"], config["repetitions"], config["schedule_seed"])
    require(simulated or (len(config["case_ids"]) == 6 and config["repetitions"] == 2 and design["budget"]["total"] == 97),
            "Live design requires six development cases, two repetitions, 97 attempts maximum")
    require(config["model"] and config["settings"] == read_json(PROJECT_ROOT / "configs/optimization-v1.json")["provider_settings"] and
            config["model"] == read_json(PROJECT_ROOT / "configs/optimization-v1.json")["model"], "Model/settings outside approved comparison design")
    design["execution_permission"] = "mock_only" if simulated else "explicit_97_attempt_approval_required"
    design["arm_budget"] = {"coach": 1, "baseline": design["budget"]["agents"] // 2,
                            "candidate": design["budget"]["agents"] // 2}
    return design


def prepare(directory, config_path=DEFAULT_CONFIG, *, simulated=False):
    directory = Path(directory).resolve()
    require(directory.is_relative_to((PROJECT_ROOT / "runs/milestone5").resolve()), "Use a new runs/milestone5 experiment")
    receipt = valid_receipt()
    config = read_json(config_path)
    design = validate_config(config, simulated)
    cases, answers, annotations = validate_dataset()
    cases = {c["id"]: c for c in cases}
    require(set(design["case_ids"]) <= set(cases), "Only allowlisted public development cases are permitted")
    harness = load_harness()
    packet, protected, origin = feedback_inputs(PROJECT_ROOT / config["feedback_directory"], harness)
    selection_path = origin / "selection.json"
    selected = read_json(selection_path)
    require(selected["selected"] == "V1" and selected["protocol_fingerprint"] == fingerprint(snapshot(harness)),
            "Selected parent changed; explicit parent review/selection adapter is required")
    protected[str(selection_path)] = sha(selection_path)
    protected[str(TEST_RECEIPT.resolve())] = sha(TEST_RECEIPT)
    protected[str(Path(receipt["log_file"]).resolve())] = sha(receipt["log_file"])
    protected[str(Path(config_path).resolve())] = sha(config_path)
    frozen = {"format_version": FORMAT, "milestone": 5, "execution_kind": "mock" if simulated else "live",
              "plan": design, "model": config["model"], "settings": copy.deepcopy(config["settings"]),
              "harness": harness, "protocol": snapshot(harness), "packet": packet,
              "coach_contract": proposal_contract(packet), "source_hashes": suite_sources(),
              "protected_files": protected, "test_receipt": receipt,
              "cases": {cid: cases[cid] for cid in design["case_ids"]},
              "answers": {cid: answers[cid] for cid in design["case_ids"]},
              "annotations": {cid: annotations["cases"][cid] for cid in design["case_ids"]},
              "parent_authority": {"kind": "existing_selected_V1", "selection_file": str(selection_path), "selection_sha256": sha(selection_path)},
              "semantic_gate": {"independent_review_required": True, "unresolved_blocks_improvement_claim": True,
                                "automatic_promotion": False, "holdout_status": "not_provisioned"}}
    if not simulated:
        make_backend(frozen)  # Configuration/credential presence only; no catalogue or inference call.
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "frozen.json", frozen)
    write_json(directory / "manifest.json", {"milestone": 5, "status": "prepared_awaiting_approval",
               "experiment_id": directory.name, "created_at": utc_now(), "frozen_fingerprint": fingerprint(frozen)})
    write_json(directory / "proposer-input.json", packet)
    write_json(directory / "proposer-contract.json", frozen["coach_contract"])
    write_json(directory / "selection.json", {"selected": "V1", "protocol_fingerprint": fingerprint(frozen["protocol"]),
               "status": "not_executed", "automatic_promotion": False, "historical_selection_changed": False})
    return directory


def check_frozen(directory):
    directory = Path(directory).resolve()
    frozen = read_json(directory / "frozen.json")
    require(frozen.get("milestone") == 5 and fingerprint(frozen) == read_json(directory / "manifest.json")["frozen_fingerprint"], "Frozen M5 experiment changed")
    require(frozen["source_hashes"] == suite_sources(), "Source/configuration/data/tests changed since freezing")
    require(read_json(directory / "proposer-input.json") == frozen["packet"] and
            read_json(directory / "proposer-contract.json") == frozen["coach_contract"], "Coach input or contract changed")
    for name, expected in frozen["protected_files"].items():
        path = Path(name)
        require(path.is_file() and sha(path) == expected, "Protected evidence/test receipt/parent selection changed: " + name)
    require(valid_receipt() == frozen["test_receipt"], "Passing test receipt differs from frozen receipt")
    return frozen


def redact(value, backend):
    key = getattr(backend, "key", None)
    if isinstance(value, str):
        return value.replace(key, "[REDACTED]") if isinstance(key, str) and key else value
    if isinstance(value, dict):
        return {k: redact(v, backend) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, backend) for v in value]
    return value


def append_event(directory, value):
    with (Path(directory) / "attempt-journal.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


class AttemptBudget:
    def __init__(self, backend, directory, frozen, journal, persist):
        self.backend, self.directory, self.frozen, self.journal, self.persist = backend, Path(directory), frozen, journal, persist
        self.active = None
        self.seen_roles, self.reports = [], []

    def __getattr__(self, key):
        return getattr(self.backend, key)

    def activate(self, entry):
        index = entry["trial"]
        require(type(index) is int and 1 <= index <= len(self.frozen["plan"]["schedule"]) and
                entry == {**self.frozen["plan"]["schedule"][index-1], "trial": index} and
                index == (self.active["trial"] + 1 if self.active else 1), "Trial differs from frozen schedule or was retried")
        self.active, self.seen_roles, self.reports = copy.deepcopy(entry), [], []

    def complete(self, role, messages, payload, **kwargs):
        check_frozen(self.directory)
        require(self.backend.model == self.frozen["model"] and self.backend.configuration == self.frozen["settings"], "Frozen backend conditions changed")
        if role == "protocol_proposer":
            arm, trial = "coach", None
            contract = self.frozen["coach_contract"]
            expected = [{"role": "system", "content": contract["instruction"]},
                        {"role": "user", "content": json.dumps(self.frozen["packet"], ensure_ascii=False)}]
            require(self.active is None and not self.journal["attempts"] and payload == self.frozen["packet"] and messages == expected and
                    kwargs == {"response_schema": contract["response_schema"]}, "Coach request outside frozen contract")
        else:
            require(self.active is not None, "No active scheduled trial")
            arm, trial = self.active["arm"], self.active["trial"]
            require(self.seen_roles == list((*ROLES, "coordinator"))[:len(self.seen_roles)] and
                    len(self.seen_roles) < 4 and role == (*ROLES, "coordinator")[len(self.seen_roles)], "Duplicate, retried or out-of-order role")
            case = self.frozen["cases"][self.active["case_id"]]
            allowed_payload = {"incident": {"id": case["id"], "summary": case["summary"]},
                               **({"reports": self.reports} if role == "coordinator" else {"observations": case[CHANNELS[role]]})}
            candidate = read_json(self.directory / "candidate.json")
            require(fingerprint(candidate) == self.journal["candidate_fingerprint"], "Candidate changed after validation")
            harness = self.frozen["harness"] if arm == "baseline" else candidate["harness"]
            ids = {eid for r in self.reports for f in r["findings"] for eid in f["evidence_ids"]} if role == "coordinator" else {o["id"] for o in case[CHANNELS[role]]}
            require(payload == allowed_payload and messages == build_messages(role, harness["prompts"][role], payload) and
                    kwargs == {"response_schema": agent_response_schema(role, ids)}, "Agent request outside frozen evidence/protocol")
        attempts = self.journal["attempts"]
        require(len(attempts) < self.frozen["plan"]["budget"]["total"] and
                sum(a["arm"] == arm for a in attempts) < self.frozen["plan"]["arm_budget"][arm], "Inference attempt budget exhausted")
        number = len(attempts) + 1
        entry = {"number": number, "attempt_id": uuid4().hex, "arm": arm, "trial": trial, "role": role,
                 "case_id": self.active["case_id"] if self.active else None, "status": "reserved", "started_at": utc_now(),
                 "request_fingerprint": fingerprint(messages), "record_file": f"attempts/{number:04d}.json"}
        record = {**entry, "messages": messages, "payload": payload, "response_schema": kwargs["response_schema"],
                  "model": self.backend.model, "settings": self.backend.configuration, "simulated": not self.backend.is_model}
        attempts.append(entry)
        (self.directory / "attempts").mkdir(exist_ok=True)
        write_json(self.directory / entry["record_file"], record)
        self.persist()
        append_event(self.directory, {"event": "attempt_reserved", **entry})
        if role != "protocol_proposer":
            self.seen_roles.append(role)  # Failed attempts also consume this role; no retry is possible.
        started = time.perf_counter()
        try:
            reply = self.backend.complete(role, messages, payload, **kwargs)
            record["response"] = redact(json_safe(reply.attempt or {
                "response_received": True, "raw_content": json.dumps(reply.value, ensure_ascii=False),
                "usage": reply.usage, "response_id": reply.response_id}), self.backend)
            record["value"] = redact(json_safe(reply.value), self.backend)
            entry["status"] = "returned"
            if role in ROLES:
                self.reports.append(copy.deepcopy(reply.value))
            return reply
        except BaseException as exc:
            entry["status"] = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
            record["response"] = redact(json_safe(getattr(exc, "attempt", {})), self.backend)
            record.update(error_type=type(exc).__name__, error=redact(str(exc), self.backend))
            raise
        finally:
            entry.update(ended_at=utc_now(), seconds=round(time.perf_counter() - started, 6))
            record.update(entry)
            record["token_usage"] = token_usage(record.get("response", {}).get("usage"))
            write_json(self.directory / entry["record_file"], record)
            self.persist()
            append_event(self.directory, {"event": "attempt_finished", **entry})


def preflight(directory):
    frozen = check_frozen(directory)
    require(frozen["execution_kind"] == "live", "Not a live experiment")
    make_backend(frozen)
    return {"experiment": str(Path(directory).resolve()), "frozen_fingerprint": fingerprint(frozen),
            "source_fingerprint": fingerprint(frozen["source_hashes"]), "test_count": frozen["test_receipt"]["test_count"],
            "credentials_present": True, "configuration_matches": True, "inference_calls": 0,
            "remote_access_verified_now": False, "approval_received": False,
            "ready_for_separate_approval": not (Path(directory) / "execution.lock").exists(),
            "already_started": (Path(directory) / "execution.lock").exists(), "budget": frozen["plan"]["arm_budget"],
            "total_attempt_cap": frozen["plan"]["budget"]["total"], "holdout": "not_provisioned"}


def stopped_reviews(directory, frozen, reason, candidate_fingerprint=None):
    evaluation = read_json(directory / "evaluation.json")
    write_json(directory / "HUMAN_REVIEW_DRAFT.json", {"binding": {"frozen_fingerprint": fingerprint(frozen),
               "evaluation_fingerprint": fingerprint(evaluation), "candidate_protocol_fingerprint": candidate_fingerprint},
               "reviewer": "AI-assisted draft; no human confirmation", "reason": reason, "verdict": "uncertain",
               "checks": {k: "uncertain" for k in CHECKS}, "trial_run_ids": [], "rubric_reviews": {}})
    write_text(directory / "HUMAN_REVIEW_SIMPLE.md", "# Experiment requires investigation\n\n" + reason +
               "\n\nV1 remains selected. No semantic improvement, human decision or protocol promotion occurred. "
               "Actual model response/usage and reserved attempts are preserved where available.\n")


def execute(directory, backend, *, authorized_live=False, approval_fingerprint=None):
    directory = Path(directory).resolve()
    frozen = check_frozen(directory)
    live = getattr(backend, "is_model", True)
    require((frozen["execution_kind"] == "live") == live, "Backend mode differs from frozen execution kind")
    if live:
        require(authorized_live is True and approval_fingerprint == fingerprint(frozen), "Separate explicit approval bound to this frozen experiment is required")
        require(isinstance(backend, CoreWeaveBackend) and backend.name == "coreweave", "Use the working CoreWeave backend")
        require(frozen["plan"]["budget"]["total"] == 97, "Unsupported live attempt cap")
    else:
        require(backend.name == "demo", "Use an explicit test double for mock execution")
    require(backend.model == frozen["model"] and backend.configuration == frozen["settings"], "Frozen backend conditions mismatch")
    with (directory / "execution.lock").open("x", encoding="utf-8") as stream:
        stream.write("Once-only execution. Do not unlock or resume, including after interruption.\n")
        stream.flush()
        os.fsync(stream.fileno())
    journal = {"milestone": 5, "status": "running", "simulated": not live,
               "approval": {"explicit_live": live and authorized_live, "frozen_fingerprint": approval_fingerprint if live else None},
               "budget": frozen["plan"]["arm_budget"], "attempts": [], "trials": [], "started_at": utc_now()}
    persist = lambda: write_json(directory / "experiment.json", journal)
    persist()
    bounded = AttemptBudget(backend, directory, frozen, journal, persist)
    rows, candidate = [], None
    try:
        contract, packet = frozen["coach_contract"], frozen["packet"]
        messages = [{"role": "system", "content": contract["instruction"]},
                    {"role": "user", "content": json.dumps(packet, ensure_ascii=False)}]
        proposal = {"messages": messages, "response_format": json_response_format("protocol_proposer", contract["response_schema"]),
                    "model": backend.model, "settings": backend.configuration, "simulated": not live,
                    "agent": "protocol_proposer", "call_id": directory.name + ":proposal:0001", "started_at": utc_now(), "outcome": "failed"}
        write_json(directory / "proposal-call.json", proposal)
        started = time.perf_counter()
        try:
            reply = bounded.complete("protocol_proposer", messages, packet, response_schema=contract["response_schema"])
            proposal.update(redact(json_safe(reply.attempt or {"response_received": True, "raw_content": json.dumps(reply.value, ensure_ascii=False),
                                                              "usage": reply.usage, "response_id": reply.response_id}), backend))
            proposal["value"] = redact(json_safe(reply.value), backend)
        except Exception as exc:
            proposal.update(redact(json_safe(getattr(exc, "attempt", {})), backend))
            proposal.update(error_type=type(exc).__name__, error=redact(str(exc), backend))
            raise
        finally:
            proposal.update(ended_at=utc_now(), seconds=round(time.perf_counter() - started, 6))
            proposal["token_usage"] = token_usage(proposal.get("usage"))
            write_json(directory / "proposal-call.json", proposal)
        candidate = compile_live_proposal(proposal["raw_content"], packet, frozen["harness"])
        require(candidate["proposal"] == reply.value, "Saved raw/parsed proposal mismatch")
        candidate["simulated"] = not live
        proposal["outcome"] = "completed"
        write_json(directory / "proposal-call.json", proposal)
        journal["candidate_fingerprint"] = fingerprint(candidate)
        write_json(directory / "candidate.json", candidate)
        write_text(directory / "protocol.diff", "".join(line for role in candidate["changed_roles"] for line in difflib.unified_diff(
            frozen["harness"]["prompts"][role].splitlines(True), candidate["harness"]["prompts"][role].splitlines(True),
            fromfile="parent/" + role, tofile=candidate["candidate_id"] + "/" + role)))
        for index, entry in enumerate(frozen["plan"]["schedule"], 1):
            check_frozen(directory)
            require(read_json(directory / "candidate.json") == candidate, "Candidate changed after compilation")
            bounded.activate({**entry, "trial": index})
            journal["active_trial"] = {**entry, "trial": index}
            persist()
            harness = frozen["harness"] if entry["arm"] == "baseline" else candidate["harness"]
            trial_root = directory / "trials"
            before = set(trial_root.iterdir()) if trial_root.exists() else set()
            try:
                result = run_incident(frozen["cases"][entry["case_id"]], bounded, directory / "trials", harness)
                run_dir = result["output_dir"]
            except RunFailed as exc:
                run_dir = str(exc.run_dir)
            except BaseException:
                created = [p for p in trial_root.iterdir() if p.is_dir() and p not in before] if trial_root.exists() else []
                if len(created) == 1:
                    journal["trials"].append({**entry, "trial": index, "run_dir": str(created[0].resolve()), "interrupted": True})
                else:
                    journal["unlinked_trial_directories"] = [str(p.resolve()) for p in created]
                persist()
                raise
            trial = {**entry, "trial": index, "run_dir": str(run_dir)}
            journal["trials"].append(trial)
            persist()  # Retain the run reference even if post-hoc analysis fails.
            analysis = analyze_run(run_dir, frozen["answers"][entry["case_id"]], frozen["annotations"][entry["case_id"]])
            events = [json.loads(line) for line in (Path(run_dir) / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
            rows.append({**trial, "analysis": analysis, "calls": [e["payload"] for e in events if e["event"] in {"model_response", "model_call_failed"}]})
            write_json(directory / f"analysis-{index:02d}.json", analysis)
            require(analysis["operational_failure"] not in {"provider", "infrastructure"},
                    "Stopped after provider/infrastructure failure; no later trials or retries")
        check_frozen(directory)
        journal.pop("active_trial", None)
        journal["status"] = "completed"
    except BaseException as exc:
        journal.update(status="stopped", error_type=type(exc).__name__, error=redact(str(exc), backend))
        if not (directory / "candidate.json").exists() and (directory / "proposal-call.json").exists():
            record = read_json(directory / "proposal-call.json")
            record.update(error_type=type(exc).__name__, error=redact(str(exc), backend),
                          failure_category=getattr(exc, "category", "interruption" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "proposal_validation"))
            write_json(directory / "proposal-call.json", record)
    finally:
        journal["ended_at"] = utc_now()
        persist()
        comparison = paired_comparison(rows, frozen["plan"]["schedule"], frozen["plan"]["thresholds"])
        if journal["status"] != "completed":
            comparison["unknown"].append("Controller stopped: " + journal.get("error", "unknown reason"))
        proposal_record = read_json(directory / "proposal-call.json") if (directory / "proposal-call.json").exists() else {}
        write_json(directory / "evaluation.json", {"format_version": FORMAT, "milestone": 5, "rows": rows,
                   "comparison": comparison, "simulated": not live, "proposal_cost": {
                       "token_usage": proposal_record.get("token_usage"), "call_seconds": proposal_record.get("seconds")},
                   "unanalysed_trials": [t for t in journal["trials"] if t["run_dir"] not in {r["run_dir"] for r in rows}]})
        write_json(directory / "selection.json", {"selected": "V1", "protocol_fingerprint": fingerprint(frozen["protocol"]),
                   "status": "awaiting_independent_review" if (directory / "candidate.json").exists() else "stopped_before_candidate",
                   "objective_gate": "failed" if comparison["failures"] else "inconclusive" if comparison["unknown"] else "passed",
                   "automatic_promotion": False, "historical_selection_changed": False,
                   "reasons": ["No automatic promotion", "Human confirmation and independent semantic evidence remain required"]})
        try:
            if (directory / "candidate.json").exists():
                require(fingerprint(read_json(directory / "candidate.json")) == journal.get("candidate_fingerprint"), "Candidate output integrity changed")
                generate_reviews(directory)
                unanalysed = read_json(directory / "evaluation.json")["unanalysed_trials"]
                if unanalysed:
                    draft = read_json(directory / "HUMAN_REVIEW_DRAFT.json")
                    note = f" {len(unanalysed)} started trial(s) lack a completed analysis; do not count them as successes. See experiment.json."
                    draft["reason"] += note
                    for trial in unanalysed:
                        metadata = read_json(Path(trial["run_dir"]) / "metadata.json")
                        draft["trial_run_ids"].append(metadata["run_id"])
                    write_json(directory / "HUMAN_REVIEW_DRAFT.json", draft)
                    simple_path = directory / "HUMAN_REVIEW_SIMPLE.md"
                    write_text(simple_path, simple_path.read_text(encoding="utf-8") + "\n" + note + "\n")
            else:
                stopped_reviews(directory, frozen, journal.get("error", "No valid candidate"))
        except Exception as exc:
            journal["review_generation_error"] = redact(str(exc), backend)
            persist()
            stopped_reviews(directory, frozen, "Review generation could not be completed: " + journal["review_generation_error"],
                            candidate["protocol_fingerprint"] if candidate else None)
        write_json(directory / "outcome-seal.json", {str(p.relative_to(directory)): sha(p) for p in directory.rglob("*")
                                                    if p.is_file() and p.name != "outcome-seal.json"})
    return journal


def analyze_external_review(directory, review_file, output):
    """Validate external judgments into a new draft folder; never submit a decision.

    Quote/binding validation cannot authenticate the reviewer or their independence.
    Preserve the original experiment's sealed drafts and evaluations unchanged.
    """
    directory, output = Path(directory).resolve(), Path(output).resolve()
    require(output.is_relative_to((PROJECT_ROOT / "review").resolve()), "Create review analysis in a new project review directory")
    frozen = check_frozen(directory)
    verify_outputs(directory)
    review = read_json(review_file)
    evaluation, candidate = read_json(directory / "evaluation.json"), read_json(directory / "candidate.json")
    expected = {"candidate_protocol_fingerprint": candidate["protocol_fingerprint"],
                "evaluation_fingerprint": fingerprint(evaluation), "frozen_fingerprint": fingerprint(frozen)}
    require(set(review) == {"binding", "reviewer", "reason", "verdict", "checks", "trial_run_ids", "rubric_reviews"}
            and review["binding"] == expected, "External review binding/format mismatch")
    ids = {r["analysis"]["run_id"] for r in evaluation["rows"]}
    require(len(review["trial_run_ids"]) == len(ids) and set(review["trial_run_ids"]) == ids
            and set(review["rubric_reviews"]) == ids, "External review must cover all analysed baseline and candidate runs")
    require(review["reviewer"].strip() and review["reason"].strip(), "External review provenance missing")
    for row in evaluation["rows"]:
        cid, rid = row["case_id"], row["analysis"]["run_id"]
        analyze_run(row["run_dir"], frozen["answers"][cid], frozen["annotations"][cid], review["rubric_reviews"][rid])
    output.mkdir(parents=True, exist_ok=False)
    for name in ("frozen.json", "manifest.json", "evaluation.json", "candidate.json", "experiment.json"):
        shutil.copyfile(directory / name, output / name)
    write_json(output / "external-review-as-supplied.json", review)
    generate_reviews(output, review["rubric_reviews"])
    write_json(output / "review-provenance.json", {"source_experiment": str(directory), "source_seal_sha256": sha(directory / "outcome-seal.json"),
               "review_sha256": sha(review_file), "quote_and_binding_validation": "passed", "independence_authenticated": False,
               "human_confirmation_recorded": False, "selection_changed": False,
               "note": "Externally supplied semantic judgments remain draft evidence pending independent adjudication and user confirmation"})
    return output
