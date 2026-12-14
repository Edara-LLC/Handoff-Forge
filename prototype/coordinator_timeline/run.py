"""Replay Coordinator calls and keep timestamp validation outside official scoring."""
from collections import Counter
import json

from prototype import experiment as shared
from prototype.coordinator_chronology import diagnostics, run as phase3
from prototype.coordinator_prompt import run as original
from prototype.coordinator_schema import assessment
from prototype.incident import engine
from . import design, timeline


runner = engine.isolated(original, 'prototype.coordinator_prompt._timeline_replay')
runner.design = design
dispatch_original, project_original = runner.dispatch, runner.project


def dispatch(transport, config, cases, slot):
    row = dispatch_original(transport, config, cases, slot)
    payload = json.loads(config['inputs'][slot['case']]['wire_request']['messages'][1]['content'])
    value = row['value']
    row['assessment_structure'] = assessment.structural(value, payload['allowed_source_refs'])
    if isinstance(value, dict):
        case = cases[slot['case']]
        raw = diagnostics.compare(case, payload, value)
        if row['metrics'] is not None:
            shared.require(row['metrics']['end_to_end_relationships'] == [raw['required_covered'], raw['required_total']]
                           and row['reference_errors'].get('inconsistent_relationship', 0) == sum(raw['invalid'].values()),
                           'Timeline diagnostics disagree with the unchanged evaluator')
        row['chronology_diagnostics'] = raw
        shadow = timeline.shadow_validate(value.get('relationships'), payload['reports'])
        row['chronology_shadow'] = {
            **shadow,
            'diagnostics': diagnostics.compare(case, payload, {**value, 'relationships': shadow['retained']}),
        }
    return row


def summarize(rows):
    result = phase3.summarize(rows)
    checks = [row['chronology_shadow'] for row in rows if 'chronology_shadow' in row]
    counts = Counter()
    for check in checks:
        counts.update(check['issue_counts'])
    checked = [check['diagnostics'] for check in checks]
    result['chronology_shadow'] = {
        'checked_trials': len(checks),
        'flagged_items': dict(counts),
        'diagnostics': {
            **{key: sum(row[key] for row in checked) for key in
               ('emitted', 'valid', 'valid_additional', 'required_covered', 'required_total')},
            'invalid': {key: sum(row['invalid'][key] for row in checked) for key in diagnostics.INVALID},
            'missing': {key: sum(row['missing'][key] for row in checked) for key in diagnostics.MISSING},
        },
    }
    return result


def project(directory):
    groups, excluded, omitted = project_original(directory)
    for group, payload in groups:
        arm = group.rsplit('/', 1)[-1]
        payload['metadata']['case_id'] = f'HandoffForge | {group} | Coordinator timeline replay'
        for record in payload['records']:
            record['communication_events'][-1].update(
                type='coordinator_timeline_replay', timeline_in_request=(arm == 'B'),
                response_format_sha256=shared.fingerprint(record['response_format']),
            )
    return groups, excluded, omitted


runner.grade, runner.dispatch, runner.summarize, runner.project = phase3.grade, dispatch, summarize, project
execute = runner.execute
