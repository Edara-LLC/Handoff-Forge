"""Deterministic plumbing demo and a real Chat Completions HTTP adapter."""
from dataclasses import dataclass, field
import json
import os
import time
from urllib import error, request
from urllib.parse import urlsplit

from .tracing import json_safe, utc_now


@dataclass
class Reply:
    value: dict
    usage: dict = field(default_factory=dict)
    response_id: str | None = None
    attempt: dict = field(default_factory=dict)


class ModelError(RuntimeError):
    def __init__(self, message, *, category="provider", attempt=None):
        super().__init__(message)
        self.category = category
        self.attempt = attempt or {}


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def json_response_format(role, schema=None):
    if schema is None:
        return {"type": "json_object"}
    return {"type": "json_schema", "json_schema": {"name": "handoffforge_" + role, "strict": True, "schema": schema}}


class LiveBackend:
    name = "live"
    is_model = True
    supports_schema = True

    def __init__(self, model=None, base_url=None, timeout=90, *, api_key=None, project=None, max_tokens=None,
                 temperature=None, top_p=None):
        self.model = model or os.environ.get("MODEL_NAME")
        self.base_url = (base_url or os.environ.get("MODEL_API_BASE", "https://api.openai.com/v1")).rstrip("/")
        parsed = urlsplit(self.base_url)
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("MODEL_API_BASE must not contain credentials, a query, or a fragment")
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise ValueError("MODEL_API_BASE requires HTTPS, except on localhost")
        self.key = api_key or os.environ.get("MODEL_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not self.model:
            raise ValueError("Set MODEL_NAME or pass --model for live mode")
        if not self.key and not local:
            raise ValueError("Set MODEL_API_KEY (or OPENAI_API_KEY) for live mode")
        self.timeout = timeout
        self.project = project
        self.max_tokens = max_tokens
        self.generation = {key: value for key, value in {"temperature": temperature, "top_p": top_p}.items() if value is not None}
        if temperature is not None and (type(temperature) not in (int, float) or not 0 <= temperature <= 2):
            raise ValueError("temperature must be between 0 and 2")
        if top_p is not None and (type(top_p) not in (int, float) or not 0 < top_p <= 1):
            raise ValueError("top_p must be greater than 0 and at most 1")
        self.configuration = {"base_url": self.base_url, "project": project,
                              "timeout": timeout, "max_tokens": max_tokens}
        self.configuration.update(self.generation)

    def list_models(self):
        """Read the catalogue once; no completion and no automatic retries."""
        headers = {"Authorization": "Bearer " + self.key} if self.key else {}
        if self.project:
            headers["OpenAI-Project"] = self.project
        req = request.Request(self.base_url + "/models", headers=headers)
        try:
            with request.build_opener(NoRedirect).open(req, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))["data"]
            if not isinstance(data, list) or not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in data):
                raise ValueError("Invalid catalogue")
            return [item["id"] for item in data]
        except error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise ModelError(f"Model catalogue failed with HTTP {status}") from None
        except (error.URLError, TimeoutError, OSError):
            raise ModelError("Model catalogue unavailable; check endpoint connectivity") from None
        except (ValueError, UnicodeError, KeyError, TypeError):
            raise ModelError("Invalid model catalogue response", category="parsing") from None

    def complete(self, role, messages, payload, *, response_schema=None):
        params = {"model": self.model, "messages": messages, "response_format": json_response_format(role, response_schema)}
        params.update(self.generation)
        if self.max_tokens is not None:
            params["max_tokens"] = self.max_tokens
        body = json.dumps(params).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        if self.project:
            headers["OpenAI-Project"] = self.project
        req = request.Request(self.base_url + "/chat/completions", data=body, headers=headers)
        started = time.perf_counter()
        attempt = {"started_at": utc_now(), "requested_model": self.model, "response_received": False,
                   "http_status": None, "response_id": None, "response_model": None,
                   "finish_reason": None, "raw_content": None, "usage": None}

        def finish():
            attempt.update(ended_at=utc_now(), seconds=round(time.perf_counter() - started, 6))
            return json_safe(attempt)

        def fail(message, category="provider"):
            raise ModelError(message, category=category, attempt=finish()) from None

        def redact(value):
            if isinstance(value, str):
                return value.replace(self.key, "[REDACTED]") if self.key else value
            if isinstance(value, dict):
                return {key: redact(item) for key, item in value.items()}
            if isinstance(value, list):
                return [redact(item) for item in value]
            return value

        try:
            with request.build_opener(NoRedirect).open(req, timeout=self.timeout) as response:
                attempt["http_status"] = getattr(response, "status", 200)
                attempt["response_received"] = True
                raw_response = response.read().decode("utf-8")
        except error.HTTPError as exc:
            status = exc.code
            exc.close()
            attempt["http_status"] = status
            fail(f"Model request failed with HTTP {status}; check provider configuration/quota")
        except (error.URLError, TimeoutError, OSError) as exc:
            fail(f"Model request failed ({type(exc).__name__}); check endpoint connectivity")
        except UnicodeError:
            fail("Provider returned invalid UTF-8", "parsing")
        try:
            envelope = json.loads(raw_response)
        except ValueError:
            attempt["raw_response"] = redact(raw_response)
            fail("Provider returned an invalid JSON response", "parsing")
        try:
            if not isinstance(envelope, dict):
                raise ValueError("response is not an object")
            attempt.update(response_id=redact(envelope.get("id")), response_model=redact(envelope.get("model")),
                           usage=redact(envelope.get("usage")))
            choice = envelope["choices"][0]
            if not isinstance(choice, dict):
                raise ValueError("choice is not an object")
            message = choice.get("message")
            attempt["finish_reason"] = choice.get("finish_reason")
            attempt["raw_content"] = redact(message.get("content")) if isinstance(message, dict) else None
            if choice.get("finish_reason") != "stop":
                fail("Model response did not finish normally; no diagnosis accepted", "parsing")
            value = json.loads(choice["message"]["content"])
            if not isinstance(value, dict):
                raise ValueError("response is not an object")
            usage = attempt["usage"] if isinstance(attempt["usage"], dict) else {}
            return Reply(redact(value), usage, attempt["response_id"], finish())
        except (KeyError, IndexError, TypeError, ValueError):
            fail("Provider did not return a valid JSON object in a Chat Completions response", "parsing")


class CoreWeaveBackend(LiveBackend):
    name = "coreweave"

    def __init__(self, model=None, base_url=None, project=None, *, temperature=None, top_p=None):
        key = os.environ.get("WANDB_API_KEY")
        model = model or os.environ.get("COREWEAVE_MODEL")
        project = project or os.environ.get("COREWEAVE_PROJECT") or None
        if not key:
            raise ValueError("Set WANDB_API_KEY in the project .env or terminal for CoreWeave inference")
        if not model:
            raise ValueError("Set COREWEAVE_MODEL or pass --model with your CoreWeave model ID")
        if project and (len(project.split("/")) != 2 or not all(part.strip() for part in project.split("/"))):
            raise ValueError("COREWEAVE_PROJECT must be entity/project, or blank for the provider default")
        tokens = int(os.environ.get("COREWEAVE_MAX_TOKENS", "4096"))
        if tokens < 1:
            raise ValueError("COREWEAVE_MAX_TOKENS must be a positive integer")
        super().__init__(model, base_url or os.environ.get("COREWEAVE_API_BASE", "https://api.inference.wandb.ai/v1"),
                         timeout=180, api_key=key, project=project, max_tokens=tokens,
                         temperature=temperature, top_p=top_p)


class DemoBackend:
    """Rule-based demonstration. Never presented as measured LLM performance."""
    name = "demo"
    model = "deterministic-rules-v1"
    is_model = False

    def complete(self, role, messages, payload):
        if role == "coordinator":
            return Reply(self.coordinate(payload["reports"]))
        observations = payload["observations"]
        findings = [{"summary": item.get("message", f"{item.get('metric')} = {item.get('value')} {item.get('unit', '')}"),
                     "evidence_ids": [item["id"]]} for item in observations]
        hypotheses = []

        def propose(cause, certainty, observation, rationale):
            hypotheses.append({"root_cause": cause, "confidence": certainty,
                               "evidence_ids": [observation["id"]], "rationale": rationale})

        for item in observations:
            message = item.get("message", "").lower()
            if role == "logs":
                if "connection pool" in message and ("exhaust" in message or "timed out" in message):
                    propose("connection_pool_exhaustion", .84, item, "Application cannot obtain database connections.")
                if "missing required" in message or "invalid configuration" in message:
                    propose("deployment_regression", .86, item, "Application reports a configuration failure.")
                if "slow query" in message:
                    propose("slow_query", .80, item, "Application logs identify an expensive query.")
                if "upstream" in message and ("timeout" in message or "timed out" in message):
                    propose("upstream_dependency", .90, item, "Requests to an upstream dependency time out.")
                if "out of memory" in message or "oomkilled" in message:
                    propose("resource_exhaustion", .91, item, "The service exceeded its available memory.")
            elif role == "deployment":
                if "removed required" in message:
                    propose("deployment_regression", .94, item, "Deployment removed required configuration.")
                if "rollback" in message and "recovered" in message:
                    propose("deployment_regression", .97, item, "Recovery following rollback supports a deployment regression.")
            elif role == "database":
                metric, value = item["metric"], item["value"]
                if metric == "connection_pool_utilization" and item.get("unit") == "ratio" and value >= .95:
                    propose("connection_pool_exhaustion", .95, item, "At least 95% of the database connection pool is occupied.")
                if metric == "slow_query_p95_ms" and item.get("unit") == "ms" and value >= 2000:
                    propose("slow_query", .94, item, "Database query latency exceeds two seconds.")
                if metric == "cpu_utilization" and item.get("unit") == "percent" and value >= 95:
                    propose("resource_exhaustion", .88, item, "Database CPU is saturated.")
        return Reply({"agent": role, "findings": findings, "hypotheses": hypotheses,
                      "recommended_checks": ["Correlate these observations with the incident timeline."]})

    @staticmethod
    def coordinate(reports):
        groups = {}
        for report in reports:
            for hypothesis in report["hypotheses"]:
                if hypothesis["root_cause"] != "insufficient_evidence":
                    groups.setdefault(hypothesis["root_cause"], []).append((report["agent"], hypothesis))
        if not groups:
            return {"root_cause": "insufficient_evidence", "confidence": .2,
                    "summary": "The specialist reports do not establish a root cause.", "evidence_ids": [],
                    "recommended_actions": ["Collect request traces and time-aligned service metrics."],
                    "uncertainty": ["Available observations do not distinguish the competing causes."]}
        ranked = sorted(groups.items(), key=lambda group: max(h["confidence"] for _, h in group[1]), reverse=True)
        cause, hypotheses = ranked[0]
        best = max(hypotheses, key=lambda item: item[1]["confidence"])[1]
        if len(ranked) > 1 and best["confidence"] - max(h["confidence"] for _, h in ranked[1][1]) < .05:
            return {"root_cause": "insufficient_evidence", "confidence": .3,
                    "summary": "Specialists support competing explanations with similar confidence.",
                    "evidence_ids": list(dict.fromkeys(e for _, hs in ranked for _, h in hs for e in h["evidence_ids"])),
                    "recommended_actions": ["Collect evidence that distinguishes the competing hypotheses."],
                    "uncertainty": ["There is no clearly supported leading cause."]}
        actions = {
            "connection_pool_exhaustion": "Inspect connection leaks and long-held transactions before resizing the pool.",
            "deployment_regression": "Review the implicated configuration change and prepare a rollback for operator review.",
            "slow_query": "Inspect query plans, missing indexes, and blocking transactions.",
            "upstream_dependency": "Check the dependency's health and review timeout and circuit breaker settings.",
            "resource_exhaustion": "Inspect resource limits and utilization; prepare a capacity or workload adjustment.",
        }
        return {"root_cause": cause, "confidence": min(.99, best["confidence"] + .02 * (len({r for r, _ in hypotheses}) - 1)),
                "summary": best["rationale"],
                "evidence_ids": list(dict.fromkeys(e for _, h in hypotheses for e in h["evidence_ids"])),
                "recommended_actions": [actions[cause]],
                "uncertainty": ["This is a rule-based demonstration; validate causality with further investigation."]}
