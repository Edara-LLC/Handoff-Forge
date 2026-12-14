"""Run the one-call provider smoke test or manage a separate coach-context freeze."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from handoffforge.environment import load_env
from . import coach, smoke


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("smoke").add_argument("--approve", required=True, choices=["APPROVE-ONE-OPENROUTER-SMOKE"])
    for name in ("prepare", "preflight", "run"):
        command = commands.add_parser(name)
        command.add_argument("--experiment", type=Path, default=coach.EXPERIMENT)
        if name == "run":
            command.add_argument("--approve", required=True, choices=["APPROVE-OPENROUTER-COACH"])
            command.add_argument("--fingerprint", required=True)
    args = parser.parse_args(argv)
    try:
        load_env(ROOT / ".env")
        if args.command == "smoke":
            coach.test_receipt()
            result = smoke.run()
        elif args.command == "prepare":
            result = coach.prepare(args.experiment)
        elif args.command == "preflight":
            result = coach.preflight(args.experiment)
        else:
            result = coach.run(args.experiment, args.fingerprint)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as error:
        detail = str(error)
        for name in ("OPENROUTER_API_KEY", "WANDB_API_KEY"):
            if key := os.getenv(name):
                detail = detail.replace(key, "[REDACTED]")
        print(detail, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
