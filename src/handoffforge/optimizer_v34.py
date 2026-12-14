"""Thin isolated binding of the unchanged controller; no global patch of V3.3."""
import importlib.util
import sys
from pathlib import Path

from .communication_cycle import sha
from .contracts import require
from .evidence import read_json
from .protocol import fingerprint
from .proposer_v34 import VERSION, INSTRUCTION, annotate_anchors, compile_proposal, schema
from .reviews_v34 import render

_name = "handoffforge._optimizer_v34_runtime"
_spec = importlib.util.spec_from_file_location(_name, Path(__file__).with_name("optimizer_v33.py"))
controller = importlib.util.module_from_spec(_spec)
sys.modules[_name] = controller
_spec.loader.exec_module(controller)
_prior_sources = controller.sources
_prior_feedback = controller.build_feedback


def sources():
    result = _prior_sources()
    path = controller.PROJECT_ROOT / "semantic_optimizer_v34.py"
    result[str(path.resolve())] = sha(path)
    return result


def protect_consumed_v33():
    root = controller.PROJECT_ROOT
    directory = root / "runs/milestone5/proposer-v33-20261203"
    frozen = read_json(directory / "frozen.json")
    manifest = read_json(directory / "manifest.json")
    require(fingerprint(frozen) == manifest["frozen_fingerprint"], "Consumed V3.3 freeze changed")
    for field in ("source_hashes", "protected_files"):
        for name, digest in frozen[field].items():
            require(Path(name).is_file() and sha(name) == digest, "Consumed V3.3 referenced bytes changed")
    for mapping in (manifest["prepared_assets"], read_json(directory / "proposal-seal.json")):
        for name, digest in mapping.items():
            path = (directory / name).resolve()
            require(path.is_relative_to(directory.resolve()) and sha(path) == digest, "Consumed V3.3 sealed artifact changed")
    journal = read_json(directory / "experiment.json")
    require(len(journal["attempts"]) == 1 and journal["phase_a"] == "stopped" and journal["phase_b"] == "not_started"
            and not journal["trials"] and (directory / "phase-a.lock").is_file()
            and not (directory / "candidate.json").exists() and read_json(directory / "selection.json")["selected"] == "V1",
            "Consumed V3.3 state changed")
    paths = list(directory.rglob("*")) + list((root / "review/proposer-v33-phase-a-20261203").rglob("*"))
    return {str(path.resolve()): sha(path) for path in paths if path.is_file()}


def build_feedback(config, harness):
    packet, audit, records, issues, protected, parent = _prior_feedback(config, harness)
    packet = annotate_anchors(packet, byte_cap=config["feedback"]["byte_cap"])
    from .feedback_v3 import serialize_packet
    audit["anchor_interface"] = {"source": "existing bounded spans only", "new_paths_inferred": 0,
                                 "packet_bytes": len(serialize_packet(packet).encode("utf-8"))}
    audit["packet_bytes"] = audit["anchor_interface"]["packet_bytes"]
    protected.update(protect_consumed_v33())
    return packet, audit, records, issues, protected, parent


controller.VERSION = VERSION
controller.INSTRUCTION = INSTRUCTION
controller.schema = schema
controller.compile_proposal = compile_proposal
controller.render = render
controller.WORK = controller.PROJECT_ROOT / "review/recovery-v34-20261203"
controller.TEST_RECEIPT = controller.WORK / "tests.json"
controller.DEFAULT_CONFIG = controller.PROJECT_ROOT / "configs/proposer-v34.json"
controller.sources = sources
controller.build_feedback = build_feedback


def __getattr__(name):
    return getattr(controller, name)
