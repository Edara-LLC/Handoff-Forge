"""Prepare, preflight or execute the exact coach-only model comparison."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from handoffforge.environment import load_env
from . import design, run


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command',required=True)
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    execute = commands.add_parser('run')
    execute.add_argument('--approve',required=True,choices=['APPROVE-RELIABILITY-COACH-MODEL-AB'])
    execute.add_argument('--fingerprint',required=True)
    args = cli.parse_args()
    try:
        if args.command in ('run','preflight'):
            load_env(ROOT/'.env')
        if args.command=='run':
            output = run.execute(args.fingerprint)
        else:
            output = getattr(design,args.command)()
            if args.command=='preflight':
                output['local_credentials_configured'] = {key:bool(os.getenv(key,'').strip())
                                                          for key in ('OPENROUTER_API_KEY','WANDB_API_KEY')}
    except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
        message = str(exc)
        for key in ('OPENROUTER_API_KEY','WANDB_API_KEY'):
            if secret := os.getenv(key):
                message = message.replace(secret,'[REDACTED]')
        print(message,file=sys.stderr)
        return 1
    print(json.dumps(output,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
