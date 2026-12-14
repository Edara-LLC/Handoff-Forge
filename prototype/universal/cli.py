"""Prepare, preflight or execute the isolated universal-coach incident run."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))

from prototype.incident import engine as helpers
from prototype.incident_reference import cli as progress_cli, telemetry as reference_telemetry
from prototype.telemetry import cli as inherited
from . import engine, experience

telemetry = helpers.isolated(reference_telemetry,'prototype.incident_reference._universal_telemetry')
telemetry.engine,telemetry.experience = engine,experience
commands = helpers.isolated(inherited,'prototype.telemetry._universal_cli')
commands.experiment,commands.outbox = engine,telemetry.outbox
commands.sources,commands.TEST_RECEIPT = engine.sources,engine.RECEIPT


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    return progress_cli.main(args) if args and args[0]=='progress' else commands.main(args)


if __name__=='__main__':
    raise SystemExit(main())
