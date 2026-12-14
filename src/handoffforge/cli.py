import argparse
import json
from pathlib import Path
import sys

from .backends import CoreWeaveBackend, DemoBackend, LiveBackend
from .environment import load_env
from .evaluation import evaluate, load_cases, score_saved_run
from .runner import PROJECT_ROOT, load_harness, run_incident
from .verification import verify_live


def main(argv=None):
    parser = argparse.ArgumentParser(description="HandoffForge: four-agent incident diagnosis")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("cases", help="List bundled synthetic development incidents")
    commands.add_parser("doctor", help="Check CoreWeave settings without sending API calls")
    score = commands.add_parser("score", help="Evaluate an already saved run without model calls")
    score.add_argument("--run-dir", type=Path, required=True)
    score.add_argument("--answers", type=Path, default=PROJECT_ROOT / "data/answers.json")
    commands.add_parser("models", help="Read CoreWeave model catalogue; no completion calls")
    verify = commands.add_parser("verify-live", help="At most one smoke completion plus one four-agent incident")
    verify.add_argument("--journal", type=Path)
    for command in ("demo", "run", "evaluate"):
        sub = commands.add_parser(command)
        sub.add_argument("--dataset", type=Path, help="Public incidents JSON file")
        sub.add_argument("--output", type=Path, help="Output directory (default: project runs/)")
        sub.add_argument("--harness", type=Path, help="Harness JSON containing prompt paths")
        if command != "evaluate":
            sub.add_argument("--case", default="INC-001", help="Incident ID (default: INC-001)")
        if command != "demo":
            sub.add_argument("--backend", choices=("demo", "coreweave", "live"), default="coreweave")
            sub.add_argument("--model", help="Model ID, or set COREWEAVE_MODEL (MODEL_NAME in generic live mode)")
            sub.add_argument("--base-url", help="Chat Completions API base URL")
            sub.add_argument("--project", help="CoreWeave usage tracking: entity/project")
        if command == "evaluate":
            sub.add_argument("--answers", type=Path, help="Separate ground truth JSON")
    args = parser.parse_args(argv)
    try:
        if args.command in {"models", "verify-live"}:
            load_env(PROJECT_ROOT / ".env")
            backend = CoreWeaveBackend()
            if args.command == "models":
                for model in backend.list_models():
                    print(model)
                return 0
            case = load_cases(PROJECT_ROOT / "data/communication_incidents.json")[0]
            answers = json.loads((PROJECT_ROOT / "data/communication_answers.json").read_text(encoding="utf-8"))
            saved = verify_live(backend, case, answers, journal_path=args.journal)
            print(f"Bounded verification completed; diagnosis correct: {saved['diagnosis_correct']}")
            print(f"Saved incident: {saved['incident']['run_dir']}")
            return 0
        if args.command == "score":
            result = score_saved_run(args.run_dir, json.loads(args.answers.read_text(encoding="utf-8")))
            print(f"Saved diagnosis correct: {result['rows'][0]['scores']['root_cause_correct']}")
            print(f"Score: {result['score_file']}")
            return 0
        if args.command == "doctor":
            load_env(PROJECT_ROOT / ".env")
            backend = CoreWeaveBackend()
            print(f"CoreWeave settings ready: model={backend.model}, project={backend.project or 'provider default entity/inference'}")
            print(f"Endpoint: {backend.base_url}")
            print("Credentials present. This checks configuration only; inference access is unverified.")
            return 0
        cases = load_cases(getattr(args, "dataset", None))
        if args.command == "cases":
            for case in cases:
                print(f"{case['id']}  {case['summary']}")
            return 0
        harness = load_harness(args.harness)
        if args.command == "demo" or args.backend == "demo":
            backend = DemoBackend()
        else:
            load_env(PROJECT_ROOT / ".env")
            backend = (CoreWeaveBackend(args.model, args.base_url, args.project) if args.backend == "coreweave"
                       else LiveBackend(args.model, args.base_url))
        if args.command == "evaluate":
            if args.dataset and not args.answers:
                raise ValueError("Supply --answers when evaluating a custom --dataset")
            answer_path = args.answers or PROJECT_ROOT / "data/answers.json"
            answers = json.loads(answer_path.read_text(encoding="utf-8"))
            result = evaluate(cases, answers, backend, args.output, harness)
            print(f"{backend.name.upper()}: {result['completed']}/{result['cases']} completed; "
                  f"overall task success {result['overall_task_success']:.0%}; failures {result['failure_counts']}")
            print(f"Diagnosis accuracy on completed valid predictions: {result['diagnosis_accuracy_completed']}")
            print(f"Evaluation: {result['output_dir']}")
            return 1 if result["failed"] else 0
        case = next((case for case in cases if case["id"] == args.case), None)
        if case is None:
            raise ValueError(f"Unknown case {args.case!r}; run 'python handoffforge.py cases'")
        result = run_incident(case, backend, args.output, harness)
        if backend.name == "demo":
            print("DEMO: deterministic rules; no model API calls were made.")
        print(f"Diagnosis: {result['diagnosis']['root_cause']} ({result['diagnosis']['confidence']:.0%})")
        print(result["diagnosis"]["summary"])
        print(f"Report and communication trace: {result['output_dir']}")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
