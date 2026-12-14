"""Milestone 4 offline preparation and mock-only paired experiment controller.

No live switch, environment loading, network export or human-confirmation path.
Selection recommendations are data; the active and M3 selections are never written.
"""
import copy
import difflib
import hashlib
import json
import math
from pathlib import Path
import random
import time

from .contracts import require
from .evidence import analyze_run, read_json, validate_dataset
from .optimization import snapshot
from .protocol import fingerprint
from .runner import PROJECT_ROOT, RunFailed, load_harness, run_incident
from .semantic import COACH_INSTRUCTION, coach_schema, compile_candidate, validate_packet
from .storage import write_json, write_text
from .tracing import token_usage, utc_now

FORMAT = "milestone4-1.0.0"
SEMANTIC_EVALUATION_VERSION = "3.0.0-draft"
CHECKS = ("adds_actionable_improvement", "mechanisms_correct", "no_new_distortion",
          "no_unsupported_claims", "no_explanation_regression", "no_fact_preservation_regression")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_hashes():
    paths = [p for folder in ("src/handoffforge", "tests", "prompts", "configs", "data")
             for p in (PROJECT_ROOT / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    paths += [PROJECT_ROOT / name for name in ("milestone4.py",)]
    return {str(p.resolve()): sha(p) for p in sorted(paths) if p.exists()}


def plan(case_ids, repetitions=2, seed=41):
    require(isinstance(case_ids, list) and bool(case_ids) and len(set(case_ids)) == len(case_ids), "Unique development cases required")
    require(type(repetitions) is int and 1 <= repetitions <= 5 and type(seed) is int, "Invalid schedule")
    pairs = [(cid, rep) for rep in range(1, repetitions + 1) for cid in case_ids]
    random.Random(seed).shuffle(pairs)
    schedule = []
    for index, (cid, rep) in enumerate(pairs):
        arms = ("baseline", "candidate") if index % 2 == 0 else ("candidate", "baseline")
        schedule.extend({"case_id": cid, "repetition": rep, "arm": arm} for arm in arms)
    return {"format_version": FORMAT, "split": "development", "case_ids": case_ids,
            "repetitions": repetitions, "schedule_seed": seed, "schedule": schedule,
            "budget": {"proposals": 1, "agents": 8 * len(pairs), "total": 1 + 8 * len(pairs)},
            "thresholds": {"token_ratio": 1.25, "latency_ratio": 2.0},
            "holdout": "not_provisioned", "human_review_required": True,
            "execution_permission": "mock_only", "model_seed": None}


def prepare(directory, packet, experiment_plan, model, settings, harness=None):
    directory = Path(directory).resolve()
    require(directory.is_relative_to((PROJECT_ROOT / "runs/milestone4").resolve()), "Use a new runs/milestone4 directory")
    expected = plan(experiment_plan["case_ids"], experiment_plan["repetitions"], experiment_plan["schedule_seed"])
    require(experiment_plan == expected, "Plan differs from supported frozen design")
    cases, answers, annotations = validate_dataset()
    cases = {c["id"]: c for c in cases}
    require(set(expected["case_ids"]) <= set(cases), "Only allowlisted development cases may be run")
    packet = validate_packet(packet, cases)
    harness = copy.deepcopy(harness or load_harness())
    require(packet["base_protocol_fingerprint"] == fingerprint(snapshot(harness)), "Parent mismatch")
    frozen = {"format_version": FORMAT, "plan": expected, "model": model, "settings": copy.deepcopy(settings),
              "harness": harness, "protocol": snapshot(harness), "packet": copy.deepcopy(packet),
              "coach_instruction": COACH_INSTRUCTION, "coach_schema": coach_schema(packet),
              "cases": {cid: cases[cid] for cid in expected["case_ids"]},
              "answers": {cid: answers[cid] for cid in expected["case_ids"]},
              "annotations": {cid: annotations["cases"][cid] for cid in expected["case_ids"]},
              "source_hashes": source_hashes()}
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "frozen.json", frozen)
    write_json(directory / "manifest.json", {"format_version": FORMAT, "created_at": utc_now(),
                                             "frozen_fingerprint": fingerprint(frozen)})
    write_json(directory / "proposer-input.json", packet)
    write_json(directory / "proposer-contract.json", {"instruction": COACH_INSTRUCTION, "schema": frozen["coach_schema"]})
    return directory


def check_frozen(directory):
    directory = Path(directory)
    frozen = read_json(directory / "frozen.json")
    require(fingerprint(frozen) == read_json(directory / "manifest.json")["frozen_fingerprint"], "Frozen inputs changed")
    require(source_hashes() == frozen["source_hashes"], "Source/data/tests changed since preparation")
    require(read_json(directory / "proposer-input.json") == frozen["packet"], "Coach packet changed")
    require(read_json(directory / "proposer-contract.json") ==
            {"instruction": frozen["coach_instruction"], "schema": frozen["coach_schema"]}, "Coach contract changed")
    return frozen


def verify_outputs(directory):
    directory = Path(directory).resolve()
    for name, expected in read_json(directory / "outcome-seal.json").items():
        path = (directory / name).resolve()
        require(path.is_relative_to(directory) and path.is_file() and sha(path) == expected,
                "Sealed mock experiment output changed")


def paired_comparison(rows, schedule, thresholds):
    """Fresh paired costs; absence of measurement never becomes a zero."""
    failures, unknown = [], []
    expected = [(s["case_id"], s["repetition"], s["arm"]) for s in schedule]
    actual = [(r["case_id"], r["repetition"], r["arm"]) for r in rows]
    if actual != expected:
        unknown.append("Incomplete or mismatched paired schedule")
    totals = {}
    for arm in ("baseline", "candidate"):
        selected = [r for r in rows if r["arm"] == arm]
        calls = [c for r in selected for c in r["calls"]]
        def measured(key):
            values = [c.get("token_usage", {}).get("total_tokens") if key == "tokens" else c.get("seconds") for c in calls]
            valid = bool(values) and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values)
            return sum(values) if valid else None
        totals[arm] = {"trials": len(selected), "completed": sum(r["analysis"]["run_status"] == "completed" for r in selected),
                       "correct": sum(r["analysis"]["metrics"]["diagnosis_category_correct"] is True for r in selected),
                       "calls": len(calls), "tokens": measured("tokens"), "call_seconds": measured("latency")}
        for row in selected:
            a = row["analysis"]
            if a["operational_failure"] in {"provider", "infrastructure"} or a["run_status"] == "incomplete":
                unknown.append(arm + " infrastructure/provider/incomplete run")
            elif a["run_status"] != "completed":
                (failures if arm == "candidate" else unknown).append(arm + " report contract failure")
            if arm == "candidate":
                m = a["metrics"]
                for key in ("diagnosis_category_correct", "delivery_payloads_intact", "received_sufficient_set_ids"):
                    if m[key] is False:
                        failures.append("Candidate failed " + key + ": " + row["case_id"])
    lookup = {(r["case_id"], r["repetition"], r["arm"]): r for r in rows}
    ratios = {}
    complete = actual == expected and all(r["analysis"]["run_status"] == "completed" and len(r["calls"]) == 4 for r in rows)
    for key, metric, limit in (("tokens", "tokens", "token_ratio"), ("latency", "call_seconds", "latency_ratio")):
        before, after = totals["baseline"][metric], totals["candidate"][metric]
        ratios[key] = after / before if complete and before and after is not None else None
        if ratios[key] is None:
            unknown.append("Unknown full paired " + key)
        elif ratios[key] > thresholds[limit]:
            failures.append("Efficiency tolerance exceeded: " + key)
    for cid, rep, arm in expected:
        if arm != "baseline" or (cid, rep, arm) not in lookup or (cid, rep, "candidate") not in lookup:
            continue
        old = lookup[(cid, rep, arm)]["analysis"]["metrics"]
        new = lookup[(cid, rep, "candidate")]["analysis"]["metrics"]
        for key in ("specialist_reporting_coverage_ids", "delivery_retention_ids", "final_citation_sufficient_set_coverage_ids", "final_citation_precision_ids"):
            if old[key] is not None and new[key] is not None and new[key] < old[key]:
                failures.append("ID metric regression: " + key)
    return {"format_version": FORMAT, "failures": sorted(set(failures)), "unknown": sorted(set(unknown)),
            "totals": totals, "paired_ratios": ratios, "semantic_review_required": True,
            "causal_limit": "Descriptive paired development comparison; small sample and model variation remain"}


def semantic_metrics(analysis):
    """A versioned view, not a rewrite of historical scores or an automatic oracle."""
    m = analysis["metrics"]
    reviewed = analysis.get("review") is not None
    counts = {kind: sum(f["category"] == kind for f in analysis["findings"])
              for kind in ("evidence_distortion", "incorrect_reasoning", "unaddressed_received_evidence")}
    return {"version": SEMANTIC_EVALUATION_VERSION, "mechanism_correct": m["mechanism_correct"],
            "fact_preservation": m["fact_reporting_coverage"], "fact_review_coverage": m["fact_review_coverage"],
            "explanation_sufficiency": m["explanation_sufficiency"],
            "reviewed_failure_counts": counts if reviewed else None,
            "claim_audit": "review_judgment_not_exhaustive_proof" if reviewed else "unreviewed",
            "human_confirmation": False}


def semantic_comparison(rows):
    """Only grounded reviewed analyses count. Never assume unreviewed means pass."""
    failures, unknown, improvements = [], [], []
    grouped = {}
    for row in rows:
        grouped.setdefault((row["case_id"], row["repetition"]), {})[row["arm"]] = row["analysis"]
    for identity, pair in grouped.items():
        if set(pair) != {"baseline", "candidate"}:
            unknown.append("Unpaired semantic review")
            continue
        for arm, analysis in pair.items():
            m = analysis["metrics"]
            if analysis.get("review") is None or m["mechanism_correct"] is None or m["explanation_sufficiency"] in {"uncertain", "unreviewed"} or m["fact_reporting_coverage"] is None:
                unknown.append(arm + " semantic review incomplete")
        old, new = pair["baseline"]["metrics"], pair["candidate"]["metrics"]
        if new["mechanism_correct"] is False or new["explanation_sufficiency"] == "insufficient":
            failures.append("Candidate mechanism/explanation failed")
        if any(f["category"] in {"evidence_distortion", "incorrect_reasoning"} for f in pair["candidate"]["findings"]):
            failures.append("Candidate distortion or unsupported reasoning")
        before, after = old["fact_reporting_coverage"], new["fact_reporting_coverage"]
        if before is not None and after is not None:
            if after < before:
                failures.append("Candidate fact-preservation regression")
            elif after > before:
                improvements.append({"pair": list(identity), "metric": "fact_reporting_coverage", "before": before, "after": after})
        if old["explanation_sufficiency"] == "insufficient" and new["explanation_sufficiency"] == "sufficient":
            improvements.append({"pair": list(identity), "metric": "explanation_sufficiency"})
        if old["mechanism_correct"] is False and new["mechanism_correct"] is True:
            improvements.append({"pair": list(identity), "metric": "mechanism_correct"})
        if pair["baseline"].get("review") is not None and pair["candidate"].get("review") is not None:
            for kind in ("evidence_distortion", "incorrect_reasoning", "unaddressed_received_evidence"):
                before_count = sum(f["category"] == kind for f in pair["baseline"]["findings"])
                after_count = sum(f["category"] == kind for f in pair["candidate"]["findings"])
                if after_count > before_count:
                    failures.append("Candidate reviewed failure-count regression: " + kind)
                elif after_count < before_count:
                    improvements.append({"pair": list(identity), "metric": kind, "before": before_count, "after": after_count})
    return {"failures": sorted(set(failures)), "unknown": sorted(set(unknown)), "improvements": improvements,
            "meaningful_improvement_demonstrated": bool(improvements) and not failures and not unknown,
            "human_confirmation": False}


def generate_reviews(directory, reviews=None):
    """Native draft shape, real quotes if supplied, otherwise explicit uncertainty."""
    directory = Path(directory)
    require(not (directory / "HUMAN_REVIEW_DRAFT.json").exists() and
            not (directory / "HUMAN_REVIEW_SIMPLE.md").exists(), "Preserve previous review drafts; use a new directory")
    frozen = read_json(directory / "frozen.json")
    require(frozen["format_version"] == FORMAT and fingerprint(frozen) == read_json(directory / "manifest.json")["frozen_fingerprint"],
            "Review requires intact Milestone 4 frozen inputs")
    evaluation = read_json(directory / "evaluation.json")
    candidate = read_json(directory / "candidate.json")
    reviews = reviews or {}
    run_ids = {r["analysis"]["run_id"] for r in evaluation["rows"]}
    require(set(reviews) <= run_ids, "Unknown reviewed run")
    details, checked_rows, mistakes = {}, [], []
    table = ["| Case / repeat | Arm | Completed | Correct answer category? | Mechanism / explanation |", "|---|---|---|---|---|"]
    for row in evaluation["rows"]:
        a, cid = row["analysis"], row["case_id"]
        rid = a["run_id"]
        detail = reviews.get(rid)
        if detail:
            a = analyze_run(row["run_dir"], frozen["answers"][cid], frozen["annotations"][cid], detail)
            details[rid] = copy.deepcopy(detail)
            for f in a["findings"]:
                if f.get("status") == "analyst_reviewed":
                    mistakes.append(f"- {cid}, {row['arm']}, {f.get('stage', 'specialist')}: {f['reason']} "
                                    + " ".join('“' + q + '”' for q in f.get("output_quotes", [])))
        checked_rows.append({**row, "analysis": a})
        m = a["metrics"]
        table.append(f"| {cid} / {row['repetition']} | {row['arm']} | {a['run_status']} | {m['diagnosis_category_correct']} | "
                     f"{m['mechanism_correct']} / {m['explanation_sufficiency']} |")
        if not detail and a["run_status"] == "completed":
            details[rid] = {"run_id": rid, "annotation_fingerprint": a["annotation_fingerprint"],
                            "reviewer": "AI-assisted draft, unconfirmed", "method": "No semantic judgment performed",
                            "criteria": {rule["id"]: {"verdict": "uncertain", "reason": "Needs independent source/output review",
                                                       "output_quotes": [], "source_ids": rule["evidence_ids"]}
                                         for rule in frozen["annotations"][cid]["explanation_rubric"]},
                            "facts": {}, "failures": []}
    semantics = semantic_comparison(checked_rows)
    reasons = evaluation["comparison"]["failures"] + evaluation["comparison"]["unknown"] + semantics["failures"] + semantics["unknown"]
    checks = {k: "uncertain" for k in CHECKS}
    candidate_rows = [r for r in checked_rows if r["arm"] == "candidate"]
    if any(r["analysis"]["metrics"]["mechanism_correct"] is False for r in candidate_rows):
        checks["mechanisms_correct"] = "fail"
    if any(f["category"] == "incorrect_reasoning" for r in candidate_rows for f in r["analysis"]["findings"]):
        checks["no_unsupported_claims"] = "fail"
    if "Candidate fact-preservation regression" in semantics["failures"]:
        checks["no_fact_preservation_regression"] = "fail"
    journal = read_json(directory / "experiment.json")
    if journal.get("status") == "stopped":
        reasons.append("Controller stopped: " + journal.get("error", "unknown error"))
    draft = {"binding": {"candidate_protocol_fingerprint": candidate["protocol_fingerprint"],
                         "evaluation_fingerprint": fingerprint(evaluation), "frozen_fingerprint": fingerprint(frozen)},
             "reviewer": "AI-assisted DRAFT, not human-confirmed or independent certification",
             "reason": "Withhold promotion. " + ("; ".join(sorted(set(reasons))) or "Human review, novelty and holdout evaluation remain required"),
             "verdict": "uncertain", "checks": checks,
             "trial_run_ids": [r["analysis"]["run_id"] for r in evaluation["rows"]], "rubric_reviews": details}
    write_json(directory / "HUMAN_REVIEW_DRAFT.json", draft)
    baseline, current = evaluation["comparison"]["totals"]["baseline"], evaluation["comparison"]["totals"]["candidate"]
    simple = ("# Candidate review — concise AI-assisted draft\n\n"
              "**Keep the selected parent. No human approval has been recorded.**\n\n"
              + ("This experiment is MOCKED. These outputs do not demonstrate real model improvement.\n\n" if evaluation["simulated"] else "")
              + f"Fresh baseline completed {baseline['completed']}/{baseline['trials']}; candidate completed {current['completed']}/{current['trials']}. "
              + f"Expected answer categories: baseline {baseline['correct']}, candidate {current['correct']}. "
              + "These counts do not establish truthful reports or complete explanations.\n\n"
              + "\n".join(table) + "\n\nActual mistakes identified by a supplied, quote-validated review:\n\n"
              + ("\n".join(list(dict.fromkeys(mistakes))[:6]) if mistakes else "No semantic mistakes have been adjudicated. This does not mean none occurred.")
              + ("\n\nMore reviewed findings are preserved in HUMAN_REVIEW_DRAFT.json." if len(mistakes) > 6 else "")
              + "\n\nA missing number is like keeping a page number while losing the sentence explaining the answer. "
              + "Literal warnings need review for paraphrases, unit changes and relevance. Message delivery and meaning are scored separately.\n\n"
              + "Token/latency ratios: " + json.dumps(evaluation["comparison"]["paired_ratios"]) + ". Call time is not wall time; proposal cost is separate.\n\n"
              + draft["reason"] + ". No unseen holdout has been provisioned. "
              + "This draft does not submit a decision. Semantic gains require independently reviewed facts, mechanisms, unsupported claims and alternatives; "
              + "historical V1 scores are not used as fresh experimental controls.\n")
    write_text(directory / "HUMAN_REVIEW_SIMPLE.md", simple)
    write_json(directory / "semantic-comparison-draft.json", semantics)
    write_json(directory / "semantic-metrics-draft.json", {"version": SEMANTIC_EVALUATION_VERSION,
               "runs": {r["analysis"]["run_id"]: semantic_metrics(r["analysis"]) for r in checked_rows}})
    return draft


class MockBudget:
    def __init__(self, backend, directory, journal):
        self.backend, self.directory, self.journal = backend, Path(directory), journal

    def __getattr__(self, key):
        return getattr(self.backend, key)

    def complete(self, role, messages, payload, **kwargs):
        require(getattr(self.backend, "is_model", True) is False and self.backend.name == "demo", "Mock controller refuses live backend")
        frozen = check_frozen(self.directory)
        require(self.backend.model == frozen["model"] and self.backend.configuration == frozen["settings"], "Backend conditions changed")
        kind = "proposals" if role == "protocol_proposer" else "agents"
        attempts, budget = self.journal["attempts"], frozen["plan"]["budget"]
        require(len(attempts) < budget["total"] and sum(a["kind"] == kind for a in attempts) < budget[kind], "Budget exhausted")
        if (self.directory / "candidate.json").exists():
            require(fingerprint(read_json(self.directory / "candidate.json")) == self.journal["candidate_fingerprint"], "Candidate changed")
        attempt = {"number": len(attempts) + 1, "kind": kind, "role": role, "request_fingerprint": fingerprint(messages),
                   "started_at": utc_now(), "status": "reserved"}
        attempts.append(attempt)
        write_json(self.directory / "experiment.json", self.journal)
        try:
            reply = self.backend.complete(role, messages, payload, **kwargs)
            attempt["status"] = "returned"
            return reply
        except Exception:
            attempt["status"] = "failed"
            raise
        finally:
            attempt["ended_at"] = utc_now()
            write_json(self.directory / "experiment.json", self.journal)


def execute_mock(directory, backend):
    require(getattr(backend, "is_model", True) is False and backend.name == "demo", "Only mocked execution is implemented; no live authorization switch")
    directory = Path(directory)
    frozen = check_frozen(directory)
    require(backend.model == frozen["model"] and backend.configuration == frozen["settings"], "Frozen backend mismatch")
    with (directory / "execution.lock").open("x", encoding="utf-8") as stream:
        stream.write("Single mock execution. Do not remove to retry.\n")
    journal = {"status": "running", "simulated": True, "attempts": [], "trials": [], "started_at": utc_now()}
    bounded = MockBudget(backend, directory, journal)
    rows = []
    try:
        packet = frozen["packet"]
        messages = [{"role": "system", "content": frozen["coach_instruction"]},
                    {"role": "user", "content": json.dumps(packet, ensure_ascii=False)}]
        started = time.perf_counter()
        try:
            reply = bounded.complete("protocol_proposer", messages, packet, response_schema=frozen["coach_schema"])
        except Exception as exc:
            write_json(directory / "proposal-call.json", {"messages": messages, "simulated": True,
                       "error_type": type(exc).__name__, "error": str(exc), "seconds": time.perf_counter() - started})
            raise
        raw = reply.attempt.get("raw_content", json.dumps(reply.value, ensure_ascii=False))
        write_json(directory / "proposal-call.json", {"messages": messages, "raw_content": raw, "value": reply.value,
                   "simulated": True, "token_usage": token_usage(reply.usage), "seconds": time.perf_counter() - started})
        candidate = compile_candidate(raw, packet, frozen["harness"])
        require(candidate["proposal"] == reply.value, "Proposal parsed/raw mismatch")
        journal["candidate_fingerprint"] = fingerprint(candidate)
        write_json(directory / "candidate.json", candidate)
        diff = "".join(line for role in candidate["changed_roles"] for line in difflib.unified_diff(
            frozen["harness"]["prompts"][role].splitlines(True), candidate["harness"]["prompts"][role].splitlines(True),
            fromfile="parent/" + role, tofile="candidate/" + role))
        write_text(directory / "protocol.diff", diff)
        for entry in frozen["plan"]["schedule"]:
            check_frozen(directory)
            harness = frozen["harness"] if entry["arm"] == "baseline" else candidate["harness"]
            try:
                result = run_incident(frozen["cases"][entry["case_id"]], bounded, directory / "trials", harness)
                run_dir = result["output_dir"]
            except RunFailed as exc:
                run_dir = exc.run_dir
            journal["trials"].append({**entry, "run_dir": str(run_dir)})
            write_json(directory / "experiment.json", journal)
            analysis = analyze_run(run_dir, frozen["answers"][entry["case_id"]], frozen["annotations"][entry["case_id"]])
            events = [json.loads(l) for l in (Path(run_dir) / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
            rows.append({**entry, "run_dir": str(run_dir), "analysis": analysis,
                         "calls": [e["payload"] for e in events if e["event"] in {"model_response", "model_call_failed"}]})
        check_frozen(directory)
        journal["status"] = "completed"
    except Exception as exc:
        journal.update(status="stopped", error_type=type(exc).__name__, error=str(exc))
    comparison = paired_comparison(rows, frozen["plan"]["schedule"], frozen["plan"]["thresholds"])
    write_json(directory / "evaluation.json", {"format_version": FORMAT, "rows": rows, "comparison": comparison, "simulated": True})
    journal["ended_at"] = utc_now()
    write_json(directory / "experiment.json", journal)
    write_json(directory / "selection.json", {"status": "mock_only_no_promotion", "selected": "parent",
               "protocol_fingerprint": fingerprint(frozen["protocol"]), "historical_selection_changed": False,
               "reasons": ["Mock results cannot authorize promotion", "Semantic review and a separate live experiment are required"]})
    if (directory / "candidate.json").exists():
        generate_reviews(directory)
    else:
        # No candidate means no candidate semantic judgments. Still produce both review artifacts.
        write_json(directory / "HUMAN_REVIEW_DRAFT.json", {"binding": {"frozen_fingerprint": fingerprint(frozen),
                   "evaluation_fingerprint": fingerprint(read_json(directory / "evaluation.json")),
                   "candidate_protocol_fingerprint": None}, "reviewer": "AI-assisted unconfirmed draft",
                   "reason": "No valid candidate was created: " + journal.get("error", "unknown error"), "verdict": "uncertain",
                   "checks": {k: "uncertain" for k in CHECKS}, "trial_run_ids": [], "rubric_reviews": {}})
        write_text(directory / "HUMAN_REVIEW_SIMPLE.md", "# Mock experiment stopped\n\nNo valid candidate was created. "
                   + journal.get("error", "") + "\n\nThe parent remains selected. No semantic improvement or human approval is claimed.\n")
    write_json(directory / "outcome-seal.json", {str(p.relative_to(directory)): sha(p) for p in directory.rglob("*")
                                                if p.is_file() and p.name != "outcome-seal.json"})
    return journal
