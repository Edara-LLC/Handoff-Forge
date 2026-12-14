"""Prepare, preflight or execute a separately approved coach-edit experiment."""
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
    parser.add_argument('stage',choices=['diagnostic','recursive'])
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    execute = commands.add_parser('run')
    execute.add_argument('--approve',required=True)
    execute.add_argument('--fingerprint',required=True)
    args = parser.parse_args()
    if args.stage=='diagnostic':
        stage,approval = diagnostic,'APPROVE-RELIABILITY-COACH-EDIT-DIAGNOSTIC'
    else:
        stage,approval = recursive,'APPROVE-RELIABILITY-FAULT-EDIT-RECOVERY'
    try:
        if args.command in ('preflight','run'):
            load_env(ROOT/'.env')
        if args.command=='run':
            if args.approve!=approval:
                raise ValueError('Approval must match the requested stage')
            result = stage.execute(args.fingerprint)
        else:
            result = getattr(stage,args.command)()
            if args.command=='preflight':
                result['local_credentials_configured'] = {name:bool(os.getenv(name,'').strip())
                                                          for name in ('OPENROUTER_API_KEY','WANDB_API_KEY')}
    except (OSError,ValueError,RuntimeError,TypeError,KeyError) as error:
        message = str(error)
        for name in ('OPENROUTER_API_KEY','WANDB_API_KEY'):
            if secret := os.getenv(name):
                message = message.replace(secret,'[REDACTED]')
        print(message,file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
