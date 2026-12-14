"""Prepare, inspect or execute a separately approved fault-recovery stage."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from handoffforge.environment import load_env
from . import design,run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['baseline','recursive'])
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    execute = commands.add_parser('run')
    execute.add_argument('--approve',required=True)
    execute.add_argument('--fingerprint',required=True)
    args = parser.parse_args()
    directory,approval = ((design.BASELINE,'APPROVE-RELIABILITY-FAULT-BASELINE') if args.stage=='baseline'
                          else (design.RECURSIVE,'APPROVE-RELIABILITY-FAULT-RECOVERY'))
    try:
        if args.command in ('preflight','run'):
            load_env(ROOT/'.env')
        if args.command=='run':
            if args.approve!=approval:
                raise ValueError('Approval must match the exact stage')
            result = run.execute(directory,args.fingerprint)
        elif args.command=='prepare':
            run.engine.prepare(directory)
            result = run.preflight(directory)
        else:
            result = run.preflight(directory)
            result['local_credentials_configured'] = {name:bool(os.getenv(name,'').strip())
                                                      for name in ('OPENROUTER_API_KEY','WANDB_API_KEY')}
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
        detail = str(exc)
        for key in ('OPENROUTER_API_KEY','WANDB_API_KEY'):
            if secret := os.getenv(key):
                detail = detail.replace(secret,'[REDACTED]')
        print(detail,file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
