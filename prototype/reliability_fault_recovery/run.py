"""Reuse the reliability runner while keeping the injected directive out of coach packets."""
from contextvars import ContextVar
import json
from types import SimpleNamespace

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.reliability_coach_reference import recursive
from prototype.reliability_route_check import catalog
from prototype.resilient.memory import rows_at
from . import design

engine = isolated(recursive.previous,'prototype.reliability_recursive._fault_recovery_engine')
active_protocol = ContextVar('fault_recovery_active_protocol')
original_run_cycle = engine.run_cycle
ROLE_CONTRACTS = {
    **{role:f'Receives only its scoped {focus} and the common reliability task.'
       for role,focus in design.benchmark.ROLE_FOCUS.items()},
    'coordinator':'Receives the three specialist handoffs and the common reliability task.',
}


def packet(observations, history):
    scoped = recursive.old_coach.packet(observations,ROLE_CONTRACTS,history)
    scoped['instruction_scope'] = ('The instructions field contains role contracts. Use observed input/output differences and the '
                                   'recorded prior attempts to decide which behavior to improve.')
    return scoped


class Transport(engine.Transport):
    def call(self, kind, role, messages, payload, response_schema=None):
        if kind=='coach':
            combined = json.dumps(messages,ensure_ascii=False).casefold()
            if design.FAULT.casefold() in combined or 'use decile confidence bands to avoid false precision' in combined:
                self.stop('An internal runtime directive appeared in the coach request')
        return super().call(kind,role,messages,payload,response_schema)


def compile_edit(value, packet, raw, history):
    decision,example = recursive.interface.resolve(value,packet,raw)
    # The compiler applies the coach's exact append to the actual incumbent, including the intervention.
    return recursive.interface.admit(decision,example,{**packet,'instructions':active_protocol.get()},history)


class Hooks(engine.Hooks):
    COACH = recursive.interface.COACH

    def curate(self, observations, instructions):
        history,_,frozen = engine.adapter.CONTEXT.get()
        if frozen['mode']=='baseline' or engine.readiness(observations,len(frozen['development']))!='ready':
            return {'examples':[]}
        return packet(observations,history)


def record(directory, frozen, attempt, cycle, policy):
    row = recursive.record(directory,frozen,attempt,cycle,policy)
    if row.get('role') in active_protocol.get():
        row['parent_role_instruction'] = shared.fingerprint(active_protocol.get()[row['role']])
    return row


def run_cycle(transport, frozen, number, parent, path):
    token = active_protocol.set(parent)
    try:
        return original_run_cycle(transport,frozen,number,parent,path)
    finally:
        active_protocol.reset(token)


def get_catalog_route():
    startup = design.verified_smoke()
    route = catalog.fetch(permit_degraded=True)
    shared.require(route['tag']==startup['route'] and route['model']==startup['model']
                   and route['catalog_status'] in startup['accepted_catalog_statuses'],'Pinned FP16 startup route changed')
    return route


def isolated_outbox(project):
    delivery = recursive.engine.controller.isolated_outbox(project)
    original = delivery.deliver

    def deliver(directory,destination,max_calls,max_conversations,seals):
        # The SDK writes receipt files before starting the first upload.
        for folder in ('transport-receipts','receipts'):
            (directory/'telemetry'/folder).mkdir(parents=True,exist_ok=True)
        return original(directory,destination,max_calls,max_conversations,seals)

    delivery.deliver = deliver
    return delivery


engine.coach = SimpleNamespace(COACH=recursive.interface.COACH,SCHEMA=recursive.interface.SCHEMA,compile_edit=compile_edit)
engine.sources = engine.controller.sources = engine.adapter.sources = engine.runtime.sources = design.sources
engine.controller.test_receipt = engine.adapter.test_receipt = lambda:design.test_receipt()
engine.frozen_for = lambda path:design.frozen_for(path,engine.runtime)
engine.runtime.b,engine.runtime.run_cycle,engine.runtime.Transport = Hooks(),run_cycle,Transport
engine.adapter.memory.record = record
engine.openrouter = isolated(openrouter,'handoffforge.providers._fault_recovery_startup')
engine.openrouter.get_catalog_route = get_catalog_route
engine.controller.isolated_outbox = isolated_outbox


def preflight(directory):
    result = engine.preflight(directory)
    _,frozen,_ = engine.runtime.load(directory)
    return {**result,'research_label':design.LABEL,'dataset_commitments':frozen['dataset_commitments'],
            'defective_protocol_fingerprint':frozen['baseline_fingerprint'],'startup_policy':frozen['startup_policy']}


def execute(directory,fingerprint):
    summary = engine.execute(directory,fingerprint)
    if directory==design.BASELINE:
        rows = rows_at(directory/'cycles/01','development')
        outcome = design.defect_check(rows)
        summary['fault_confirmation'] = {'fingerprint':fingerprint,**outcome}
        shared.write(directory/'fault-confirmation.json',summary['fault_confirmation'])
    return summary
