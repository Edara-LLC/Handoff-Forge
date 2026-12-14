"""Draft reviews cover all operational trials, only real diagnoses get rubrics."""
import copy
from pathlib import Path

from .communication_cycle import CHECKS, semantic_comparison
from .contracts import require
from .evidence import analyze_run, read_json
from .protocol import fingerprint
from .storage import write_json, write_text


def render(directory, frozen, evaluation, candidate=None, details=None, output=None):
    directory = Path(directory)
    output = Path(output) if output else directory
    details = details or {}
    rows = evaluation["rows"]
    journal = read_json(directory / "experiment.json")
    proposal_call = read_json(directory / "proposal-call.json") if (directory / "proposal-call.json").exists() else None
    complete = {r["analysis"]["run_id"] for r in rows if r["analysis"]["run_status"] == "completed"}
    require(set(details) <= complete, "Final-answer review supplied for failed or unknown investigation")
    reviewed, rubric, operational = [], {}, {}
    table = ["| Case | V1 completed | Candidate completed | Correct completed categories V1 / candidate |", "|---|---:|---:|---:|"]
    for cid in frozen["plan"]["case_ids"]:
        numbers = {}
        for arm in ("baseline", "candidate"):
            subset = [r for r in rows if r["case_id"] == cid and r["arm"] == arm]
            numbers[arm] = (sum(r["analysis"]["run_status"] == "completed" for r in subset),
                            sum(r["analysis"]["metrics"]["diagnosis_category_correct"] is True for r in subset))
        table.append(f"| {cid} | {numbers['baseline'][0]}/{frozen['plan']['repetitions']} | {numbers['candidate'][0]}/{frozen['plan']['repetitions']} | {numbers['baseline'][1]} / {numbers['candidate'][1]} |")
    actual_mistakes = []
    for row in rows:
        a, rid, cid = row["analysis"], row["analysis"]["run_id"], row["case_id"]
        if rid in complete:
            if rid in details:
                a = analyze_run(row["run_dir"], frozen["answers"][cid], frozen["annotations"][cid], details[rid])
                rubric[rid] = copy.deepcopy(details[rid])
                for finding in a["findings"]:
                    if finding.get("status") == "analyst_reviewed":
                        actual_mistakes.append(f"{cid} {row['arm']}: {finding['reason']} Quotes: {finding.get('output_quotes', [])}")
            else:
                rubric[rid] = {"run_id": rid, "annotation_fingerprint": a["annotation_fingerprint"],
                    "reviewer": "AI-assisted unconfirmed draft", "method": "No independent semantic judgment yet",
                    "criteria": {rule["id"]: {"verdict": "uncertain", "reason": "Needs independent source/output comparison",
                                             "output_quotes": [], "source_ids": rule["evidence_ids"]}
                                 for rule in frozen["annotations"][cid]["explanation_rubric"]}, "facts": {}, "failures": []}
        else:
            events = [__import__("json").loads(l) for l in (Path(row["run_dir"]) / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
            failures = [e for e in events if e["event"] in {"model_response", "model_call_failed"} and e["payload"].get("outcome") != "completed"]
            operational[rid] = {"status": a["run_status"], "case_id": cid, "arm": row["arm"],
                "run_dir": row["run_dir"], "actual_failed_call_records": failures,
                "reviewability": "No final diagnosis; final-answer semantic rubric is not applicable",
                "classification": a["operational_failure"], "deterministic_findings": a["findings"]}
            for failed in failures:
                c = failed["payload"]
                actual_mistakes.append(f"{cid} {row['arm']}: {c['agent']} failed {c.get('failure_category')}: {c.get('error')}")
        reviewed.append({**row, "analysis": a})
    semantic = semantic_comparison(reviewed)
    for trial in evaluation.get("unanalysed_trials", []):
        d = Path(trial["run_dir"])
        meta, state = read_json(d / "metadata.json"), read_json(d / "state.json")
        operational[meta["run_id"]] = {"status": state["status"], "analysis_status": "incomplete", "run_dir": str(d),
                "case_id": trial["case_id"], "arm": trial["arm"], "reviewability": "No trusted completed analysis; do not infer correctness", "state": state}
        actual_mistakes.append(trial["case_id"] + ": started trial lacks completed analysis; no accuracy inferred")
    draft = {"review_format_version": "3.0.0", "binding": {"frozen_fingerprint": fingerprint(frozen),
            "candidate_protocol_fingerprint": candidate["protocol_fingerprint"] if candidate else None,
            "evaluation_fingerprint": fingerprint(evaluation)},
            "reviewer": "AI-assisted DRAFT; not human-confirmed or independently authenticated", "verdict": "uncertain",
            "reason": "Keep V1; semantic judgments and explicit final human selection remain outstanding",
            "checks": {k: "uncertain" for k in CHECKS}, "trial_run_ids": [r["analysis"]["run_id"] for r in rows] +
                   [rid for rid in operational if rid not in {r["analysis"]["run_id"] for r in rows}],
            "rubric_reviews": rubric, "operational_reviews": operational,
            "frozen_criteria": frozen["annotations"], "semantic_comparison_draft": semantic,
            "proposal": candidate["proposal"] if candidate else None, "actual_proposal_call": proposal_call,
            "phase_status": {k: journal.get(k) for k in ("phase_a", "phase_b", "error", "error_type")},
            "measured_comparison": evaluation["comparison"], "human_confirmation_recorded": False}
    require(not (output / "HUMAN_REVIEW_DRAFT.json").exists(), "Preserve previous review artifacts")
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "HUMAN_REVIEW_DRAFT.json", draft)
    stage = "No candidate has been created." if not candidate else "Coach-selected changed role: " + candidate["changed_roles"][0] + ". Exact instruction: “" + candidate["proposal"]["procedure"]["text"] + "”"
    if not rows:
        stage += " Agent trials have not run. Zero completed trials here is not a measured failure rate."
    if proposal_call and proposal_call.get("error"):
        stage += " Proposal stopped: " + proposal_call["error"]
    if journal.get("error"):
        stage += " Controller stopped: " + journal["error"]
    simple = ("# Human review — concise draft\n\n**V1 remains selected. This document does not approve a proposal or promote a protocol.**\n\n"
              + ("MOCKED execution: these responses do not demonstrate real model improvement.\n\n" if evaluation["simulated"] else "")
              + stage + "\n\n" + "\n".join(table) + "\n\nMeasured failures and supplied provisional review findings:\n\n"
              + ("\n".join("- " + m for m in actual_mistakes[:6]) if actual_mistakes else "No failures adjudicated yet; this does not establish semantic success.")
              + "\n\nFailed investigations remain in the planned denominator. They have no fictional Coordinator answer. "
              + "Completed answers still need independent review of facts, contradictions, causal mechanism and alternatives. "
              + "Evidence IDs and delivered messages do not by themselves prove preserved meaning. Unknown usage stays unknown; early stopping cannot count as an efficiency gain.\n\n"
              + "Recommendation: withhold promotion. Structural checks, mocks and reviewer-name fields do not establish independent semantic improvement. "
              + "No validated private holdout has been evaluated. Full quotes, failure trails and unresolved criteria are in HUMAN_REVIEW_DRAFT.json.\n")
    write_text(output / "HUMAN_REVIEW_SIMPLE.md", simple)
    return draft
