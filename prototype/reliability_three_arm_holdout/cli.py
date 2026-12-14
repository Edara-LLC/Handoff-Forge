"""Prepare or execute a separately approved independent three-arm holdout."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from handoffforge.environment import load_env
from . import design,runner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest='command',required=True)
    stages.add_parser('prepare')
    stages.add_parser('preflight')
    execute = stages.add_parser('run')
    execute.add_argument('--approve',required=True,choices=['APPROVE-RELIABILITY-THREE-ARM-HOLDOUT'])
    execute.add_argument('--fingerprint',required=True)
    args = parser.parse_args()
    try:
        if args.command in ('preflight','run'):
            load_env(ROOT/'.env')
        result = runner.execute(args.fingerprint) if args.command=='run' else getattr(design,args.command)()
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
