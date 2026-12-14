"""Classify raw chronology without changing the evaluator or the model reply."""
from collections import Counter

from prototype.incident.task import moment

INVALID = ('reversed_timestamp','equal_timestamp','duplicate','endpoint_not_retained','unknown_endpoint','malformed')
MISSING = ('missing_with_retained_endpoints','missing_after_coordinator_omission','missing_before_coordinator')


def classify(relations, received, retained):
    """Use precisely recorded times, leaving valid original relations in their saved order."""
    raw = relations if isinstance(relations,list) else []
    counts = Counter()
    valid = []
    seen = set()
    flagged = []
    for link in raw:
        if (not isinstance(link,dict) or set(link)!={'first','second','relation'} or link['relation']!='before'
            or not all(isinstance(link[field],str) for field in ('first','second'))):
            counts['malformed'] += 1
            flagged.append({'kind':'malformed','relationship':link})
            continue
        first,second = pair = (link['first'],link['second'])
        if not {first,second}<=received.keys():
            problem = 'unknown_endpoint'
        elif not {first,second}<=retained:
            problem = 'endpoint_not_retained'
        elif pair in seen:
            problem = 'duplicate'
        else:
            a,b = moment(received[first]['time']),moment(received[second]['time'])
            problem = 'reversed_timestamp' if a>b else 'equal_timestamp' if a==b else None
        if problem:
            counts[problem] += 1
            issue = {'kind':problem,'relationship':link}
            if {first,second}<=received.keys():
                issue['recorded_times'] = [received[first]['time'],received[second]['time']]
            flagged.append(issue)
        else:
            seen.add(pair)
            valid.append(link)
    if not isinstance(relations,list):
        counts['malformed'] += 1
    return valid,counts,flagged


def compare(case,payload,value):
    """Return counts and raw invalid examples. Keep the private relationship list local."""
    received = {row['id']:row for report in payload['reports'].values() for row in report['facts']}
    canonical = {row['id']:row for channel in case['channels'].values() for row in channel}
    exact_delivered = {ref for ref,row in received.items() if row==canonical.get(ref)}
    raw_selected = value.get('source_refs')
    selected = {ref for ref in raw_selected if isinstance(ref,str)} if isinstance(raw_selected,list) else set()
    valid, invalid, examples = classify(value.get('relationships'),received,selected)
    expected = {tuple(pair) for pair in case['expected']['before']}
    good = {(link['first'],link['second']) for link in valid}
    credited = {pair for pair in expected & good if set(pair)<=exact_delivered}
    missing = Counter()
    for first,second in expected-credited:
        if not {first,second}<=exact_delivered:
            kind = 'missing_before_coordinator'
        elif not {first,second}<=selected:
            kind = 'missing_after_coordinator_omission'
        else:
            kind = 'missing_with_retained_endpoints'
        missing[kind] += 1
    return {'emitted':len(value['relationships']) if isinstance(value.get('relationships'),list) else 0,
            'valid':len(valid),'valid_additional':len(good-expected),'required_covered':len(credited),'required_total':len(expected),
            'invalid':{key:invalid[key] for key in INVALID},'missing':{key:missing[key] for key in MISSING},
            'invalid_examples':examples}
