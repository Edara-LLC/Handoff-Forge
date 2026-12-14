"""Bind the edit compiler to a separate recovery experiment after the diagnostic."""
from contextvars import ContextVar
from types import SimpleNamespace

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coach_correction.coach import Rejection
from prototype.incident.engine import isolated
from prototype.reliability_fault_recovery import run as prior
from . import diagnostic, interface

EXPERIMENT = shared.ROOT_RUNS/'reliability-uncertainty-recursive-fault-edits-20261213'
engine = isolated(prior.recursive.previous,'prototype.reliability_recursive._fault_edit_engine')
original_record,original_run_cycle = engine.record,engine.run_cycle
parent_at = ContextVar('editing_parent_protocol')


def diagnostic_basis():
    review_path = diagnostic.REVIEW/'DIAGNOSTIC_QUALITATIVE_REVIEW.json'
    shared.require((diagnostic.design.EXPERIMENT/'results.json').is_file() and review_path.is_file(),
                   'Complete the live diagnostic and its evidence review before freezing recovery')
    path,_,manifest = diagnostic.design.load()
    state = shared.state_at(path)
    results_path = path/'results.json'
    results = shared.read_json(results_path)
    review = shared.read_json(review_path)
    digest = shared.sha(results_path)
    shared.require(state['status'] in ('completed','stopped') and 0<state['counts']['coach']<=3
                   and state['counts']['agent']==state['counts']['evaluator']==0
                   and state['results_sha256']==review['results_sha256']==digest
                   and results['fingerprint']==review['experiment_fingerprint']==manifest['fingerprint'],
                   'Diagnostic review must match the sealed three-call experiment')
    admitted = {row['attempt_id'] for row in results['trials']
                if row['admission']['status']=='admitted_untested' and row['version_diff']}
    supported = [row['attempt_id'] for row in review['judgments'] if row['attempt_id'] in admitted
                 and row['failure_identification']=='supported' and row['amendment_actionability']=='supported']
    shared.require(bool(supported),'An admitted and evidence-grounded actionable edit is required')
    return {'fingerprint':manifest['fingerprint'],'results_sha256':digest,'review_sha256':shared.sha(review_path),
            'eligible_attempt_ids':supported}


def prior_measurements():
    _,history,_ = diagnostic.archive()
    return [row for row in history if row['evaluation']=='complete' and row['selection']=='rejected']


def frozen_for(directory):
    shared.require(directory==EXPERIMENT,'Use the dedicated controlled-edit recovery directory')
    basis = diagnostic_basis()
    _,previous,_ = diagnostic.source_run()
    history = prior_measurements()
    return {**previous,'experiment':directory.name,'coach_instruction':interface.COACH,'coach_schema':interface.SCHEMA,
            'sources':diagnostic.sources(),'test_receipt_sha256':diagnostic.design.test_receipt(),
            'edit_diagnostic_basis':basis,'prior_measured_rejections_sha256':shared.fingerprint(history)}


def compile_edit(value, packet, raw, history):
    decision,example = interface.resolve(value,packet,raw)
    return interface.compile_edit(decision,example,packet,parent_at.get(),history)


class Hooks(engine.Hooks):
    COACH = interface.COACH

    def curate(self, observations, instructions):
        history,_,frozen = engine.adapter.CONTEXT.get()
        if engine.readiness(observations,len(frozen['development']))!='ready':
            return {'examples':[]}
        history = [*prior_measurements(),*history]
        packet = prior.recursive.old_coach.packet(observations,prior.ROLE_CONTRACTS,history)
        return interface.coach_packet(packet,instructions,history)

    def compile_edit(self, value, packet, raw):
        history,_,_ = engine.adapter.CONTEXT.get()
        try:
            return compile_edit(value,packet,raw,[*prior_measurements(),*history])
        except Rejection as error:
            if error.code=='abstained':
                raise
            raise ValueError(f'{error.code}: {error}') from None


def record(directory, frozen, attempt, cycle, policy):
    row = original_record(directory,frozen,attempt,cycle,policy)
    if not attempt:
        return row
    saved = shared.read_json(directory/attempt['file'])
    packet = saved['payload']
    try:
        decision,example = interface.resolve(saved.get('value'),packet,saved.get('raw_content'))
    except Rejection as error:
        if error.code=='abstained' and row['admission']=='rejected':
            row.update(admission='abstained',abstention_reason=str(error),admission_reason=None,admission_code=None)
    else:
        role = example['role']
        row.update(role=role,operation=decision['operation'],target=decision.get('target'),edit_text=decision.get('text'),
                   append=decision.get('text'),weakness=decision['weakness'],prediction=decision['prediction'],
                   parent_role_instruction=shared.fingerprint(parent_at.get()[role]),
                   supporting_development_evidence=[{key:value for key,value in example.items()
                                                    if key in engine.controller.journal.DEVELOPMENT_FIELDS}])
    return row


def run_cycle(transport, frozen, number, parent, path):
    token = parent_at.set(parent)
    try:
        cycle,error = original_run_cycle(transport,frozen,number,parent,path)
    finally:
        parent_at.reset(token)
    if cycle.get('coach_attempt'):
        memory = shared.read_json(path/'coach-experience.json')
        report_path = path/'cycle-report.json'
        report = shared.read_json(report_path)
        report['coach'].update(operation=memory.get('operation'),target=memory.get('target'))
        if cycle.get('candidate'):
            candidate = shared.read_json(path/'candidate.json')['instructions']
            diff_path = path/'protocol-diff.json'
            shared.write(diff_path,interface.difference(parent,candidate,memory['role']))
            cycle['artifact_hashes'][diff_path.name] = shared.sha(diff_path)
            report['coach']['version_diff'] = diff_path.name
        shared.write(report_path,report)
        cycle['artifact_hashes'][report_path.name] = shared.sha(report_path)
        shared.write(path/'cycle.json',cycle)
    return cycle,error


engine.coach = SimpleNamespace(COACH=interface.COACH,SCHEMA=interface.SCHEMA,compile_edit=compile_edit)
engine.sources = engine.controller.sources = engine.adapter.sources = engine.runtime.sources = diagnostic.sources
engine.controller.test_receipt = engine.adapter.test_receipt = diagnostic.design.test_receipt
engine.frozen_for = frozen_for
engine.runtime.b,engine.runtime.run_cycle = Hooks(),run_cycle
engine.adapter.memory.record = record
engine.openrouter = isolated(openrouter,'handoffforge.providers._edit_recovery_startup')
engine.openrouter.get_catalog_route = prior.get_catalog_route
engine.controller.isolated_outbox = prior.isolated_outbox


def prepare():
    return engine.prepare(EXPERIMENT)


def preflight():
    return engine.preflight(EXPERIMENT)


def execute(fingerprint):
    return engine.execute(EXPERIMENT,fingerprint)
