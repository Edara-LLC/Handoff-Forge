"""Reuse saved-record projection with the experience-aware freeze verifier."""
from importlib.util import module_from_spec, spec_from_file_location

from prototype import forge as original
from .experiment import runtime

spec = spec_from_file_location('prototype._experience_forge', original.__file__)
adapter = module_from_spec(spec)
spec.loader.exec_module(adapter)
adapter.e = runtime
projection = adapter.projection
export = adapter.export
