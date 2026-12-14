"""Prepare, preflight or execute an explicitly authorized development baseline."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))

from handoffforge.environment import load_env
from . import engine


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'preflight', 'run'):
        command = commands.add_parser(name)
        command.add_argument('--experiment', type=Path, default=engine.EXPERIMENT)
        if name == 'run':
            command.add_argument('--approve', choices=['APPROVE-UNCERTAINTY-BASELINE'], required=True)
            command.add_argument('--fingerprint', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'run':
            load_env(ROOT/'.env')
            result = engine.execute(args.experiment, args.fingerprint)
        else:
            result = getattr(engine, args.command)(args.experiment)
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
