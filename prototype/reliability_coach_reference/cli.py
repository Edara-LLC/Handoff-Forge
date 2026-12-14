"""Prepare, preflight, or execute the scoped reliability coach experiments."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from handoffforge.environment import load_env
from . import diagnostic, recursive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment',choices=['diagnostic','recursive'])
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    run = commands.add_parser('run')
    run.add_argument('--approve',required=True)
    run.add_argument('--fingerprint',required=True)
    args = parser.parse_args()
    scope,approval = ((diagnostic,'APPROVE-REFERENCE-COACH-DIAGNOSTIC') if args.experiment=='diagnostic'
                      else (recursive,'APPROVE-REFERENCE-COACH-RECURSIVE'))
    try:
        if args.command in ('run','preflight'):
            load_env(ROOT/'.env')
        if args.command=='run':
            if args.approve!=approval:
                raise ValueError('Approval must match the command scope')
            result = scope.execute(args.fingerprint)
        else:
            result = getattr(scope,args.command)()
            if args.command=='preflight':
                result['local_credentials_configured'] = {name:bool(os.getenv(name,'').strip())
                                                           for name in ('OPENROUTER_API_KEY','WANDB_API_KEY')}
    except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
        detail = str(exc)
        for name in ('OPENROUTER_API_KEY','WANDB_API_KEY'):
            if secret := os.getenv(name):
                detail = detail.replace(secret,'[REDACTED]')
        print(detail,file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
