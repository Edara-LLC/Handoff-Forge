"""Use the existing review format, with the compact original proposal and flags."""
import json
from pathlib import Path
from .evidence import read_json
from .reviews_v3 import render as base_render
from .proposer_v34 import VERSION, diagnose
from .storage import write_json, write_text


def render(directory, frozen, evaluation, candidate=None, details=None, output=None):
    directory = Path(directory)
    output = Path(output) if output else directory
    draft = base_render(directory, frozen, evaluation, candidate, details, output)
    call = read_json(directory / "proposal-call.json") if (directory / "proposal-call.json").exists() else None
    draft["proposal_interface_version"] = VERSION
    if call:
        draft["proposal_validation"] = diagnose(call.get("raw_content") or "", frozen["packet"], frozen["harness"])
        draft["original_proposal_even_if_rejected"] = call.get("value")
        path = output / "HUMAN_REVIEW_SIMPLE.md"
        write_text(path, path.read_text(encoding="utf-8") + "\n## Original compact coach response\n\n" +
                   json.dumps(call.get("value"), ensure_ascii=False, indent=2) + "\n\nValidation and advisory flags:\n\n" +
                   json.dumps(draft["proposal_validation"], ensure_ascii=False, indent=2) + "\n")
    draft["pretrial_review_requirements"] = {
        "availability": "Check material dependencies; selecting real anchors is not proof that none were omitted.",
        "remedy_and_novelty": "Check the same observed weakness, a new outgoing information-handling operation and the complete existing instruction.",
        "transfer": "Boolean-like placeholders are flagged, not accepted as evidence of transfer. Require the same operation outside the incident domain.",
        "measurement_fit": "Require actual fit to unchanged criteria, not just a compatible selector. Unknowns block approval.",
        "comparison_context": "Support provenance remains selected_parent or comparison. Comparison-only observations are not proof of a V1 defect."}
    path = output / "HUMAN_REVIEW_SIMPLE.md"
    write_text(path, path.read_text(encoding="utf-8") + "\n## Independent review required\n\n" +
               "\n".join("- " + key + ": " + value for key, value in draft["pretrial_review_requirements"].items()) +
               "\n\nNo human approval or empirical improvement is recorded. Zero trials means not executed.\n")
    write_json(output / "HUMAN_REVIEW_DRAFT.json", draft)
    return draft
