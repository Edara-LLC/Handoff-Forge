"""V3 review format with visible original rejected proposals and structured mechanisms."""
from pathlib import Path
import json

from .evidence import read_json
from .reviews_v3 import render as render_v3
from .storage import write_json, write_text
from .proposer_v32 import VERSION, diagnose


def render(directory, frozen, evaluation, candidate=None, details=None, output=None):
    directory = Path(directory)
    output = Path(output) if output else directory
    draft = render_v3(directory, frozen, evaluation, candidate, details, output)
    call = read_json(directory / "proposal-call.json") if (directory / "proposal-call.json").exists() else None
    draft["proposal_interface_version"] = VERSION
    if call:
        draft["proposal_validation"] = diagnose(call.get("raw_content") or "", frozen["packet"], frozen["harness"])
        proposal = call.get("value")
        if isinstance(proposal, dict):
            draft["original_proposal_even_if_rejected"] = proposal
            procedure = proposal.get("procedure", {})
            extra = ("\n## Original coach proposal\n\nSelected role: " + str(proposal.get("target_role")) +
                     ".\n\nExact proposed instruction:\n\n> " + str(procedure.get("text")) +
                     "\n\nClaimed mechanism and prediction (unconfirmed):\n\n" +
                     json.dumps({k:proposal.get(k) for k in ("weakness", "gap", "information_handling", "observable_prediction", "transfer_argument")},ensure_ascii=False,indent=2) +
                     "\n\nDeterministic validation findings: " + json.dumps(draft["proposal_validation"],ensure_ascii=False) +
                     "\n\nNo human confirmation is recorded. No empirical improvement is established.\n")
            path = output / "HUMAN_REVIEW_SIMPLE.md"
            write_text(path, path.read_text(encoding="utf-8") + extra)
    write_json(output / "HUMAN_REVIEW_DRAFT.json", draft)
    return draft
