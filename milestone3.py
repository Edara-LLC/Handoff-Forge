"""Prepare locally; live execution requires its own explicit approval flag."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from handoffforge.optimization import (DEFAULT_CONFIG, check_integrity, execute_experiment, prepare_experiment,
                                     read_json, record_human_review, review_binding, rollback, run_checks)


def main(argv=None):
    parser = argparse.ArgumentParser(description="One bounded protocol improvement experiment")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Run local mocked/unittest checks and record a source-bound receipt")
    prepare = commands.add_parser("prepare", help="Freeze local inputs; no network")
    prepare.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    prepare.add_argument("--output", type=Path, required=True)
    execute = commands.add_parser("execute", help="One proposal and up to 24 agent attempts; requires separate user approval")
    execute.add_argument("--experiment", type=Path, required=True)
    execute.add_argument("--approve-live", choices=["APPROVE-25-CALLS"], required=True)
    template = commands.add_parser("review-template", help="Print fingerprint-bound human review form")
    template.add_argument("--experiment", type=Path, required=True)
    review = commands.add_parser("review")
    review.add_argument("--experiment", type=Path, required=True)
    review.add_argument("--file", type=Path, required=True)
    review.add_argument("--confirm-human-review", action="store_true", required=True)
    back = commands.add_parser("rollback")
    back.add_argument("--experiment", type=Path, required=True)
    back.add_argument("--reason", required=True)
    export = commands.add_parser("export", help="Export saved real records only; zero inference")
    export.add_argument("--experiment", type=Path, required=True)
    export.add_argument("--project", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            receipt = run_checks()
            print(json.dumps(receipt, indent=2))
            return 0 if receipt["passed"] else 1
        elif args.command == "prepare":
            print(prepare_experiment(args.output, args.config))
        elif args.command == "execute":
            from handoffforge.backends import CoreWeaveBackend
            from handoffforge.environment import load_env
            from handoffforge.runner import PROJECT_ROOT
            config = check_integrity(args.experiment)["config"]
            load_env(PROJECT_ROOT / ".env")
            backend = CoreWeaveBackend(config["model"], config["provider_settings"]["base_url"], config["provider_settings"]["project"])
            backend.generation = {k: config["provider_settings"][k] for k in ("temperature", "top_p")}
            backend.configuration.update(backend.generation)
            print(json.dumps(execute_experiment(args.experiment, backend, authorized_live=True), indent=2))
        elif args.command == "review-template":
            evaluation = read_json(args.experiment / "evaluation.json")
            print(json.dumps({"binding": review_binding(args.experiment), "reviewer": "", "reason": "",
                "verdict": "uncertain", "trial_run_ids": [r["analysis"]["run_id"] for r in evaluation["rows"]], "rubric_reviews": {},
                "checks": {k: "uncertain" for k in ("adds_actionable_improvement", "mechanisms_correct", "no_new_distortion",
                    "no_unsupported_claims", "no_explanation_regression", "no_fact_preservation_regression")}}, indent=2))
        elif args.command == "review":
            print(json.dumps(record_human_review(args.experiment, read_json(args.file), confirmed=args.confirm_human_review), indent=2))
        elif args.command == "rollback":
            print(json.dumps(rollback(args.experiment, args.reason), indent=2))
        elif args.command == "export":
            from handoffforge.environment import load_env
            from handoffforge.runner import PROJECT_ROOT
            from handoffforge.lens_export import export_optimization
            load_env(PROJECT_ROOT / ".env")
            print(json.dumps(export_optimization(args.experiment, args.project), indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        # Backend transport errors and controller records never contain credentials.
        print(f"Experiment stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
