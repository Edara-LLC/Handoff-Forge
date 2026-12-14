"""A fixed coverage matrix with manually committed conflict pairs."""
from random import Random

from prototype import benchmark as original

CASE_SEED = 2026121301
TASK = 'Prepare an evidence handoff about the target subject for the next shift.'

# Each row is measurement, value, unit, operating condition and verification status.
# Positive pairs refer to row positions, independently of source IDs and runtime ordering.
MATRIX = ()


def generate():
    if not MATRIX:
        raise ValueError('The frozen follow-up cases are kept in the research archive.')
    rng = Random(CASE_SEED)
    cases = []
    for index,(_,domain,target,observations,positive_pairs) in enumerate(MATRIX):
        channels = {role:[] for role in original.SPECIALISTS}
        required = []
        offset = index % len(original.SPECIALISTS)
        for position,(metric,value,unit,condition,status) in enumerate(observations):
            role = original.SPECIALISTS[(offset+position)%len(original.SPECIALISTS)]
            source = original.PREFIX[role]+str(len(channels[role])+1)
            record = dict(zip(original.FIELDS,(source,target,metric,value,unit,condition,status)))
            channels[role].append(record)
            required.append(record)
        expected = sorted(sorted((required[a-1]['id'],required[b-1]['id'])) for a,b in positive_pairs)
        for role,rows in channels.items():
            rows.append({**rows[0],'id':original.PREFIX[role]+str(len(rows)+1),'subject':'adjacent '+target})
            rng.shuffle(rows)
        cases.append({'id':f'followup-{index+1:02d}','context':{'domain':domain,'target':target,'task':TASK},
                      'channels':channels,'expected':{'facts':sorted(required,key=lambda row:row['id']),'conflicts':expected}})
    return cases
