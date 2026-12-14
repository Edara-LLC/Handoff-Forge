"""Prepare, verify, or once-only run the frozen coach comparison."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from handoffforge.environment import load_env
from . import design, run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for action in ('prepare', 'preflight', 'run'):
        sub = commands.add_parser(action)
        sub.add_argument('--experiment', type=Path, default=design.EXPERIMENT)
        if action == 'run':
            sub.add_argument('--approve', choices=['APPROVE-UNIVERSAL-COACH-AB'], required=True)
            sub.add_argument('--fingerprint', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'prepare':
            result = design.prepare(args.experiment)
        elif args.command == 'preflight':
            result = design.preflight(args.experiment)
        else:
            load_env(ROOT / '.env')
            result = run.execute(args.experiment, args.fingerprint)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        detail = str(error)
        for name in ('OPENROUTER_API_KEY', 'WANDB_API_KEY'):
            if secret := os.getenv(name):
                detail = detail.replace(secret, '[REDACTED]')
        print(detail, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
