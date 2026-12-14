"""Runtime contracts and authored case validation."""
from pathlib import Path

from prototype.benchmark import obj, schedule
from prototype.experiment import read_json, require

PACKAGE = Path(__file__).resolve().parent
DATA = PACKAGE / 'data'
SPECIALISTS = ('transaction', 'identity', 'history')
ROLES = (*SPECIALISTS, 'coordinator')
STATES = ('confirmed', 'suspected', 'unknown', 'insufficient_evidence')
FIELDS = ('id', 'claim', 'status', 'confidence', 'qualification')
ROLE_FOCUS = {
    'transaction': 'payment, ledger and settlement observations',
    'identity': 'identification, ownership and authorization observations',
    'history': 'previous activity and comparable records',
}
COMMON = (
    'Preserve the original source ID, claim, verification status, explicitly supplied confidence and qualification '
    'for every relevant record. Keep these attributes attached to their original claim. Preserve null confidence '
    'or qualification when none was supplied. Keep distinct sources separate when they differ and carry '
    'conditional wording with the claim it limits. Return only the structured records. Do not infer a final '
    'fraud classification or take any action on the accounts.'
)
PROTOCOL = {
    **{role: f'You are the {role.title()} Agent for a synthetic financial investigation. Use only your delivered '
       f'{focus}. Report the observations relevant to the investigation. {COMMON}' for role, focus in ROLE_FOCUS.items()},
    'coordinator': ('You are the Coordinator for a synthetic financial investigation. Consolidate the relevant '
                    'observations from the Transaction, Identity and History handoffs. Use only records in these '
                    f'handoffs. {COMMON}'),
}


def initial_protocol():
    return dict(PROTOCOL)


def response_schema(role):
    require(role in ROLES, 'Unknown uncertainty runtime role')
    observation = obj({
        'id': {'type': 'string', 'minLength': 1, 'maxLength': 48},
        'claim': {'type': 'string', 'minLength': 1, 'maxLength': 340},
        'status': {'type': 'string', 'enum': list(STATES)},
        'confidence': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 100},
        'qualification': {'type': ['string', 'null'], 'minLength': 1, 'maxLength': 260},
    })
    return obj({'facts': {'type': 'array', 'items': observation, 'maxItems': 12}})


def validate_record(record):
    require(isinstance(record, dict) and set(record) == set(FIELDS), 'Record fields do not match the uncertainty contract')
    for field, bound in (('id', 48), ('claim', 340)):
        require(isinstance(record[field], str) and 0 < len(record[field]) <= bound and bool(record[field].strip()),
                f'Invalid {field} in observation')
    require(record['status'] in STATES, 'Unknown verification status')
    confidence, condition = record['confidence'], record['qualification']
    require(confidence is None or type(confidence) is int and 0 <= confidence <= 100, 'Invalid numerical confidence')
    require(condition is None or isinstance(condition, str) and 0 < len(condition) <= 260 and bool(condition.strip()),
            'Invalid qualification')


def validate_report(role, output):
    require(role in ROLES and isinstance(output, dict) and set(output) == {'facts'}, 'Invalid role report')
    require(isinstance(output['facts'], list) and len(output['facts']) <= 12, 'Report must contain a bounded list of records')
    for record in output['facts']:
        validate_record(record)


def dataset_path(split):
    require(split in ('development', 'selection', 'holdout'), 'Unknown dataset split')
    return DATA / ('holdout-private.json' if split == 'holdout' else f'{split}.json')


def generate(split):
    cases = read_json(dataset_path(split))
    require(len(cases) == 4 and len({case['id'] for case in cases}) == len(cases), 'Expected four distinct cases')
    for case in cases:
        require(set(case) == {'id', 'context', 'channels'} and case['id'].startswith(split+'-')
                and set(case['context']) == {'title', 'task'} and set(case['channels']) == set(SPECIALISTS),
                'Malformed synthetic case')
        require(all(0 < len(case['channels'][role]) <= 4 for role in SPECIALISTS), 'Empty or oversized specialist channel')
        records = [record for role in SPECIALISTS for record in case['channels'][role]]
        require(len(records) == len({r['id'] for r in records}) and len(records) <= 12, 'Duplicate or excessive source observations')
        for record in records:
            validate_record(record)
    return cases


def references(cases):
    """Every task-scoped authored observation is a private canonical evaluation row."""
    return {case['id']: {row['id']: {'owner': role, **row} for role, rows in case['channels'].items() for row in rows}
            for case in cases}
