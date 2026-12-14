"""Prepare and, after separate approval, execute the Phase 3B timeline replay."""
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
    for name in ('prepare', 'preflight', 'run'):
        sub = commands.add_parser(name)
        sub.add_argument('--experiment', type=Path, default=design.EXPERIMENT)
        if name == 'run':
            sub.add_argument('--approve', choices=['APPROVE-COORDINATOR-TIMELINE-AB'], required=True)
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
            if key := os.getenv(name):
                detail = detail.replace(key, '[REDACTED]')
        print(detail, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
