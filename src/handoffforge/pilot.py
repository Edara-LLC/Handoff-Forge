"""One bounded six-trial development pilot; reserve attempts before transport."""
from pathlib import Path

from .evidence import EVALUATION_VERSION, analyze_run, validate_dataset
from .protocol import fingerprint
from .runner import RunFailed, load_harness, run_incident
from .storage import write_json
from .tracing import utc_now

# Selected before results: known control, cross-role capacity arithmetic, abstention.
PILOT_CASES = ("M2-D03", "M2-D02", "M2-D10")
CALL_LIMIT = 24


class BoundedBackend:
    def __init__(self, backend, journal, persist):
        self.backend, self.journal, self.persist = backend, journal, persist

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def complete(self, role, messages, payload, **kwargs):
        if len(self.journal["attempts"]) >= CALL_LIMIT:
            raise RuntimeError("Pilot call limit reached")
        attempt = {"number": len(self.journal["attempts"]) + 1, "role": role,
                   "reserved_at": utc_now(), "status": "reserved"}
        self.journal["attempts"].append(attempt)
        self.persist()  # Crash after reserve consumes allowance; never retry blindly.
        try:
            reply = self.backend.complete(role, messages, payload, **kwargs)
            attempt["status"] = "response_returned"
            return reply
        except Exception:
            attempt["status"] = "failed"
            raise
        finally:
            attempt["ended_at"] = utc_now()
            self.persist()


def run_pilot(output, backend):
    """Exclusive lock, frozen inputs, no resume/retry and no model-based judges."""
    output = Path(output)
    cases, answers, annotations = validate_dataset()
    harness = load_harness()
    output.mkdir(parents=True, exist_ok=True)
    # Remains on disk even if interrupted. Existing journal never starts new calls.
    with (output / "pilot.lock").open("x", encoding="utf-8") as lock:
        lock.write("This pilot has started. Do not remove to retry.\n")
    journal = {"evaluation_version": EVALUATION_VERSION, "status": "running", "started_at": utc_now(),
               "case_order": list(PILOT_CASES) * 2, "repetitions": 2, "call_limit": CALL_LIMIT,
               "sampling_note": "Provider may remain nondeterministic; seed not requested. Sequential fresh contexts; no automatic retries.",
               "dataset_fingerprint": fingerprint(cases), "annotation_fingerprint": fingerprint(annotations),
               "answer_fingerprint": fingerprint(answers), "harness_fingerprint": fingerprint(harness),
               "model": backend.model, "configuration": backend.configuration, "attempts": [], "trials": []}
    persist = lambda: write_json(output / "pilot.json", journal)
    persist()
    write_json(output / "frozen-inputs.json", {"cases": cases, "answers": answers, "annotations": annotations, "harness": harness})
    bounded = BoundedBackend(backend, journal, persist)
    try:
        for index, cid in enumerate(journal["case_order"]):
            case = next(c for c in cases if c["id"] == cid)
            row = {"trial": index + 1, "repetition": index // len(PILOT_CASES) + 1, "case_id": cid}
            try:
                result = run_incident(case, bounded, output, harness)
                directory = result["output_dir"]
                row["status"] = "completed"
            except RunFailed as exc:
                directory = exc.run_dir
                row.update(status="failed", failure_category=exc.category)
            row["run_dir"] = directory
            journal["trials"].append(row)
            persist()
            analysis = analyze_run(directory, answers[cid], annotations["cases"][cid])
            write_json(output / f"analysis-trial-{index + 1}.json", analysis)
            print(f"Trial {index + 1}/6 {cid}: {row['status']}; reserved calls {len(journal['attempts'])}/{CALL_LIMIT}", flush=True)
        journal.update(status="completed", ended_at=utc_now())
        persist()
        return journal
    except Exception:
        journal.update(status="interrupted", ended_at=utc_now())
        persist()
        raise
