"""M5 engineering commands; execute requires separate, fingerprint-bound approval."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from handoffforge.environment import load_env
from handoffforge.live_cycle import (DEFAULT_CONFIG, analyze_external_review, check_frozen, execute, make_backend, preflight,
                                     prepare, run_checks)
from handoffforge.runner import PROJECT_ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(description="A single bounded semantic protocol experiment; never auto-promotes")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Run full deterministic/mocked suite; write a new M5 receipt")
    freeze = commands.add_parser("prepare", help="Freeze a new experiment after checks; no network")
    freeze.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    freeze.add_argument("--output", type=Path, required=True)
    inspect = commands.add_parser("preflight", help="Read-only local integrity/configuration check; no network")
    inspect.add_argument("--experiment", type=Path, required=True)
    review = commands.add_parser("analyze-review", help="Validate externally supplied judgments into a new draft folder; no selection or network")
    review.add_argument("--experiment", type=Path, required=True)
    review.add_argument("--file", type=Path, required=True)
    review.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("execute", help="Requires the user's separate explicit authorization; at most 97 attempts")
    run.add_argument("--experiment", type=Path, required=True)
    run.add_argument("--approve-live", choices=["APPROVE-97-CALLS"], required=True)
    run.add_argument("--frozen-fingerprint", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            result = run_checks()
            print(json.dumps({k: v for k, v in result.items() if k != "sources"}, indent=2))
            return 0 if result["passed"] else 1
        if args.command == "analyze-review":
            print(analyze_external_review(args.experiment, args.file, args.output))
            return 0
        load_env(PROJECT_ROOT / ".env")
        if args.command == "prepare":
            directory = prepare(args.output, args.config)
            result = preflight(directory)
        elif args.command == "preflight":
            result = preflight(args.experiment)
        else:
            frozen = check_frozen(args.experiment)
            from handoffforge.protocol import fingerprint
            if args.frozen_fingerprint != fingerprint(frozen):
                raise ValueError("Approval fingerprint does not match the prepared experiment")
            result = execute(args.experiment, make_backend(frozen), authorized_live=True,
                             approval_fingerprint=args.frozen_fingerprint)
            result = {k: v for k, v in result.items() if k not in {"attempts", "trials"}}
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        # Backend error messages exclude credentials; never dump environment or request headers.
        print("M5 experiment stopped: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
