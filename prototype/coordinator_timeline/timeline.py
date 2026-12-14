"""Order delivered record timestamps without interpreting observation text."""
from collections import Counter, defaultdict
from datetime import UTC, datetime
import re


FIELD = 'recorded_observation_timeline'
TIMESTAMP = re.compile(
    r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?'
    r'(?P<offset>Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?',
    re.ASCII,
)
SEMANTICS = (
    'Groups are ordered by recorded observation time. Records within a group share an instant '
    'and have no relative order. The original reports contain the full observations and original '
    'timestamps. Event times mentioned in descriptions, causal order, and unplaced records '
    'are not inferred by this view.'
)


def recorded_time(value):
    """Return a UTC instant or a reason it is unsafe to compare the timestamp."""
    if value is None or isinstance(value, str) and not value.strip():
        return None, 'missing_timestamp'
    match = TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None, 'malformed_timestamp'
    try:
        parsed = datetime.fromisoformat(value)
        if match['offset'] in (None, '-00:00'):
            return None, 'ambiguous_timezone'
        return parsed.astimezone(UTC), None
    except (ValueError, OverflowError):
        return None, 'malformed_timestamp'


def observations(reports):
    for specialist, report in reports.items():
        for observation in report['facts']:
            yield specialist, observation


def build(reports):
    """Index observations by source and specialist, retaining the original reports by reference."""
    groups = defaultdict(list)
    unplaced = []
    for specialist, observation in observations(reports):
        raw_time = observation.get('time')
        instant, issue = recorded_time(raw_time)
        entry = {'source_ref': observation['id'], 'specialist': specialist,
                 'recorded_time_as_delivered': raw_time}
        if issue:
            unplaced.append({**entry, 'reason': issue})
        else:
            groups[instant].append(entry)
    return {
        'semantics': SEMANTICS,
        'groups': [
            {'recorded_at_utc': instant.isoformat().replace('+00:00', 'Z'), 'observations': groups[instant]}
            for instant in sorted(groups)
        ],
        'unplaced_observations': unplaced,
    }


def shadow_validate(relations, reports):
    """Flag temporal claims in a separate view and preserve each original claim."""
    by_source = defaultdict(list)
    for _, observation in observations(reports):
        by_source[observation['id']].append(recorded_time(observation.get('time')))

    if not isinstance(relations, list):
        return {'retained': [], 'flagged': [{'index': None, 'reason': 'malformed_relationships'}],
                'issue_counts': {'malformed_relationships': 1}}

    retained, flagged = [], []
    for index, link in enumerate(relations):
        if (not isinstance(link, dict) or set(link) != {'first', 'second', 'relation'}
                or link['relation'] != 'before'
                or not all(isinstance(link[key], str) for key in ('first', 'second'))):
            flagged.append({'index': index, 'reason': 'malformed_relationship'})
            continue
        endpoints = (link['first'], link['second'])
        problems = {}
        for source in endpoints:
            readings = by_source.get(source, [])
            if not readings:
                problems[source] = 'source_not_delivered'
            elif len(readings) > 1:
                problems[source] = 'ambiguous_source_reference'
            elif readings[0][1]:
                problems[source] = readings[0][1]
        if problems:
            flagged.append({'index': index, 'reason': 'unavailable_temporal_evidence', 'endpoints': problems})
            continue
        first, second = (by_source[source][0][0] for source in endpoints)
        if first < second:
            retained.append(link)
        else:
            reason = 'equal_timestamp' if first == second else 'reversed_timestamp'
            flagged.append({'index': index, 'reason': reason})
    return {'retained': retained, 'flagged': flagged,
            'issue_counts': dict(Counter(item['reason'] for item in flagged))}
