"""Version 3.4 CLI: no execution without separate phase-specific authorization."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from handoffforge.environment import load_env
from handoffforge.optimizer_v34 import (DEFAULT_CONFIG, analyze_reviews, check, preflight, prepare, propose,
    proposal_binding, record_purpose_review, run_checks, trial_binding, trials)
from handoffforge.live_cycle import make_backend
from handoffforge.evidence import read_json
from handoffforge.runner import PROJECT_ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(description="One-role semantic optimizer with separate proposal and trial authorization")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Full deterministic/mock suite; write a new version 3 receipt")
    freeze = commands.add_parser("prepare", help="Freeze inputs after checks; no network")
    freeze.add_argument("--output", type=Path, required=True)
    freeze.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    for name in ("preflight", "proposal-binding", "trial-binding"):
        p = commands.add_parser(name)
        p.add_argument("--experiment", type=Path, required=True)
    p = commands.add_parser("propose", help="At most one live coach attempt, then mandatory stop")
    p.add_argument("--experiment", type=Path, required=True)
    p.add_argument("--approve-proposal", choices=["APPROVE-1-COACH-CALL"], required=True)
    p.add_argument("--frozen-fingerprint", required=True)
    p = commands.add_parser("review-proposal", help="Record an explicitly confirmed external human purpose review; no inference")
    p.add_argument("--experiment", type=Path, required=True)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument("--confirm-independent-human-review", action="store_true", required=True)
    p = commands.add_parser("trials", help="At most 96 live agent attempts; separate authorization and passed purpose review")
    p.add_argument("--experiment", type=Path, required=True)
    p.add_argument("--approve-trials", choices=["APPROVE-96-AGENT-CALLS"], required=True)
    p.add_argument("--binding", required=True)
    p = commands.add_parser("analyze-review", help="Validate external final review into a new draft directory; no selection")
    p.add_argument("--experiment", type=Path, required=True)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            result = run_checks()
            print(json.dumps({k: v for k, v in result.items() if k != "sources"}, indent=2))
            return 0 if result["passed"] else 1
        if args.command in {"prepare", "preflight", "propose", "trials"}:
            load_env(PROJECT_ROOT / ".env")
        if args.command == "prepare":
            result = preflight(prepare(args.output, args.config))
        elif args.command == "preflight":
            result = preflight(args.experiment)
        elif args.command == "proposal-binding":
            result = proposal_binding(args.experiment)
        elif args.command == "trial-binding":
            result = trial_binding(args.experiment)
        elif args.command == "review-proposal":
            result = record_purpose_review(args.experiment, read_json(args.file), confirmed=args.confirm_independent_human_review)
        elif args.command == "analyze-review":
            result = analyze_reviews(args.experiment, read_json(args.file), args.output)
        else:
            frozen = check(args.experiment)
            backend = make_backend(frozen)
            result = (propose(args.experiment, backend, authorized=True, approval_fingerprint=args.frozen_fingerprint)
                      if args.command == "propose" else trials(args.experiment, backend, authorized=True, approval_binding=args.binding))
            result = {k: v for k, v in result.items() if k not in {"attempts", "trials"}}
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print("Semantic optimizer stopped: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
