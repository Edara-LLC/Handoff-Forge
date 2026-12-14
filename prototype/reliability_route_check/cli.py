"""Prepare or explicitly authorize the corrected reliability freeze."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))

from handoffforge.environment import load_env
from . import recursive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    run = commands.add_parser('run')
    run.add_argument('--approve', required=True, choices=['APPROVE-RELIABILITY-COREWEAVE-STATUS'])
    run.add_argument('--fingerprint', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'run':
            load_env(ROOT/'.env')
            result = recursive.execute(args.fingerprint)
        else:
            result = recursive.prepare() if args.command == 'prepare' else recursive.preflight()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        message = str(exc)
        for name in ('OPENROUTER_API_KEY', 'WANDB_API_KEY'):
            if secret := os.getenv(name):
                message = message.replace(secret, '[REDACTED]')
        print(message, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
