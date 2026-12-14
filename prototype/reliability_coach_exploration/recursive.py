"""Use the same recovery runner with the revised prompt and its own diagnostic gate."""
from types import SimpleNamespace

from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.reliability_coach_edits import recursive as previous
from . import diagnostic

EXPERIMENT = shared.ROOT_RUNS/'reliability-uncertainty-recursive-fault-exploration-20261213'
runner = isolated(previous,'prototype.reliability_coach_edits._exploration_recursive')
interface = SimpleNamespace(COACH=diagnostic.COACH,SCHEMA=previous.interface.SCHEMA,
                            resolve=previous.interface.resolve,compile_edit=previous.interface.compile_edit,
                            coach_packet=previous.interface.coach_packet,difference=previous.interface.difference)
runner.EXPERIMENT,runner.diagnostic,runner.interface = EXPERIMENT,diagnostic,interface

engine = runner.engine
engine.coach.COACH = diagnostic.COACH
engine.runtime.b.COACH = diagnostic.COACH
engine.sources = engine.controller.sources = engine.adapter.sources = engine.runtime.sources = diagnostic.sources
engine.controller.test_receipt = engine.adapter.test_receipt = diagnostic.design.test_receipt
prepare,preflight,execute = runner.prepare,runner.preflight,runner.execute
