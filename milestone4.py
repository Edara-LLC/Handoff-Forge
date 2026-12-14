"""Offline semantic feedback and paired-plan preparation. No live execution command."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from handoffforge.communication_cycle import plan, prepare
from handoffforge.evidence import analyze_run, read_json, validate_dataset
from handoffforge.optimization import check_integrity, snapshot, verify_outputs
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.semantic import COACH_INSTRUCTION, coach_packet, coach_schema, number_hints, read_record, reviewed_cards
from handoffforge.storage import write_json


def feedback(experiment, output, include_coordinator=False):
    experiment, output = Path(experiment).resolve(), Path(output).resolve()
    require_root = (PROJECT_ROOT / "review").resolve()
    if not output.is_relative_to(require_root):
        raise ValueError("Create a new feedback directory under project review")
    frozen = check_integrity(experiment)
    verify_outputs(experiment)
    draft = read_json(experiment / "HUMAN_REVIEW_DRAFT.json")
    evaluation = read_json(experiment / "evaluation.json")
    if draft["binding"] != {"candidate_protocol_fingerprint": read_json(experiment / "candidate.json")["protocol_fingerprint"],
                            "evaluation_fingerprint": fingerprint(evaluation), "frozen_fingerprint": fingerprint(frozen)}:
        raise ValueError("Review binding mismatch")
    cases, _, _ = validate_dataset()
    public = {c["id"]: c for c in cases}
    records, cards, hints = [], [], []
    for row in evaluation["rows"]:
        detail = draft["rubric_reviews"].get(row["analysis"]["run_id"])
        if detail is None:
            continue
        cid = row["case_id"]
        # Private read-only validation. None of this analysis is supplied to the coach.
        analyze_run(row["run_dir"], frozen["answers"][cid], frozen["annotations"][cid], detail)
        record = read_record(row["run_dir"], public)
        records.append(record)
        cards.extend(reviewed_cards(record, detail, frozen["annotations"][cid]))
        hints.append({"run_id": record["run_id"], "hints": number_hints(record)})
    roles = ["logs", "deployment", "database"] + (["coordinator"] if include_coordinator else [])
    packet = coach_packet(snapshot(load_harness()), records, cards, roles)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "feedback.json", cards)
    write_json(output / "literal-hints.json", hints)
    write_json(output / "proposer-input.json", packet)
    write_json(output / "proposer-contract.json", {"instruction": COACH_INSTRUCTION, "schema": coach_schema(packet)})
    write_json(output / "provenance.json", {"source_experiment": str(experiment), "review_fingerprint": fingerprint(draft),
               "parent_protocol_fingerprint": packet["base_protocol_fingerprint"], "review_status": "unconfirmed_AI_draft",
               "inference_calls": 0, "selection_changed": False,
               "note": "Grounding validation is deterministic; semantic labels remain unconfirmed hypotheses"})
    return {"output": str(output), "records": len(records), "feedback_cards": len(cards)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Milestone 4 offline tools; live inference is unavailable")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("feedback")
    build.add_argument("--experiment", required=True, type=Path)
    build.add_argument("--output", required=True, type=Path)
    build.add_argument("--include-coordinator", action="store_true")
    design = commands.add_parser("plan")
    design.add_argument("--cases", nargs="+", required=True)
    design.add_argument("--repetitions", type=int, default=2)
    design.add_argument("--seed", type=int, default=41)
    freeze = commands.add_parser("prepare-mock")
    freeze.add_argument("--feedback-directory", required=True, type=Path)
    freeze.add_argument("--output", required=True, type=Path)
    freeze.add_argument("--cases", nargs="+", required=True)
    freeze.add_argument("--repetitions", type=int, default=2)
    args = parser.parse_args(argv)
    try:
        if args.command == "feedback":
            result = feedback(args.experiment, args.output, args.include_coordinator)
        elif args.command == "plan":
            proposed = plan(args.cases, args.repetitions, args.seed)
            cases, _, _ = validate_dataset()
            if not set(args.cases) <= {c["id"] for c in cases}:
                raise ValueError("Unknown public development case")
            result = proposed
        else:
            config = read_json(PROJECT_ROOT / "configs/optimization-v1.json")
            result = str(prepare(args.output, read_json(args.feedback_directory / "proposer-input.json"),
                                 plan(args.cases, args.repetitions), config["model"], config["provider_settings"]))
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print("Offline preparation stopped: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
