"""Milestone 2 commands; baseline CLI and historical scorer remain available."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from handoffforge.backends import CoreWeaveBackend
from handoffforge.environment import load_env
from handoffforge.evidence import DEVELOPMENT, analyze_run, read_json, validate_dataset
from handoffforge.pilot import run_pilot
from handoffforge.runner import PROJECT_ROOT
from handoffforge.storage import write_json


def main():
    parser = argparse.ArgumentParser(description="Versioned evidence-flow analysis; no optimizer")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    pilot = sub.add_parser("pilot")
    pilot.add_argument("--output", type=Path, required=True)
    analyze = sub.add_parser("analyze")
    analyze.add_argument("--run-dir", type=Path, required=True)
    analyze.add_argument("--output", type=Path, required=True)
    analyze.add_argument("--review", type=Path)
    analyze.add_argument("--answers", type=Path, help="Custom legacy answer map; pair with --annotation")
    analyze.add_argument("--annotation", type=Path, help="Single-case v2 annotation; pair with --answers")
    export = sub.add_parser("export")
    export.add_argument("--run-dir", type=Path, required=True)
    export.add_argument("--project", required=True, help="Authorized entity/project")
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "validate":
        cases, _, _ = validate_dataset()
        print(f"Validated {len(cases)} development cases, labels, rubrics and timeline constraints")
    elif args.command == "pilot":
        load_env(PROJECT_ROOT / ".env")
        run_pilot(args.output, CoreWeaveBackend(temperature=0.2, top_p=1.0))
    elif args.command == "analyze":
        cid = read_json(args.run_dir / "incident.json")["id"]
        if bool(args.answers) != bool(args.annotation):
            parser.error("--answers and --annotation must be supplied together")
        if args.answers:
            answer, annotation = read_json(args.answers)[cid], read_json(args.annotation)
        else:
            _, answers, annotations = validate_dataset()
            answer, annotation = answers[cid], annotations["cases"][cid]
        analysis = analyze_run(args.run_dir, answer, annotation, read_json(args.review) if args.review else None)
        write_json(args.output, analysis)
        print(json.dumps(analysis["metrics"], indent=2))
    elif args.command == "export":
        from handoffforge.lens_export import export_saved_run
        load_env(PROJECT_ROOT / ".env")
        receipt = export_saved_run(args.run_dir, args.project, args.output)
        print(json.dumps({k: receipt[k] for k in ("status", "conversation_id", "span_count", "url")}, indent=2))


if __name__ == "__main__":
    main()
