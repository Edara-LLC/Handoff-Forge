"""Prepare, preflight, or execute the destination-bound incident pilot."""
from pathlib import Path
import sys

# The repository also contains a root-level handoffforge.py launcher.
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))

from prototype.telemetry import cli as prior_cli
from . import engine, telemetry

commands = engine.isolated(prior_cli,'prototype.telemetry._incident_cli')
commands.experiment = engine
commands.outbox = telemetry.outbox
commands.sources = engine.sources
commands.TEST_RECEIPT = engine.RECEIPT

if __name__=='__main__':
    raise SystemExit(commands.main())
