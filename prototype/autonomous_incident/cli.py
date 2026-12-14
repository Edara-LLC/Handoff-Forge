"""Run the frozen ten-cycle experiment with the existing OpenRouter and Forge CLI."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from prototype.incident import engine as helpers
from prototype.openrouter_incident import cli as original
from . import engine

commands = helpers.isolated(original,'prototype.openrouter_incident._autonomous_assessment_cli')
commands.engine = engine
commands.telemetry.engine = engine
commands.commands.experiment = engine
commands.commands.sources = engine.sources
commands.commands.checked_test_receipt = engine.test_receipt


if __name__=='__main__':
    raise SystemExit(commands.main())
