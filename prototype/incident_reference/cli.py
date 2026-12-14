"""Prepare and preflight the combined pilot, or follow its separate progress stream."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))

from prototype.incident import engine as helpers
from prototype.telemetry import cli as inherited
from . import engine, persistence, telemetry

commands = helpers.isolated(inherited,'prototype.telemetry._incident_reference_cli')
commands.experiment,commands.outbox = engine,telemetry.outbox
commands.sources,commands.TEST_RECEIPT = engine.sources,engine.RECEIPT


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0]=='progress':
        parser = argparse.ArgumentParser(prog='progress')
        parser.add_argument('--experiment',type=Path,required=True)
        opts = parser.parse_args(args[1:])
        print(json.dumps(persistence.progress(engine.runtime.folder(opts.experiment)),indent=2))
        return 0
    return commands.main(args)


if __name__=='__main__':
    raise SystemExit(main())
