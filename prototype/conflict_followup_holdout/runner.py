"""Bind the shared once-only runner to the original conflict benchmark."""
from types import SimpleNamespace

from handoffforge.providers import openrouter
from prototype.coordinator_prompt.run import backend_for
from prototype.incident.engine import isolated
from prototype.openrouter_incident import spend as shared_spend
from prototype.reliability_holdout import run as holdout_runner,trace as holdout_trace
from prototype.resilient.execution import investigate
from . import design,report


spend = isolated(shared_spend,'prototype.openrouter_incident._conflict_followup_spend')
original_quote = spend.quote


def quote(body,settings,ledger,cap):
    try:
        return original_quote(body,settings,ledger,cap)
    except ValueError as error:
        raise ValueError(str(error).replace('$1 budget',f'${cap} budget')) from None


spend.quote = quote
trace = isolated(holdout_trace,'prototype.reliability_holdout._conflict_followup_trace')
trace.design = design
deliver_saved = trace.delivery.deliver


def deliver(directory,destination,max_calls,max_conversations,seals):
    for name in ('transport-receipts','receipts'):
        (directory/'telemetry'/name).mkdir(parents=True,exist_ok=True)
    return deliver_saved(directory,destination,max_calls,max_conversations,seals)


trace.delivery.deliver = deliver
runner = isolated(holdout_runner,'prototype.reliability_holdout._conflict_followup_runner')
runner.design,runner.report,runner.trace = design,report,trace
runner.engine = SimpleNamespace(Transport=spend.Transport,spend=spend,openrouter=openrouter,
                                runtime=SimpleNamespace(investigate=investigate),
                                controller=SimpleNamespace(backend_for=backend_for))
execute = runner.execute
