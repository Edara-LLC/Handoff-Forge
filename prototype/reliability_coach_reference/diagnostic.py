"""Freeze and run three coach-only replays using the audited model-comparison runner."""
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.reliability_coach_ab import design as previous, provider, run
from prototype.reliability_route_check.recursive import verified_smoke
from prototype.telemetry.outbox import SCOPE
from . import interface

PACKAGE = Path(__file__).resolve().parent
NAME = 'reliability-coach-reference-diagnostic-20261212'
REVIEW = shared.ROOT/'review'/NAME
EXPERIMENT = shared.ROOT_RUNS/NAME
SETTINGS = {**provider.SETTINGS,'max_tokens':2048,'max_cost_usd':'0.10'}
design = isolated(previous,'prototype.reliability_coach_ab._reference_design')
design.EXPERIMENT, design.REVIEW, design.RECEIPT = EXPERIMENT,REVIEW,REVIEW/'OFFLINE_TEST_RECEIPT.json'


def sources():
    return {**previous.sources(), **{p.relative_to(shared.ROOT).as_posix():shared.sha(p)
                                    for p in sorted(PACKAGE.rglob('*.py'))}}


def configuration():
    inputs,_,origin = previous.archive()
    for packet in inputs.values():
        packet['messages'] = [{'role':'system','content':interface.COACH},packet['messages'][1]]
    schedule = [{'index':index,'source_cycle':cycle,'arm':'A'} for index,cycle in enumerate(previous.CYCLES,1)]
    output = SETTINGS['max_tokens']
    frozen = {'version':'reliability-coach-reference-1','experiment':design.EXPERIMENT.name,'origin':origin,
              'arms':{'A':provider.ARMS['A']},'settings':SETTINGS,'schema':interface.SCHEMA,'inputs':inputs,
              'arm_a_startup_evidence':verified_smoke(),'schedule':schedule,'simulated':False,
              'sources':sources(),'test_receipt_sha256':design.test_receipt(),
              'policy':{'max_coach_attempts':3,'max_agent_attempts':0,'max_evaluator_attempts':0,
                        'max_request_bytes':SETTINGS['max_request_bytes'],'max_output_tokens':output,
                        'seconds':600,'max_spend_usd':SETTINGS['max_cost_usd'],
                        'max_reserved_tokens':3*(SETTINGS['max_request_bytes']+output+openrouter.CHAT_TEMPLATE_ALLOWANCE)},
              'scope':{'retries':0,'holdout_attempts':0,'paired_comparisons':0,'selection':False},
              'telemetry':{'destination':SCOPE,'schedule':'after_local_seal','max_conversations':3,'max_calls':3,'max_spans':6}}
    quotes = []
    for slot in schedule:
        body = previous.request_for(frozen,slot)
        shared.require(len(body)<=SETTINGS['max_request_bytes'],'Archived replay exceeds the frozen byte limit')
        cost = provider.reservation(provider.ARMS['A'],len(body),output)
        quotes.append({'wire_sha256':sha256(body).hexdigest(),'request_bytes':len(body),'reserved_usd':format(cost,'f')})
    total = sum(Decimal(row['reserved_usd']) for row in quotes)
    shared.require(total<=Decimal(SETTINGS['max_cost_usd']),'Full diagnostic reservation exceeds cap')
    return {**frozen,'quotes':quotes,'maximum_total_reservation_usd':format(total,'f'),
            'catalog_receipt_sha256':shared.sha(previous.CATALOG)}


design.sources, design.configuration = sources,configuration
runner = isolated(run,'prototype.reliability_coach_ab._reference_run')
runner.design, runner.assess = design,interface.assess
prepare, preflight, execute = design.prepare,design.preflight,runner.execute
