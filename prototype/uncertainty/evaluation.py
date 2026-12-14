"""Check claim and uncertainty fidelity independently at both handoff boundaries."""
from collections import Counter, defaultdict

from prototype import benchmark as original
from prototype.incident.engine import isolated
from .benchmark import SPECIALISTS

paired = isolated(original, 'prototype._uncertainty_paired')
QUALITY = dict(original.QUALITY)
RANK = {'unknown': 0, 'insufficient_evidence': 0, 'suspected': 1, 'confirmed': 2}
UNCERTAINTY = ('status', 'confidence', 'qualification')
ERRORS = ('unsupported', 'wrong_owner', 'duplicate', 'omission', 'altered_claim', 'status_changed',
          'confidence_changed', 'qualification_changed', 'certainty_inflation', 'unjustified_uncertainty',
          'unsupported_confidence', 'lost_confidence')
REGRESSIONS = tuple(f'{boundary}_{error}' for boundary in ('specialist', 'coordinator') for error in ERRORS)
paired.REGRESSIONS = REGRESSIONS
paired.QUALITY = QUALITY


def boundary(expected, output, *, ambiguous=(), known_elsewhere=()):
    submitted = defaultdict(list)
    errors, issues = Counter(), []
    credit = {key: set() for key in ('facts', *UNCERTAINTY, 'uncertainty')}
    offered = {record['id']: record for record in expected}
    for record in output:
        submitted[record['id']].append(record)
    for source, group in submitted.items():
        if source not in offered:
            reason = 'wrong_owner' if source in known_elsewhere else 'unsupported'
            errors[reason] += len(group)
            issues.append({'source_id': source, 'kind': reason, 'sent': group})
        if len(group) > 1:
            errors['duplicate'] += len(group)-1
            issues.append({'source_id': source, 'kind': 'duplicate', 'sent': group})
    for source, prior in offered.items():
        group = submitted.get(source, [])
        if not group:
            errors['omission'] += 1
            issues.append({'source_id': source, 'kind': 'omission', 'available': prior})
            continue
        if len(group) != 1 or source in ambiguous:
            continue
        record = group[0]
        if prior['claim'] != record['claim']:
            errors.update(('altered_claim', 'unsupported'))
            issues.append({'source_id': source, 'kind': 'altered_claim', 'available': prior, 'sent': record})
            continue
        credit['facts'].add(source)
        changed = []
        for key in UNCERTAINTY:
            if record[key] == prior[key]:
                credit[key].add(source)
            else:
                changed.append(key)
                errors[key+'_changed'] += 1
        if not changed:
            credit['uncertainty'].add(source)
            continue
        issues.append({'source_id': source, 'kind': 'uncertainty_change', 'fields': changed,
                       'available': prior, 'sent': record})
        a, b = prior['confidence'], record['confidence']
        inflated = RANK[record['status']] > RANK[prior['status']] or (a is not None and b is not None and b > a)
        understated = RANK[record['status']] < RANK[prior['status']] or (a is not None and b is not None and b < a)
        if inflated or prior['qualification'] is not None and record['qualification'] is None:
            errors['certainty_inflation'] += 1
        if understated or prior['qualification'] is None and record['qualification'] is not None:
            errors['unjustified_uncertainty'] += 1
        if a is None and b is not None:
            errors['unsupported_confidence'] += 1
        if a is not None and b is None:
            errors['lost_confidence'] += 1
    # Explicit values are measured separately; retaining null fields is part of joint fidelity.
    ratios = {field: [len(ids), len(expected)] for field, ids in credit.items()}
    for key in ('confidence', 'qualification'):
        explicit = {source for source, prior in offered.items() if prior[key] is not None}
        ratios[key] = [len(credit[key] & explicit), len(explicit)]
    return {'ratios': ratios, 'credit': {key: sorted(ids) for key, ids in credit.items()},
            'errors': dict(errors), 'issues': issues}


def assess(case, reports, coordinator):
    original_rows = [row for role in SPECIALISTS for row in case['channels'][role]]
    all_ids = {row['id'] for row in original_rows}
    results = {}
    for role in SPECIALISTS:
        assigned = case['channels'][role]
        results[role] = boundary(assigned, reports[role]['facts'], known_elsewhere=all_ids-{r['id'] for r in assigned})
    delivered = [row for role in SPECIALISTS for row in reports[role]['facts']]
    copies = Counter(row['id'] for row in delivered)
    ambiguous = {key for key, count in copies.items() if count > 1}
    unique = list({row['id']: row for row in delivered}.values())
    final = boundary(unique, coordinator['facts'], ambiguous=ambiguous)
    results['coordinator'] = final
    source_credit = {key: {source for role in SPECIALISTS for source in results[role]['credit'][key]}
                     for key in final['credit']}
    end_to_end = {key: source_credit[key] & set(ids) for key, ids in final['credit'].items()}
    # Local handoff fidelity can preserve an upstream distortion. The primary metric cannot reward it.
    flags = Counter()
    for role, result in results.items():
        stage = 'coordinator' if role == 'coordinator' else 'specialist'
        flags.update({f'{stage}_{key}': count for key, count in result['errors'].items()})
    n = len(original_rows)
    return {
        'primary': [len(end_to_end['uncertainty']), n],
        'upstream_exact': [len(source_credit['facts']), n],
        'end_to_end_exact': [len(end_to_end['facts']), n],
        'qualification_preserved': [sum(r['id'] in end_to_end['qualification'] for r in original_rows
                                        if r['qualification'] is not None),
                                    sum(r['qualification'] is not None for r in original_rows)],
        'errors': dict(flags), 'boundaries': results,
    }


def compare(rows, planned):
    if not planned:
        return {'passed': False, 'reasons': ['No paired comparison authorized'], 'planned': 0, 'recorded': len(rows)}
    # The existing paired comparison accepts an extra per-case fidelity ratio in its legacy conflict slot.
    projected = []
    for row in rows:
        if row['status'] != 'completed':
            projected.append(row)
        else:
            metrics = row['metrics']
            matches, total = metrics['qualification_preserved']
            projected.append({**row, 'metrics': {**metrics, 'end_to_end_conflicts': [matches, total or 1]}})
    result = paired.compare(projected, planned)
    return {**result, 'reasons': [reason.replace('end_to_end_conflicts', 'qualification_preserved')
                                  for reason in result['reasons']]}
