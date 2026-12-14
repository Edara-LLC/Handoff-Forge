"""Ground-truth scoring stays outside agent inputs and execution."""
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from .contracts import CAUSES, CHANNELS, ROLES, citations, require, validate_case, validate_report, validate_diagnosis
from .runner import PROJECT_ROOT, RunFailed, fingerprint, load_harness, run_incident, write_json
from .storage import write_text


def load_cases(path=None):
    path = Path(path) if path else PROJECT_ROOT / "data/incidents.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(cases, list) and bool(cases), "incident dataset must be a nonempty list")
    for case in cases:
        validate_case(case)
    require(len({case["id"] for case in cases}) == len(cases), "duplicate incident IDs")
    return cases


def validate_answers(cases, answers):
    require(isinstance(cases, list) and bool(cases), "evaluation cases must be a nonempty list")
    for case in cases:
        validate_case(case)
    require(len({case["id"] for case in cases}) == len(cases), "duplicate incident IDs")
    require(isinstance(answers, dict), "answer key must be an object")
    require(set(answers) == {case["id"] for case in cases}, "answer keys must exactly match case IDs")
    for case in cases:
        answer = answers[case["id"]]
        require(isinstance(answer, dict) and set(answer) == {"root_cause", "required_evidence_ids", "relevant_evidence_ids"},
                "invalid answer fields")
        require(answer["root_cause"] in CAUSES, "invalid expected root cause")
        allowed = {item["id"] for channel in CHANNELS.values() for item in case[channel]}
        citations(answer["relevant_evidence_ids"], allowed, "relevant_evidence_ids", allow_empty=True)
        citations(answer["required_evidence_ids"], answer["relevant_evidence_ids"], "required_evidence_ids", allow_empty=True)


def score_diagnosis(diagnosis, answer):
    cited = set(diagnosis["evidence_ids"])
    required = set(answer["required_evidence_ids"])
    relevant = set(answer["relevant_evidence_ids"])
    return {
        "root_cause_correct": diagnosis["root_cause"] == answer["root_cause"],
        "required_evidence_recall": len(cited & required) / len(required) if required else None,
        "evidence_precision": len(cited & relevant) / len(cited) if cited else None,
    }


def summarize_rows(rows):
    completed = [row for row in rows if row["status"] == "completed"]
    correct = sum(row["scores"].get("root_cause_correct") is True for row in completed)
    counts = {category: sum(row.get("failure_category") == category for row in rows)
              for category in ("provider", "infrastructure", "parsing", "validation")}
    def average(key):
        values = [row["scores"][key] for row in completed if row["scores"][key] is not None]
        return sum(values) / len(values) if values else None
    return {"cases": len(rows), "completed": len(completed), "failed": len(rows) - len(completed),
            "completion_rate": len(completed) / len(rows) if rows else None,
            "overall_task_success": correct / len(rows) if rows else None,
            "accuracy": correct / len(rows) if rows else None,  # Historical alias, explicitly all-case success.
            "diagnosis_accuracy_completed": correct / len(completed) if completed else None,
            "failure_counts": counts, "required_evidence_recall": average("required_evidence_recall"),
            "evidence_precision": average("evidence_precision")}


def score_saved_run(run_directory, answers):
    """Score a committed saved result without any model invocation or source edits."""
    directory = Path(run_directory)
    state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    require(state.get("status") == "completed", "Only committed completed runs can be scored")
    case = json.loads((directory / "incident.json").read_text(encoding="utf-8"))
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    require(result["run_id"] == state["run_id"] and result["case_id"] == case["id"], "Saved run identity mismatch")
    require(result["case_fingerprint"] == fingerprint(case), "Saved incident fingerprint mismatch")
    validate_answers([case], {case["id"]: answers[case["id"]]})
    require(len(result["reports"]) == len(ROLES), "Saved run has incomplete specialist reports")
    for role, report in zip(ROLES, result["reports"]):
        validate_report(report, role, {item["id"] for item in case[CHANNELS[role]]})
    allowed = {eid for report in result["reports"] for finding in report["findings"] for eid in finding["evidence_ids"]}
    validate_diagnosis(result["diagnosis"], allowed)
    protocol = json.loads((directory / "protocol.json").read_text(encoding="utf-8"))
    require(result["protocol_fingerprint"] == fingerprint(protocol), "Saved protocol fingerprint mismatch")
    row = {"case_id": case["id"], "status": "completed", "predicted": result["diagnosis"]["root_cause"],
           "expected": answers[case["id"]]["root_cause"], "scores": score_diagnosis(result["diagnosis"], answers[case["id"]]),
           "run_dir": str(directory.resolve()), "seconds": result["seconds"]}
    report = {"backend": result["backend"], "model": result["model"], "run_id": result["run_id"],
              "protocol_fingerprint": result["protocol_fingerprint"], "answer_fingerprint": fingerprint(answers[case["id"]]),
              **summarize_rows([row]), "rows": [row]}
    destination = directory / ("score-" + uuid4().hex[:12] + ".json")
    write_json(destination, report)
    return {**report, "score_file": str(destination.resolve())}


def evaluate(cases, answers, backend, output_root=None, harness=None):
    # Validate the scorer data before spending any inference calls. Only `case`
    # crosses the run boundary; no answer key is ever passed to an agent.
    validate_answers(cases, answers)
    harness = harness or load_harness()
    root = Path(output_root) if output_root is not None else PROJECT_ROOT / "runs"
    directory = root / ("eval-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12])
    directory.mkdir(parents=True, exist_ok=False)
    rows = []
    for case in cases:
        try:
            result = run_incident(case, backend, directory, harness)
            score = score_diagnosis(result["diagnosis"], answers[case["id"]])
            rows.append({"case_id": case["id"], "status": "completed", "predicted": result["diagnosis"]["root_cause"],
                         "expected": answers[case["id"]]["root_cause"], "scores": score,
                         "run_dir": result["output_dir"], "seconds": result["seconds"],
                         "protocol_fingerprint": result["protocol_fingerprint"]})
        except RuntimeError as exc:
            rows.append({"case_id": case["id"], "status": "failed", "error": str(exc),
                         "failure_category": exc.category if isinstance(exc, RunFailed) else "infrastructure",
                         "run_dir": exc.run_dir if isinstance(exc, RunFailed) else None,
                         "scores": {"root_cause_correct": None}})
        write_json(directory / "progress.json", rows)

    summary = {"backend": backend.name, "model": backend.model, "harness_fingerprint": fingerprint(harness),
               "dataset_fingerprint": fingerprint(cases), "answer_fingerprint": fingerprint(answers),
               **summarize_rows(rows), "rows": rows,
               "output_dir": str(directory.resolve())}
    write_json(directory / "evaluation.json", summary)
    lines = ["# HandoffForge baseline evaluation", "", f"Mode: **{backend.name}** | Model: {backend.model}", ""]
    if backend.name == "demo":
        lines += ["Rule-based smoke check on synthetic development cases. This does not measure LLM quality.", ""]
    diagnosis_accuracy = summary["diagnosis_accuracy_completed"]
    display_accuracy = f"{diagnosis_accuracy:.0%}" if diagnosis_accuracy is not None else "unknown (no valid predictions)"
    lines += [f"Completion rate: {summary['completion_rate']:.0%}. Overall task success: {summary['overall_task_success']:.0%}.",
              f"Diagnosis accuracy on completed valid predictions: {display_accuracy}.",
              f"Failure counts: {summary['failure_counts']}.", "",
              "Evidence scores measure citation-ID overlap, not semantic support. Regression frequency is not measured.", "",
              "| Case | Expected | Predicted | Correct |", "| --- | --- | --- | --- |"]
    lines += [f"| {row['case_id']} | {row.get('expected', '-')} | {row.get('predicted', 'FAILED')} | {row['scores']['root_cause_correct']} |" for row in rows]
    write_text(directory / "evaluation.md", "\n".join(lines) + "\n")
    return summary
