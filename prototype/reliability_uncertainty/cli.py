"""Prepare or preflight the separate reliability baseline."""
from prototype.uncertainty import cli as original
from prototype.incident.engine import isolated
from . import engine

commands = isolated(original, 'prototype.uncertainty._reliability_cli')
commands.engine = engine

if __name__ == '__main__':
    raise SystemExit(commands.main())
