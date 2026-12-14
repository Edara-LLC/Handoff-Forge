"""Attach gateway and billing provenance to the existing Agent Lens records."""
from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident import engine as helpers
from prototype.incident_reference import telemetry as reference


def inference_event(attempt):
    shared.require(attempt["api_gateway"] == openrouter.GATEWAY
                   and attempt["underlying_provider"] == openrouter.PROVIDER,
                   "Only a verified CoreWeave route can be published by this exporter")
    return {"type": "inference_gateway", "api_gateway": attempt["api_gateway"],
            "underlying_provider": attempt["underlying_provider"], "endpoint": attempt["endpoint"],
            "route_requested": attempt["route_requested"], "provider_response_id": attempt["response_id"],
            "actual_cost_usd": attempt["actual_cost_usd"]}


def isolated_outbox(project):
    result = helpers.isolated(reference.outbox, "prototype.telemetry._openrouter_outbox")
    result.process = reference.outbox.process
    result.sealed_groups = project
    return result
