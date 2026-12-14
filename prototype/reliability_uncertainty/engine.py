"""Bind a new reliability freeze without editing the earlier financial experiment."""
from pathlib import Path

from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.uncertainty import benchmark, cli, coach, engine as original, evaluation

controller = isolated(original, 'prototype.reliability_uncertainty._baseline_engine')
controller.PACKAGE = Path(__file__).resolve().parent
controller.REVIEW = shared.ROOT/'review/reliability-uncertainty-baseline-20261212'
controller.RECEIPT = controller.REVIEW/'OFFLINE_TEST_RECEIPT.json'
controller.PREFIX = 'reliability-uncertainty-baseline-'
controller.EXPERIMENT = shared.ROOT_RUNS/(controller.PREFIX+'20261212')
task_sources = controller.sources


def sources():
    shared_modules = (original, benchmark, evaluation, coach, cli)
    reused = [Path(module.__file__) for module in shared_modules]
    reused.append(original.PACKAGE/'tests'/'test_uncertainty.py')
    return {**task_sources(), **{path.relative_to(shared.ROOT).as_posix(): shared.sha(path) for path in reused}}


controller.sources = controller.adapter.sources = controller.runtime.sources = sources
prepare, preflight, execute = controller.prepare, controller.preflight, controller.execute
REVIEW, RECEIPT, EXPERIMENT = controller.REVIEW, controller.RECEIPT, controller.EXPERIMENT
