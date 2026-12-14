"""Prepare, verify, or run the once-only Conflict Detection follow-up holdout."""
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
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('freeze-history')
    commands.add_parser('prepare')
    commands.add_parser('preflight')
    execution = commands.add_parser('run')
    execution.add_argument('--approve',required=True,choices=['APPROVE-CONFLICT-FOLLOWUP-HOLDOUT'])
    execution.add_argument('--fingerprint',required=True)
    args = parser.parse_args()
    try:
        if args.command in ('preflight','run'):
            load_env(ROOT/'.env')
        if args.command=='freeze-history':
            design.freeze_history()
            result = design.preservation()
        elif args.command=='run':
            result = runner.execute(args.fingerprint)
        else:
            result = getattr(design,args.command)()
            if args.command=='preflight':
                result['local_credentials_configured'] = {name:bool(os.getenv(name,'').strip())
                                                          for name in ('OPENROUTER_API_KEY','WANDB_API_KEY')}
                design.shared.require(all(result['local_credentials_configured'].values()),'Required local credentials missing')
    except (OSError,RuntimeError,TypeError,ValueError,KeyError) as error:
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
