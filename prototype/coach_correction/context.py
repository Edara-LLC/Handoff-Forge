"""Build role-aware coaching context from genuine, resolved development handoffs."""
from collections import Counter

from handoffforge.protocol import fingerprint
from prototype.autonomous_incident import coach as previous
from prototype.coordinator_timeline import timeline
from .coach import outcome


def coordinator_payload(payload):
    """Supply the approved research baseline input without altering the original reports."""
    return {**payload, timeline.FIELD: timeline.build(payload['reports'])}


def example_for(item, width):
    sent, role = item['input_as_dispatched'], item['role']
    groups = ({role: sent['observations']} if 'observations' in sent else
              {specialist: report['facts'] for specialist, report in sent['reports'].items()})
    output = item['output_as_returned']
    present = set(output.get('source_refs', []))
    excerpts = {}
    for specialist, facts in groups.items():
        # Prioritize observations omitted by the role without consulting benchmark answers.
        records = sorted(facts, key=lambda fact: fact['id'] in present)
        excerpts[specialist] = [previous.scoped.clips(
            {key: value for key, value in fact.items() if value is not None}, width)
            for fact in records[:2 if width >= 100 else 1]]
    handoff = item['downstream_handoff']
    direct = bool(item['communication_failures'] or item['task_failures']
                  or item.get('assessment_structure', {}).get('status', 'complete') != 'complete')
    return {
        'id': item['id'], 'role': role, 'case': item['case'],
        'observed_at_this_role': direct,
        'communication_failures': item['communication_failures'], 'task_failures': item['task_failures'],
        'downstream_task_failures': item['downstream_task_failures'],
        **({'measured_outcomes': item['downstream_task_outcomes']} if role == 'coordinator' else {}),
        'input_source_ids': {specialist: [fact['id'] for fact in facts] for specialist, facts in groups.items()},
        'input_excerpts': excerpts,
        'response': {key: value for key, value in output.items() if key != 'evidence_assessment'},
        **({'downstream_handoff_ids': [r['id'] for r in handoff['facts']]} if handoff is not None else {}),
        **({'assessment_status': item['assessment_structure']['status'],
            'assessment_entry_count': len(output.get('evidence_assessment') or [])}
           if 'assessment_structure' in item else {}),
    }


def experience(task, instructions, records, maximum):
    relevant = [row for row in reversed(records) if row.get('attempt_id') and row.get('policy') == task.POLICY
                and row.get('evidence_origin') == 'genuine_execution']
    picked = []
    # Keep measured evidence alongside recent feedback, with each status represented when available.
    for label in ('selected', 'empirically_unsuccessful', 'unsupported_modification', 'invalid_proposal_format',
                  'admitted_untested', 'legacy_wording_gate', 'legacy_admission_rejected', 'abstained'):
        row = next((entry for entry in relevant if outcome(entry) == label), None)
        if row is not None:
            picked.append(row)
    for row in relevant:
        if row not in picked:
            picked.append(row)
    current = fingerprint(instructions)
    result = []
    for row in picked[:maximum]:
        measured = row.get('aggregate_performance') or {}
        mechanism = row.get('mechanism') or ''
        result.append({
            'id': 'ATT-' + row['attempt_id'], 'role': row.get('role'), 'outcome': outcome(row),
            'same_parent': row['parent'] == current, 'mechanism': mechanism[:160] or None,
            'amendment_excerpt': (row.get('append') or '')[:120] or None,
            'reason': (row.get('admission_reason') or row.get('abstention_reason') or '')[:185],
            'measurement': {key: measured[key] for key in
                            ('communication_mean_paired_gain', 'grounded_diagnosis_net_gain', 'gate_categories',
                             'improvement_paths_met') if key in measured and row.get('evaluation') == 'complete'},
        })
    return result


def packet(task, rows, instructions, records, width, history_limit, instruction_width):
    if (not rows or any(row['arm'] != 'development' or row['status'] != 'completed'
                        or not row['case'].startswith('development-') for row in rows)
            or set(instructions) != set(task.communication['roles'])):
        raise ValueError('Coaching requires completed development records and the matching role contracts')
    # Keep one directly supported example per role when one exists, including upstream handoff failures.
    options = [item for row in rows for item in task.failure_evidence(row)]
    chosen = []
    for role in instructions:
        pool = [item for item in options if item['role'] == role]
        if pool:
            item = min(pool, key=lambda item: not bool(item['task_failures'] or item['communication_failures']))
            chosen.append({**item, 'id': f'DEV-{len(chosen) + 1}'})
    examples = [example_for(item, width) for item in chosen]
    prior = experience(task, instructions, records, history_limit)
    groups = Counter(example['role'] for example in examples)
    contract = task.communication
    return {
        'task': {key: value for key, value in task.task_context.items() if key != 'terminology'},
        'communication': {'routing': contract['routing'], 'roles': {
            role: {key: terms[key] for key in ('input_scope', 'output_fields')} for role, terms in contract['roles'].items()
        }},
        'instructions': {role: text[:instruction_width] for role, text in instructions.items()},
        'instruction_view': 'Exact opening excerpts. Full instructions remain authoritative.',
        'development_tasks': {row['case']: row['transfers'][-1]['payload']['context']['task'] for row in rows},
        'metrics': {'communication': list(task.communication_metrics), 'task': list(task.task_metrics)},
        'role_status': {role: 'eligible' if groups[role] else 'no_recorded_development_discrepancy' for role in instructions},
        'allowed_targets': {f"{example['id']}@{example['role']}": {'role': example['role'], 'development_example_ref': example['id']}
                            for example in examples},
        'allowed_references': {
            role: {'development_example_refs': [e['id'] for e in examples if e['role'] == role],
                   'reviewed_prior_attempt_refs': [r['id'] for r in prior if r['role'] == role]}
            for role in instructions
        },
        'experience': prior,
        'optimization_boundaries': 'One role; same inputs, schema, routing and evaluation. No tools or external actions.',
        'examples': examples,
    }
