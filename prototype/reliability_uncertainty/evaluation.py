"""Use the existing scorer and paired gates with the reliability role owners."""
from prototype.incident.engine import isolated
from prototype.uncertainty import evaluation as original
from .benchmark import SPECIALISTS

scorer = isolated(original, 'prototype.uncertainty._reliability_scoring')
scorer.SPECIALISTS = SPECIALISTS
assess = scorer.assess
compare = scorer.compare
QUALITY = scorer.QUALITY
REGRESSIONS = scorer.REGRESSIONS
