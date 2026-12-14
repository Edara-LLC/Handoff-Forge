"""Reuse the frozen Coordinator replay, with chronology diagnostics kept separate."""
import json

from prototype import experiment as shared
from prototype.coordinator_prompt import run as original
from prototype.coordinator_schema import assessment, run as phase2
from prototype.incident import engine as helpers
from . import design,diagnostics

runner = helpers.isolated(original,'prototype.coordinator_prompt._chronology_replay')
runner.design = design
dispatch_original,project_original = runner.dispatch,runner.project


def grade(case,payload,specialist_checks,value):
    common = {k:v for k,v in value.items() if k!=assessment.FIELD} if isinstance(value,dict) else value
    return original.grade(case,payload,specialist_checks,common)


def dispatch(transport,config,cases,slot):
    row = dispatch_original(transport,config,cases,slot)
    payload = json.loads(config['inputs'][slot['case']]['wire_request']['messages'][1]['content'])
    row['assessment_structure'] = assessment.structural(row['value'],payload['allowed_source_refs'])
    if isinstance(row['value'],dict):
        temporal = diagnostics.compare(cases[slot['case']],payload,row['value'])
        if row['metrics'] is not None:
            shared.require(row['metrics']['end_to_end_relationships']==[temporal['required_covered'],temporal['required_total']]
                           and row['reference_errors'].get('inconsistent_relationship',0)==sum(temporal['invalid'].values()),
                           'Chronology diagnostics disagree with the unchanged evaluator')
        row['chronology_diagnostics'] = temporal
    return row


def summarize(rows):
    result = phase2.summarize(rows)
    temporal = [row['chronology_diagnostics'] for row in rows if 'chronology_diagnostics' in row]
    result['chronology_diagnostics'] = {
        'trials_with_diagnostics':len(temporal),
        **{k:sum(t[k] for t in temporal) for k in ('emitted','valid','valid_additional')},
        **{group:{key:sum(t[group][key] for t in temporal) for key in keys}
           for group,keys in (('invalid',diagnostics.INVALID),('missing',diagnostics.MISSING))},
    }
    return result


def project(directory):
    groups,excluded,omitted = project_original(directory)
    for group,payload in groups:
        for record in payload['records']:
            record['communication_events'][-1].update(type='coordinator_chronology_prompt_replay',
                  chronology_prompt_arm=group.rsplit('/',1)[-1],response_format_sha256=shared.fingerprint(record['response_format']))
    return groups,excluded,omitted


runner.grade,runner.dispatch,runner.summarize,runner.project = grade,dispatch,summarize,project
execute = runner.execute
