"""Bind the new coach contract to the existing recursive optimizer and empirical gates."""
from types import SimpleNamespace

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coach_correction.coach import Rejection
from prototype.incident.engine import isolated
from prototype.reliability_recursive import coach as old_coach, engine as previous
from prototype.reliability_route_check import catalog, recursive as route_check
from . import diagnostic, interface

EXPERIMENT = shared.ROOT_RUNS/'reliability-uncertainty-recursive-reference-20261212'
REVIEW = diagnostic.REVIEW/'DIAGNOSTIC_QUALITATIVE_REVIEW.json'
engine = isolated(previous,'prototype.reliability_recursive._reference_engine')
original_design, original_record = engine.frozen_for,engine.record


def diagnostic_basis():
    path,_,manifest = diagnostic.design.load()
    state = shared.state_at(path)
    results_path = path/'results.json'
    digest = shared.sha(results_path)
    results = shared.read_json(results_path)
    review = shared.read_json(REVIEW)
    shared.require(state['status'] in ('completed','stopped') and 0<state['counts']['coach']<=3
                   and state['counts']['agent']==state['counts']['evaluator']==0
                   and state['results_sha256']==review['results_sha256']==digest
                   and review['experiment_fingerprint']==results['fingerprint']==manifest['fingerprint'],
                   'The required diagnostic and review must match the sealed coach-only run')
    admitted = {row['attempt_id'] for row in results['trials'] if row['admission']['status']=='admitted_untested'}
    eligible = [row['attempt_id'] for row in review['judgments'] if row['attempt_id'] in admitted
                and row['failure_identification']=='supported' and row['amendment_actionability']=='supported']
    shared.require(bool(eligible),'At least one admitted, evidence-grounded and actionable proposal is required')
    return {'fingerprint':manifest['fingerprint'],'results_sha256':digest,'review_sha256':shared.sha(REVIEW),
            'eligible_attempt_ids':eligible}


def frozen_for(directory):
    frozen = original_design(directory)
    _,historical,_ = route_check.engine.runtime.load(route_check.EXPERIMENT)
    proposed = {**frozen,'startup_policy':route_check.verified_smoke(),'diagnostic_basis':diagnostic_basis()}
    changed = {key for key in proposed if proposed[key]!=historical.get(key)} | (historical.keys()-proposed.keys())
    shared.require(changed=={'experiment','sources','test_receipt_sha256','coach_instruction','coach_schema','diagnostic_basis'},
                   'Reference coach freeze would change existing budget, task or evaluation controls')
    return proposed


def compile_edit(value, packet, raw, history):
    decision,example = interface.resolve(value,packet,raw)
    return interface.admit(decision,example,packet,history)


def record(directory, frozen, attempt, cycle, policy):
    row = original_record(directory,frozen,attempt,cycle,policy)
    if not attempt:
        return row
    saved = shared.read_json(directory/attempt['file'])
    packet = saved['payload']
    try:
        decision,example = interface.resolve(saved.get('value'),packet,saved.get('raw_content'))
    except Rejection as exc:
        if exc.code=='abstained' and row['admission']=='rejected':
            row.update(admission='abstained',abstention_reason=str(exc),admission_reason=None,admission_code=None)
    else:
        role = example['role']
        row.update(role=role,weakness=decision['weakness'],append=decision['append'],prediction=decision['prediction'],
                   parent_role_instruction=shared.fingerprint(packet['instructions'][role]),
                   supporting_development_evidence=[{key:value for key,value in example.items()
                                                    if key in engine.controller.journal.DEVELOPMENT_FIELDS}])
    return row


def get_catalog_route():
    startup = route_check.verified_smoke()
    route = catalog.fetch(permit_degraded=True)
    shared.require(route['tag']==startup['route'] and route['model']==startup['model']
                   and route['catalog_status'] in startup['accepted_catalog_statuses'], 'Pinned FP16 startup route changed')
    shared.write(EXPERIMENT/'provider-startup.json',{'startup_policy':startup,'observed':route})
    return route


engine.coach = SimpleNamespace(COACH=interface.COACH, SCHEMA=interface.SCHEMA,
                               packet=old_coach.packet, compile_edit=compile_edit)
engine.sources = engine.controller.sources = engine.adapter.sources = engine.runtime.sources = diagnostic.sources
engine.adapter.test_receipt = engine.controller.test_receipt = diagnostic.design.test_receipt
engine.frozen_for = frozen_for
engine.adapter.memory.record = record
engine.openrouter = isolated(openrouter,'handoffforge.providers._reference_coach_startup')
engine.openrouter.get_catalog_route = get_catalog_route


def prepare():
    return engine.prepare(EXPERIMENT)


def preflight():
    return engine.preflight(EXPERIMENT)


def execute(fingerprint):
    shared.require(fingerprint==preflight()['fingerprint'],'Exact reference-coach recursive fingerprint required')
    return engine.execute(EXPERIMENT,fingerprint)
