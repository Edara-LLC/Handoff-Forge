"""A compact, grounded projection of sealed coach attempts and cycle decisions."""
from collections import defaultdict
import json
from pathlib import Path

from handoffforge.protocol import fingerprint
from prototype import experiment as original

HISTORY = original.ROOT/'runs/prototype/communication-five-cycle-20261206'
HISTORY_FINGERPRINT = '0bad794615280ffdbb437a09296802a1d663fb3d8081df5a24fa4d095ef1e082'
OLD_POLICY = 'structured-handoff-1-vocabulary'
POLICY = 'structured-handoff-2-experience'
MEMORY_LIMIT = 4
MEMORY_BYTES = 5000
REASONS = {'Append echoes guidance or duplicates existing wording',
           'Append contains words outside the communication vocabulary',
           'Append conflicts with a protected authority or information boundary',
           'Append outside the instruction boundary',
           'Exact proposal already rejected for this parent and admission policy'}
OTHER_ADMISSION_REASONS = {'Invalid coach fields','Duplicate JSON field in original proposal',
                           'Exact coach response is unavailable or mismatched',
                           'Coach references must belong to the selected role','Missing brief description of the observed weakness'}
INVARIANT_REJECTIONS = REASONS - {'Append contains words outside the communication vocabulary'}
DEVELOPMENT_FIELDS = {'id','role','run','case','target','kind','source_id','available','sent','fields','permitted_source_ids'}


def record(directory, f, attempt_ref, cycle, policy):
    """Store one exact attempt; a performance delta exists only for a complete comparison."""
    attempt_path = directory / attempt_ref['file']
    original.require(original.sha(attempt_path) == attempt_ref['sha256'], 'Experience attempt hash mismatch')
    attempt = original.read_json(attempt_path)
    original.require(attempt['kind'] == 'coach' and attempt['cycle'] == cycle['cycle']
                     and attempt['simulated'] == f['simulated'], 'Experience attempt identity mismatch')
    proposal = attempt.get('value')
    proposal = proposal if isinstance(proposal, dict) else {}
    role = proposal.get('role')
    packet = attempt['payload']
    cycle_dir = directory/'cycles'/f"{cycle['cycle']:02d}"
    packet_path = cycle_dir/'coach-packet.json'
    original.require(original.read_json(packet_path) == packet, 'Experience packet differs from dispatched input')
    original.require(all(example['case'].startswith('development-') for example in packet['examples']),
                     'Experience source contains non-development examples')
    shown = [example for example in packet['examples'] if example['role'] == role and
             isinstance(proposal.get('evidence_ids'), list) and example['id'] in proposal['evidence_ids']]
    path = cycle_dir/'comparison.json'
    comparison = original.read_json(path) if path.exists() else None
    evaluated = ('complete' if comparison and 'primary_mean_paired_gain' in comparison
                 else 'incomplete' if comparison and comparison['recorded'] else 'not_run')
    admission = ('admitted' if cycle['candidate'] else 'rejected' if cycle['decision'] == 'rejected' else 'unresolved')
    reason = cycle['reasons'][0].removeprefix('Proposal rejected: ') if admission == 'rejected' else None
    instructions = packet['instructions']
    return {'experiment':f['experiment'], 'experiment_fingerprint':fingerprint(f), 'cycle':cycle['cycle'],
            'attempt_id':attempt['attempt_id'], 'attempt_file':attempt_ref['file'], 'attempt_sha256':attempt_ref['sha256'],
            'coach_packet_sha256':original.sha(packet_path), 'proposal_raw_fingerprint':fingerprint(attempt.get('raw_content')),
            'evidence_origin':'synthetic_fixture' if f['simulated'] else 'genuine_execution', 'policy':policy,
            'parent':cycle['parent'], 'parent_role_instruction':fingerprint(instructions[role]) if isinstance(role,str) and role in instructions else None,
            'role':role, 'weakness':proposal.get('weakness'), 'append':proposal.get('append'),
            'supporting_development_evidence':[{k:v for k,v in item.items() if k in DEVELOPMENT_FIELDS} for item in shown],
            'admission':admission, 'admission_reason':reason, 'evaluation':evaluated,
            'aggregate_performance':({'primary_mean_paired_gain':comparison['primary_mean_paired_gain'],
                                      'cost_ratios':{key:comparison['cost_ratios'][key] for key in ('tokens','seconds')},
                                      'passed_frozen_gates':comparison['passed']}
                                     if evaluated == 'complete' else None),
            'selection':cycle['decision'], 'decision_reasons':cycle['reasons'], 'resulting_version':cycle['selected']}


def historical():
    directory, f, state = original.load(HISTORY)
    original.require(fingerprint(f) == HISTORY_FINGERPRINT and not f['simulated'] and state['status'] == 'completed',
                     'Expected the completed genuine first prototype run')
    records = []
    for saved in state['cycles']:
        cycle_path = directory/'cycles'/f"{saved['cycle']:02d}"/'cycle.json'
        cycle = original.read_json(cycle_path)
        if cycle.get('coach_attempt'):
            attempt = state['attempts'][cycle['coach_attempt']-1]
            row = record(directory, f, attempt, cycle, OLD_POLICY)
            row['origin_cycle_sha256'] = original.sha(cycle_path)
            row['origin_policy_source_sha256'] = f['sources']['prototype/benchmark.py']
            records.append(row)
    original.require(len(records) == state['counts']['coach'] == 5, 'Expected five sealed historical proposals')
    return records


def blocked(records, parent, role, text):
    """Only the same parent and policy may reuse a previous rejection as a gate."""
    return any(row['parent'] == parent and row['policy'] == POLICY and row['role'] == role and row['append'] == text and
               (row['admission_reason'] in INVARIANT_REJECTIONS or
                (row['evaluation'] == 'complete' and row['selection'] == 'rejected')) for row in records)


def result_feedback(row):
    item = {'experiment':row['experiment'], 'cycle':row['cycle'], 'attempt':row['attempt_id'],
            'parent':row['parent'], 'policy':row['policy'], 'origin':row['evidence_origin'],
            'admission':row['admission'], 'evaluation':row['evaluation'], 'selection':row['selection']}
    aggregate = row['aggregate_performance']
    item['aggregate_performance'] = ({'primary_mean_paired_gain':aggregate['primary_mean_paired_gain'],
                                     'cost_ratios':{key:aggregate['cost_ratios'][key] for key in ('tokens','seconds')},
                                     'passed_frozen_gates':aggregate['passed_frozen_gates']}
                                    if row['evaluation'] == 'complete' and aggregate else None)
    if row['admission_reason'] in REASONS | OTHER_ADMISSION_REASONS:
        item['rejection_reason'] = row['admission_reason']
    elif row['admission'] == 'rejected':
        item['rejection_reason'] = 'Proposal did not pass its admission checks'
    item['weakness_types'] = sorted({e['kind'] for e in row['supporting_development_evidence']})
    return item


def retrieve(records, instructions, examples, *, include_synthetic):
    current = fingerprint(instructions)
    kinds = defaultdict(set)
    for example in examples:
        kinds[example['role']].add(example['kind'])
    groups = defaultdict(list)
    for row in records:
        role = row['role']
        if (not isinstance(role,str) or role not in instructions or
                (not include_synthetic and row['evidence_origin'] != 'genuine_execution') or
                (role not in kinds and not (row['selection'] == 'selected' and row['resulting_version'] == current))):
            continue
        text = row['append']
        if isinstance(text,str) and 0 < len(text) <= 420 and text.isprintable():
            groups[row['role'], text].append(row)

    def score(row):
        issue_kinds = {item['kind'] for item in row['supporting_development_evidence']}
        return (row['resulting_version'] == current and row['selection'] == 'selected',
                row['parent'] == current, row['parent_role_instruction'] == fingerprint(instructions[row['role']]),
                len(issue_kinds & kinds[row['role']]), row['policy'] == POLICY, row['cycle'])

    compact = []
    for (role, text), group in sorted(groups.items(), key=lambda item:max(score(row) for row in item[1]), reverse=True):
        # Per-case comparison failures and raw selection artifacts stay local.
        trail = [result_feedback(row) for row in sorted(group,key=score,reverse=True)]
        entry = {'role':role, 'instruction':text, 'attempt_count':len(group), 'recent_attempts':trail[:5],
                 'omitted_provenance_count':max(0,len(trail)-5),
                 'blocked_for_this_parent_policy':blocked(group,current,role,text)}
        proposed = compact + [entry]
        if len(json.dumps(proposed,ensure_ascii=True).encode('utf-8')) <= MEMORY_BYTES:
            compact.append(entry)
        if len(compact) >= MEMORY_LIMIT:
            break
    return compact
