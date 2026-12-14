"""Schema guidance and structural scoring for the additional evidence field."""
from collections import Counter
from copy import deepcopy

FIELD = 'evidence_assessment'
REL = ('relevant','uncertain','irrelevant')
ROLES = ('trigger','mechanism','contributing_condition','symptom','counterevidence','context')
MAX_EXPLANATION = 240


def extend(original, delivered):
    schema = deepcopy(original)
    row = {'type':'object','properties':{
        'source_ref':{'type':'string','enum':list(delivered),
                      'description':'The exact ID of the received record being assessed.'},
        'relevance':{'type':'string','enum':list(REL),
                     'description':'Whether this record bears on the incident question, including uncertainty about relevance.'},
        'evidence_role':{'type':'string','enum':list(ROLES),
                         'description':'The record’s main evidentiary role. Use context for a background observation.'},
        'explanation':{'type':'string','minLength':1,'maxLength':MAX_EXPLANATION,
                       'description':'Briefly state how the record supports, weakens, or qualifies a diagnosis, or why it is irrelevant. Ground the explanation in the supplied record and preserve its time, scope, values and qualifiers.'}},
        'required':['source_ref','relevance','evidence_role','explanation'],'additionalProperties':False}
    field = {
        'type':'array','items':row,'minItems':len(delivered),'maxItems':len(delivered),
        'description':'First assess each received source record exactly once by its ID, including irrelevant records. Then generate source_refs, evidence_ids and relationships independently. Include only the records and links that support or qualify the final synthesis.'}
    schema['properties'] = {FIELD:field,**schema['properties']}
    schema['required'] = [FIELD,*schema['required']]
    return schema


def structural(value, delivered):
    entries = value.get(FIELD) if isinstance(value,dict) else None
    rows = entries if isinstance(entries,list) else []
    known = set(delivered)
    valid, invalid, foreign, ids = set(),0,[],Counter()
    for row in rows:
        if not isinstance(row,dict) or set(row) != {'source_ref','relevance','evidence_role','explanation'}:
            invalid += 1
            continue
        ref = row['source_ref']
        if not isinstance(ref,str):
            invalid += 1
            continue
        ids[ref] += 1
        if ref not in known:
            foreign.append(ref)
        text = row['explanation']
        if (row['relevance'] not in REL or row['evidence_role'] not in ROLES
            or not isinstance(text,str) or not text.strip() or len(text)>MAX_EXPLANATION):
            invalid += 1
        elif ref in known:
            valid.add(ref)
    exact = sorted(ref for ref in valid if ids[ref]==1)
    duplicate = sorted(ref for ref,count in ids.items() if count>1)
    return {'status':'complete' if isinstance(entries,list) and len(exact)==len(delivered)
            and not invalid and not foreign and not duplicate else 'incomplete',
            'present_as_array':isinstance(entries,list),'entries':len(rows),'expected_records':len(delivered),
            'exactly_once_valid_refs':exact,'missing_or_invalid_refs':sorted(known.difference(exact)),
            'duplicate_refs':duplicate,'foreign_refs':sorted(set(foreign)),'malformed_entries':invalid,
            'factual_consistency':'pending_human_review' if rows else 'unavailable'}
