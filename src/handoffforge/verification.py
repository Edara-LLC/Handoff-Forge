"""One journaled smoke completion plus one four-call incident, without retries."""
import json
from pathlib import Path
import time
from uuid import uuid4

from .backends import ModelError
from .contracts import require
from .evaluation import score_saved_run, validate_answers
from .protocol import fingerprint
from .runner import PROJECT_ROOT, RunFailed, load_harness, run_incident
from .storage import write_json
from .tracing import token_usage, utc_now


def verify_live(backend, case, answers, *, harness=None, journal_path=None):
    require(getattr(backend, "is_model", False), "Live verification requires a model backend")
    harness = harness or load_harness()
    validate_answers([case], {case["id"]: answers[case["id"]]})
    journal_path = Path(journal_path) if journal_path else PROJECT_ROOT / "runs/live-verification.json"
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    identity = fingerprint({"model": backend.model, "provider": backend.configuration,
                            "case": case, "harness": harness, "answer_fingerprint": fingerprint(answers[case["id"]])})
    lock_path = journal_path.with_suffix(journal_path.suffix + ".lock")
    try:
        lock = lock_path.open("x", encoding="utf-8")
    except FileExistsError:
        raise RuntimeError("Verification lock exists; inspect the saved journal before any further inference") from None
    try:
        lock.close()
        if journal_path.exists():
            saved = json.loads(journal_path.read_text(encoding="utf-8"))
            require(saved["configuration_fingerprint"] == identity, "Verification configuration changed; existing journal was preserved")
            if saved["status"] == "completed":
                return saved  # A rerun is read-only; never repeats the five calls.
            raise RuntimeError("Prior verification is failed or incomplete; no automatic inference retry is allowed")
        saved = {"verification_id": uuid4().hex, "configuration_fingerprint": identity,
                 "model": backend.model, "status": "started", "started_at": utc_now(),
                 "completion_call_limit": 5, "reserved_completion_calls": 0,
                 "smoke": {"status": "not_started"}, "incident": {"status": "not_started"}}
        write_json(journal_path, saved)
        try:
            models = backend.list_models()
            saved["catalogue"] = {"checked_at": utc_now(), "selected_model_available": backend.model in models}
            write_json(journal_path, saved)
            require(backend.model in models, "Selected model is absent from the configured account catalogue")
            messages = [{"role": "system", "content": "Return one JSON object and no other text."},
                        {"role": "user", "content": 'Return exactly {"ok": true}.'}]
            saved["reserved_completion_calls"] = 1
            saved["smoke"] = {"status": "attempted", "messages": messages, "started_at": utc_now()}
            saved["smoke"]["max_tokens"] = min(backend.max_tokens or 1024, 1024)
            write_json(journal_path, saved)  # Reserve BEFORE making a possibly billable request.
            started = time.perf_counter()
            original_limit = backend.max_tokens
            try:
                backend.max_tokens = min(original_limit or 1024, 1024)
                reply = backend.complete("smoke", messages, {})
                saved["smoke"].update(attempt=reply.attempt, output=reply.value,
                                       token_usage=token_usage(reply.usage))
                require(reply.value == {"ok": True} and type(reply.value["ok"]) is bool, "Smoke output did not match the requested JSON")
                saved["smoke"]["status"] = "completed"
            except ModelError as exc:
                saved["smoke"].update(status="failed", attempt=exc.attempt, failure_category=exc.category)
                raise
            except ValueError:
                saved["smoke"].update(status="failed", failure_category="validation")
                raise
            finally:
                backend.max_tokens = original_limit
                saved["smoke"].update(ended_at=utc_now(), seconds=round(time.perf_counter() - started, 6))
                write_json(journal_path, saved)
            # Reserve all four slots before dispatch. Never replace failed calls.
            saved["reserved_completion_calls"] = 5
            saved["incident"]["status"] = "attempted"
            write_json(journal_path, saved)
            result = run_incident(case, backend, journal_path.parent / "live-incidents", harness)
            saved["incident"] = {"status": "completed", "run_dir": result["output_dir"], "run_id": result["run_id"],
                                 "accounting": result["accounting"]}
            write_json(journal_path, saved)  # A later scoring/export error must never repeat inference.
            score = score_saved_run(result["output_dir"], answers)
            saved.update(status="completed", ended_at=utc_now(), score_file=score["score_file"],
                         diagnosis_correct=score["rows"][0]["scores"]["root_cause_correct"],
                         agent_lens={"status": "not_attempted", "reason": "Optional exporter is not installed or implemented"})
            write_json(journal_path, saved)
            return saved
        except Exception as exc:
            if isinstance(exc, RunFailed):
                saved["incident"] = {"status": "failed", "run_dir": exc.run_dir, "failure_category": exc.category}
            saved.update(status="failed", error_type=type(exc).__name__, error=str(exc), ended_at=utc_now())
            write_json(journal_path, saved)
            raise
    finally:
        lock_path.unlink(missing_ok=True)
