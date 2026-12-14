"""Re-score the two submitted demo cases with their original deterministic evaluators."""

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]

from prototype import benchmark as conflict
from prototype.reliability_uncertainty import evaluation as fidelity


def verify_trial(kind, trial):
    if trial['reports'] != trial['received']:
        raise ValueError(f"Handoff mismatch in {trial['id']} ({trial['arm']})")
    case = {'id': trial['id'], 'context': trial['context'], 'channels': trial['source']}
    if kind == 'evidence_fidelity':
        result = fidelity.assess(case, trial['reports'], trial['final'])
    elif kind == 'conflict_detection':
        target = case['context']['target']
        required = [row for rows in case['channels'].values() for row in rows if row['subject'] == target]
        case['expected'] = {'facts': required, 'conflicts': sorted(conflict.conflict_pairs(required))}
        result = conflict.assess(case, trial['reports'], trial['final'])
    else:
        raise ValueError(f'Unknown use case {kind}')

    actual = {'primary': result['primary']}
    if 'end_to_end_conflicts' in result:
        actual['conflicts'] = result['end_to_end_conflicts']
    if actual != trial['score']:
        raise ValueError(f"Score mismatch for {trial['id']} ({trial['arm']}): {actual} != {trial['score']}")
    print(f"PASS {kind} / {trial['id']} / {trial['arm']} / {actual}")


def main():
    cases = json.loads((ROOT / 'examples' / 'demo-cases.json').read_text(encoding='utf-8'))
    for group in cases:
        if len({trial['id'] for trial in group['trials']}) != 1:
            raise ValueError('Each demo group must refer to one case')
        for trial in group['trials']:
            verify_trial(group['use_case'], trial)
    print(f'{len(cases)} demo cases verified using saved reports. Inference calls: 0.')


if __name__ == '__main__':
    main()
