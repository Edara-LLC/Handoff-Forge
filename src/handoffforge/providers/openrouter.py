"""OpenRouter Chat Completions with one pinned CoreWeave route."""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
import time
from urllib import error, request

from handoffforge.backends import LiveBackend, ModelError, NoRedirect, Reply, json_response_format
from handoffforge.tracing import token_usage, utc_now

BASE_URL = "https://openrouter.ai/api/v1"
ENDPOINT = BASE_URL + "/chat/completions"
MODEL = "meta-llama/llama-3.3-70b-instruct"
GATEWAY = "OpenRouter"
PROVIDER = "CoreWeave"
ROUTE = "coreweave/fp16"
PRICE_PER_MILLION = 0.71
RATE = Decimal(str(PRICE_PER_MILLION)) / 1_000_000
CHAT_TEMPLATE_ALLOWANCE = 1024


def routing():
    return {"only": [ROUTE], "allow_fallbacks": False, "require_parameters": True,
            "max_price": {"prompt": PRICE_PER_MILLION, "completion": PRICE_PER_MILLION, "request": 0}}


def dollar_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("OpenRouter USD cost or price is missing or invalid")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("OpenRouter USD cost or price is invalid") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("OpenRouter USD cost or price is invalid")
    return amount


def request_body(role, messages, schema, settings):
    return json.dumps({"model": MODEL, "messages": messages,
                       "response_format": json_response_format(role, schema),
                       "temperature": settings["temperature"], "top_p": settings["top_p"],
                       "max_tokens": settings["max_tokens"], "provider": routing()}).encode("utf-8")


def reservation(size, max_tokens):
    # The parent controller uses the same one-token-per-byte allowance, plus
    # headroom for the provider's chat template. Routing also caps unit prices.
    return RATE * (size + CHAT_TEMPLATE_ALLOWANCE + max_tokens)


def get_catalog_route():
    req = request.Request(BASE_URL + f"/models/{MODEL}/endpoints")
    try:
        with request.build_opener(NoRedirect).open(req, timeout=20) as response:
            return validate_catalog(json.load(response))
    except error.HTTPError as exc:
        status = exc.code
        exc.close()
        raise ModelError(f"OpenRouter model endpoint catalog returned HTTP {status}") from None
    except (OSError, TypeError, ValueError, KeyError, UnicodeError):
        raise ModelError("OpenRouter catalog could not verify the pinned route, pricing and structured outputs") from None


def validate_catalog(document):
    route, = [entry for entry in document["data"]["endpoints"] if entry.get("tag") == ROUTE]
    if (route["provider_name"] != PROVIDER or route["model_id"] != MODEL or route["status"] != 0
        or not {"structured_outputs", "response_format", "max_tokens", "temperature", "top_p"}
        .issubset(route["supported_parameters"])):
        raise ValueError("The pinned CoreWeave endpoint does not advertise the required settings")
    pricing = route["pricing"]
    rates = {key: dollar_value(pricing[key]) for key in ("prompt", "completion")}
    cache = {key: dollar_value(pricing.get(key, 0)) for key in ("input_cache_read", "input_cache_write")}
    if any(rate > RATE for rate in (*rates.values(), *cache.values())) or dollar_value(pricing.get("request", 0)):
        raise ValueError("The pinned CoreWeave endpoint exceeds the approved rate")
    return {"tag": ROUTE, "provider": PROVIDER, "model": MODEL,
            "pricing_usd_per_token": {key: format(rate, "f") for key, rate in {**rates, **cache}.items()},
            "context_length": route["context_length"], "max_completion_tokens": route["max_completion_tokens"]}


def unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return value


class OpenRouterBackend(LiveBackend):
    name = "openrouter"

    def __init__(self, *, max_tokens, temperature, top_p, timeout, max_request_bytes, max_cost_usd, wire_sha256=None):
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key or not key.strip():
            raise ValueError("Set OPENROUTER_API_KEY in the local environment or .env")
        if type(max_tokens) is not int or max_tokens < 1 or type(max_request_bytes) is not int or max_request_bytes < 1:
            raise ValueError("OpenRouter requires positive output and request limits")
        super().__init__(MODEL, BASE_URL, timeout=timeout, api_key=key, max_tokens=max_tokens,
                         temperature=temperature, top_p=top_p)
        self.cost_cap = dollar_value(max_cost_usd)
        self.max_request_bytes = max_request_bytes
        self.wire_sha256 = wire_sha256
        self.configuration.update(api_gateway=GATEWAY, underlying_provider=PROVIDER, routing=routing(),
                                  max_request_bytes=max_request_bytes, max_cost_usd=format(self.cost_cap, "f"))

    def complete(self, role, messages, payload, *, response_schema=None):
        body = request_body(role, messages, response_schema, self.configuration)
        reserved = reservation(len(body), self.max_tokens)
        if self.wire_sha256 and sha256(body).hexdigest() != self.wire_sha256:
            raise ModelError("OpenRouter request differs from the authorized wire body")
        if len(body) > self.max_request_bytes or reserved > self.cost_cap or self.key.encode() in body:
            raise ModelError("OpenRouter request exceeded the byte or cost limit, or contained a credential")

        started = time.perf_counter()
        attempt = {"started_at": utc_now(), "api_gateway": GATEWAY, "underlying_provider": None,
                   "endpoint": ENDPOINT, "route_requested": ROUTE, "requested_model": MODEL,
                   "wire_request": json.loads(body), "request_bytes": len(body), "response_received": False,
                   "reserved_cost_usd": format(reserved, "f"), "http_status": None, "response_id": None,
                   "response_model": None, "finish_reason": None, "raw_content": None, "usage": None,
                   "actual_cost_usd": None}

        def finish():
            return {**attempt, "ended_at": utc_now(), "seconds": round(time.perf_counter() - started, 6)}

        def fail(message, category="provider"):
            raise ModelError(message, category=category, attempt=finish()) from None

        req = request.Request(ENDPOINT, data=body, headers={"Content-Type": "application/json",
                              "Authorization": "Bearer " + self.key})
        try:
            with request.build_opener(NoRedirect).open(req, timeout=self.timeout) as response:
                attempt.update(http_status=response.status, response_received=True)
                raw = response.read().decode("utf-8")
        except error.HTTPError as exc:
            status = exc.code
            exc.close()
            attempt["http_status"] = status
            fail(f"OpenRouter request failed with HTTP {status}")
        except (OSError, UnicodeError, ValueError):
            fail("OpenRouter connection or response encoding failed")

        if self.key in raw:
            fail("OpenRouter response contained a credential")
        try:
            envelope = json.loads(raw, object_pairs_hook=unique_object)
            attempt.update(response_id=envelope.get("id"), response_model=envelope.get("model"),
                           underlying_provider=envelope.get("provider"), usage=envelope.get("usage"))
        except (AttributeError, TypeError, ValueError):
            fail("OpenRouter returned an invalid Chat Completions envelope", "parsing")

        usage = attempt["usage"]
        normalized = token_usage(usage)
        if isinstance(usage, dict):
            try:
                cost = dollar_value(usage.get("cost"))
                attempt["actual_cost_usd"] = format(cost, "f")
            except ValueError:
                fail("OpenRouter did not report a valid request cost")
        else:
            fail("OpenRouter did not report usage or cost")
        if (not normalized["complete"] or normalized["total_derived"]
            or normalized["total_tokens"] != normalized["input_tokens"] + normalized["output_tokens"]
            or normalized["output_tokens"] > self.max_tokens
            or normalized["input_tokens"] > len(body) + CHAT_TEMPLATE_ALLOWANCE
            or usage.get("is_byok") is True or cost > reserved):
            fail("OpenRouter usage or cost exceeded or did not reconcile with the request reservation")

        if (attempt["underlying_provider"] != PROVIDER or attempt["response_model"] != MODEL
            or not isinstance(attempt["response_id"], str) or not attempt["response_id"].startswith("gen-")):
            fail("OpenRouter response did not verify the pinned CoreWeave provider and model")
        try:
            choice, = envelope["choices"]
            attempt.update(finish_reason=choice["finish_reason"], raw_content=choice["message"]["content"])
            if attempt["finish_reason"] != "stop" or choice["message"].get("refusal"):
                fail("OpenRouter response did not finish normally", "parsing")
            value = json.loads(attempt["raw_content"], object_pairs_hook=unique_object)
            if not isinstance(value, dict):
                raise ValueError("Expected a JSON object")
        except (KeyError, TypeError, ValueError):
            fail("OpenRouter did not return a valid JSON object", "parsing")
        return Reply(value, usage, attempt["response_id"], finish())
