"""Run the schema replay and keep assessment results out of diagnosis scores."""
from contextvars import ContextVar
import json

from prototype import experiment as shared
from prototype.coordinator_prompt import run as original
from prototype.incident import engine as helpers
from . import assessment, design

runner = helpers.isolated(original,'prototype.coordinator_prompt._schema_replay')
runner.design = design
dispatch_original = runner.dispatch
projection_original = runner.project
ARM = ContextVar('coordinator_schema_arm',default='A')


def grade(case,payload,specialist_checks,value):
    if ARM.get()=='B' and isinstance(value,dict):
        value = {key:item for key,item in value.items() if key!=assessment.FIELD}
    return original.grade(case,payload,specialist_checks,value)


def dispatch(transport,config,cases,slot):
    token = ARM.set(slot['arm'])
    try:
        row = dispatch_original(transport,config,cases,slot)
    finally:
        ARM.reset(token)
    if slot['arm']=='B':
        wire = config['inputs'][slot['case']]['wire_request']
        allowed = json.loads(wire['messages'][1]['content'])['allowed_source_refs']
        row['assessment_structure'] = assessment.structural(row['value'],allowed)
    return row


def summarize(rows):
    score = original.summarize(rows)
    checks = [row['assessment_structure'] for row in rows if 'assessment_structure' in row]
    if checks:
        score['assessment'] = {'complete_trials':sum(c['status']=='complete' for c in checks),'trials':len(checks),
                               'unique_valid_records':sum(len(c['exactly_once_valid_refs']) for c in checks),
                               'delivered_records':sum(c['expected_records'] for c in checks),
                               'malformed_entries':sum(c['malformed_entries'] for c in checks),
                               'foreign_refs':sum(len(c['foreign_refs']) for c in checks),
                               'duplicate_refs':sum(len(c['duplicate_refs']) for c in checks),
                               'factual_consistency':'pending_human_review'}
    return score


def project(directory):
    groups,excluded,omitted = projection_original(directory)
    for group,payload in groups:
        for record in payload['records']:
            event = record['communication_events'][-1]
            event.update(type='coordinator_schema_replay',schema_variant=group.rsplit('/',1)[-1],
                         response_format_sha256=shared.fingerprint(record['response_format']))
    return groups,excluded,omitted


def review_template(config,results):
    trials = []
    for trial in results['trials']:
        if trial['arm']!='B':
            continue
        wire = config['inputs'][trial['case']]['wire_request']
        payload = json.loads(wire['messages'][1]['content'])
        value = trial.get('value') or {}
        emitted = value.get(assessment.FIELD)
        assessments = emitted if isinstance(emitted,list) else []
        trials.append({'case':trial['case'],'trial':trial['index'],'repetition':trial['repetition'],
                       'attempt_id':trial['attempt_id'],'task':payload['context']['task'],'reports':payload['reports'],
                       'assessments':[{'entry':entry,'factual_judgment':None,'role_and_relevance_judgment':None,
                                       'source_ids_checked':[],'reason':None} for entry in assessments]})
    return {'status':'pending_human_review','reviewer':None,'experiment_fingerprint':results['fingerprint'],
            'factual_labels':['supported','contradicted','unsupported','unclear'],
            'role_and_relevance_labels':['fits','does_not_fit','unclear'],
            'review_scope':'Use the dispatched reports only. Check facts, scope, times and values separately from the proposed evidentiary role. Leave diagnosis and grounding scores untouched.',
            'trials':trials}


def execute(path,fingerprint):
    results = runner.execute(path,fingerprint)
    directory,config,_ = design.load(path)
    template = review_template(config,results)
    shared.write(directory/'ASSESSMENT_HUMAN_REVIEW.json',template)
    return results


runner.grade,runner.dispatch,runner.summarize,runner.project = grade,dispatch,summarize,project
