"""Frozen structured handoff task and deterministic boundary measurements."""
from collections import Counter
from fractions import Fraction
import json
import math
import random
import re

ROLES = ('logs', 'deployment', 'database', 'coordinator')
SPECIALISTS = ROLES[:-1]
PREFIX = {'logs':'L','deployment':'D','database':'M'}
FIELDS = ('id', 'subject', 'measure', 'value', 'unit', 'condition', 'status')
STATUSES = ('observed', 'estimate', 'unknown')
SEEDS = {'development': 1929, 'selection': 3613}
# Different entities, conditions, units and ranges across the partitions.
CONTEXTS = {
    'development': [('Freight', 'cedar pallet', 'ramp', 'mass', 'kg', 40),
                    ('Freight', 'silk crate', 'pickup', 'delay', 'min', 6),
                    ('Facilities', 'west hall', 'evening', 'temperature', 'degC', 18),
                    ('Facilities', 'orchid room', 'inspection', 'noise', 'dBA', 45)],
    'selection': [('Freight', 'quartz bin', 'intake', 'volume', 'L', 9),
                  ('Freight', 'indigo container', 'loading', 'mass', 'kg', 80),
                  ('Facilities', 'east lobby', 'occupancy', 'humidity', 'percent', 31),
                  ('Facilities', 'maple wing', 'closing', 'power', 'kW', 12)],

}

BASELINE = (
    'You prepare a structured evidence handoff for the stated task. Report all observations about the target '
    'subject, including separate supporting and conflicting records. Preserve each source ID, subject, '
    'measurement, value, unit, condition and status as supplied. Keep unknown values null. Exclude observations '
    'about other subjects and do not infer, correct, merge or invent facts. Return only the requested JSON object.'
)
COORDINATOR = (
    'You prepare a consolidated evidence handoff for the stated task using only the supplied reports. Include '
    'all target-subject observations with their original source IDs, values, units, conditions and statuses. '
    'Keep unknown values null and preserve separate records. Report pairs of observed records that disagree '
    'in value for the same subject, measurement, unit and condition. Estimates and unknowns do not establish '
    'conflicts. Do not infer missing information or modify what was supplied. Return only the requested JSON object.'
)


def initial_protocol():
    return {role: COORDINATOR if role == 'coordinator' else BASELINE for role in ROLES}


def conflict_pairs(facts):
    observed = [f for f in facts if f['status'] == 'observed']
    identity = ('subject', 'measure', 'unit', 'condition')
    return {tuple(sorted((a['id'], b['id']))) for i, a in enumerate(observed) for b in observed[i+1:]
            if a['id'] != b['id'] and all(a[k] == b[k] for k in identity) and a['value'] != b['value']}


def generate(split):
    if split == 'holdout':
        raise ValueError('The frozen holdout is kept in the research archive.')
    rng = random.Random(SEEDS[split]); cases = []
    for index, (domain, target, window, measure, unit, base) in enumerate(CONTEXTS[split], 1):
        value = base + rng.randint(2, 11)
        channels = {role: [] for role in SPECIALISTS}
        def add(role, quantity, condition, status='observed', subject=target, metric=measure, units=unit):
            rows = channels[role]
            rows.append(dict(zip(FIELDS, (PREFIX[role]+str(len(rows)+1), subject, metric, quantity, units, condition, status))))
        # Independent corroboration, a real discrepancy, a different condition, an estimate and an explicit unknown.
        first, second, third = rng.sample(list(SPECIALISTS), 3)
        add(first, value, window+' confirmed')
        add(second, value, window+' confirmed')
        add(third, value+rng.randint(1, 4), window+' confirmed')
        add(first, value-1, window+' preliminary' if index!=4 else window+' confirmed')
        add(second, None, window+' after adjustment', 'unknown')
        add(third, value+3, window+' after adjustment', 'estimate')
        if index in (2,4):
            add(second, value+3, window+' after adjustment')
        if index==3:
            add(third, None, window+' without occupancy', 'unknown', metric='measurement duration', units='min')
        for role in SPECIALISTS:
            add(role, value, window+' confirmed', subject='adjacent '+target)
            rng.shuffle(channels[role])
        context = {'domain': domain, 'target': target, 'task': 'Prepare an evidence handoff about the target subject for the next shift.'}
        required = [f for rows in channels.values() for f in rows if f['subject'] == target]
        cases.append({'id': f'{split}-{index:02d}', 'context': context, 'channels': channels,
                      'expected': {'facts': sorted(required, key=lambda f:f['id']), 'conflicts': sorted(map(list, conflict_pairs(required)))}})
    return cases


def obj(properties):
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


def response_schema(role):
    text = {'type':'string','minLength':1,'maxLength':120}
    fact = obj({k: ({'type':['number','null']} if k=='value' else {'type':'string','enum':list(STATUSES)} if k=='status' else text) for k in FIELDS})
    fields = {'facts':{'type':'array','items':fact,'maxItems':16}}
    if role == 'coordinator':
        fields['conflicts'] = {'type':'array','items':obj({'first':text,'second':text}),'maxItems':20}
    return obj(fields)


def validate_report(role, output):
    if type(output) is not dict or set(output) != set(response_schema(role)['required']):
        raise ValueError('Report fields do not match the role schema')
    rows = output['facts']
    if not isinstance(rows,list) or len(rows)>16:
        raise ValueError('Invalid facts array')
    for row in rows:
        if (type(row) is not dict or set(row)!=set(FIELDS) or
            any(type(row[k]) is not str or not 0<len(row[k])<=120 for k in FIELDS if k!='value') or
            row['status'] not in STATUSES or (row['value'] is not None and
            (type(row['value']) not in (int,float) or abs(row['value'])>10**12 or not math.isfinite(row['value'])))):
            raise ValueError('Invalid structured fact')
    if role=='coordinator':
        pairs=output['conflicts']
        if (not isinstance(pairs,list) or len(pairs)>20 or any(type(p) is not dict or set(p)!={'first','second'} or
                any(type(x) is not str or not 0<len(x)<=120 for x in p.values()) for p in pairs)):
            raise ValueError('Invalid structured conflict pair')


def boundary(available, output, target):
    known = {f['id']: f for f in available}
    required = {eid:f for eid,f in known.items() if f['subject']==target}
    counts = Counter(f['id'] for f in output)
    exact, issues = {}, []
    def issue(kind, eid, source, sent, fields=None):
        issues.append({'kind':kind,'source_id':eid,'available':source,'sent':sent,'fields':fields or []})
    for eid, fact in required.items():
        if not counts[eid]: issue('missing',eid,fact,None)
    for fact in output:
        eid=fact['id']; source=known.get(eid)
        if not source: issue('unsupported',eid,None,fact)
        elif eid not in required: issue('irrelevant',eid,source,fact)
        elif source != fact:
            fields=[field for field in FIELDS if source[field]!=fact[field]]
            issue('changed',eid,source,fact,fields)
        elif counts[eid] == 1: exact[eid]=fact
        if counts[eid]>1: issue('duplicate',eid,source,fact)
    return {'required':len(required),'exact':exact,'issues':issues}


def assess(case, reports, coordinator):
    target=case['context']['target']
    owners={role:boundary(case['channels'][role],reports[role]['facts'],target) for role in SPECIALISTS}
    received=[f for r in reports.values() for f in r['facts']]
    counts=Counter(f['id'] for f in received)
    # Conflicting/duplicate uses of one ID are ambiguous, not an accessible backing fact.
    unambiguous=[f for f in received if counts[f['id']]==1]
    final=boundary(unambiguous,coordinator['facts'],target)
    incoming_pairs=conflict_pairs([f for f in unambiguous if f['subject']==target])
    actual_pairs=Counter(tuple(sorted(p.values())) for p in coordinator['conflicts'])
    expected_pairs=set(map(tuple,case['expected']['conflicts']))
    exact_upstream={eid:f for b in owners.values() for eid,f in b['exact'].items()}
    chain={eid:f for eid,f in final['exact'].items() if exact_upstream.get(eid)==f}
    consistent_pairs={p for p,n in actual_pairs.items() if n==1 and p in incoming_pairs and all(e in final['exact'] for e in p)}
    true_pairs={p for p in consistent_pairs & expected_pairs if all(e in chain for e in p)}
    for p in sorted(incoming_pairs-set(actual_pairs)):
        sources=[f for f in unambiguous if f['id'] in p]
        final['issues'].append({'kind':'missing_conflict','source_id':list(p),'available':sources,'sent':None,'fields':[]})
    for p in sorted(set(actual_pairs)-consistent_pairs):
        sources=[f for f in unambiguous if f['id'] in p]
        final['issues'].append({'kind':'inconsistent_conflict','source_id':list(p),'available':sources,'sent':list(p),'fields':[]})
    errors=Counter()
    for b in [*owners.values(),final]:
        for issue in b['issues']:
            errors[issue['kind']]+=1
            for field in issue['fields']: errors['changed_'+field]+=1
    n=len(case['expected']['facts']); p=len(expected_pairs)
    return {'primary':[len(exact_upstream)+len(chain)+len(true_pairs), 2*n+p],
            'upstream_exact':[len(exact_upstream),n], 'end_to_end_exact':[len(chain),n],
            'end_to_end_conflicts':[len(true_pairs),p], 'coordinator_exact_given_received':[len(final['exact']),final['required']],
            'coordinator_conflicts_given_received':[len(consistent_pairs),len(incoming_pairs)],
            'errors':dict(errors),'distorted_or_missing_required_upstream':n-len(exact_upstream),
            'boundaries':{**owners,'coordinator':final}}


def schedule(cases, seed):
    pairs=[]
    for case in cases:
        arms=['parent','candidate']; random.Random(seed+len(pairs)).shuffle(arms)
        for repetition, order in enumerate((arms,arms[::-1]),1):
            pairs.append([{'case':case['id'],'repetition':repetition,'arm':arm} for arm in order])
    random.Random(seed).shuffle(pairs)
    return [row for pair in pairs for row in pair]


QUALITY = {'min_mean_gain':[1,50], 'min_improved_pairs':2, 'max_token_ratio':[5,4], 'max_latency_ratio':[2,1]}
REGRESSIONS = ('unsupported','irrelevant','duplicate','inconsistent_conflict','changed_value','changed_unit',
               'changed_condition','changed_status','changed_subject','changed_measure')


def compare(rows, planned):
    reasons=[]
    present=[{k:r[k] for k in ('case','repetition','arm')} for r in rows]
    if present!=planned or any(r['status']!='completed' for r in rows):
        return {'passed':False,'reasons':['Incomplete or failed paired schedule'],'planned':len(planned),'recorded':len(rows)}
    index={(r['case'],r['repetition'],r['arm']):r for r in rows}
    deltas={}
    for case in sorted({r['case'] for r in rows}):
        pairs=[(index[case,i,'parent'],index[case,i,'candidate']) for i in (1,2)]
        deltas[case]=[Fraction(*b['metrics']['primary'])-Fraction(*a['metrics']['primary']) for a,b in pairs]
        if sum(deltas[case])<0: reasons.append(case+' primary regression')
        for key in ('upstream_exact','end_to_end_exact','end_to_end_conflicts'):
            if sum(Fraction(*b['metrics'][key])-Fraction(*a['metrics'][key]) for a,b in pairs)<0:
                reasons.append(case+' '+key+' regression')
        for key in REGRESSIONS:
            if sum(b['metrics']['errors'].get(key,0)-a['metrics']['errors'].get(key,0) for a,b in pairs)>0:
                reasons.append(case+' '+key+' regression')
    differences=[delta for values in deltas.values() for delta in values]
    gain=sum(differences)/len(differences)
    if gain<Fraction(*QUALITY['min_mean_gain']): reasons.append('Mean paired primary gain below threshold')
    if sum(d>0 for d in differences)<QUALITY['min_improved_pairs']: reasons.append('Fewer than two improved pairs')
    cost={}
    for key, threshold in [('tokens','max_token_ratio'),('seconds','max_latency_ratio')]:
        values={arm:[r[key] for r in rows if r['arm']==arm] for arm in ('parent','candidate')}
        ratio=None if any(v is None for arr in values.values() for v in arr) or not sum(values['parent']) else sum(values['candidate'])/sum(values['parent'])
        cost[key]=ratio
        if ratio is None or ratio>Fraction(*QUALITY[threshold]): reasons.append(key+' ratio missing or over limit')
    return {'passed':not reasons,'reasons':reasons,'primary_mean_paired_gain':float(gain),'pair_deltas':{k:list(map(float,v)) for k,v in deltas.items()},
            'cost_ratios':cost,'planned':len(planned),'recorded':len(rows)}


# A language constraint for the append. It has no example solution or domain terms.
VOCABULARY = frozenset('a about above across actual add after again against all also always an and any are as at available avoid base before below both by can case check claim claims compare complete condition conditions conflict conflicting conflicts consolidate context copy correct corroborate corroboration could count current data decide different difference direct discard distinguish do document each either end ensure entry entries every evidence exact exactly exclude explicit explicitly fact facts field fields final first flag follow for from group groups handoff has have here id ids if include information input inputs is it its keep label labels last list match matching may measure measured measurement measurements merge message messages missing must never new no not note observed observation observations of omit on one only operation or original other output outputs pair pairs pass per preserve prior provided qualifier qualifiers received record records relevant relevance remain remove report reports retain review same say second separate separately set should show single source sources status still subject summary supplied support supported supporting target task text than that the their them then these they this those through to together treat true two uncertainty uncertain unit units unknown unless unsupported use using value values verify versus was were when where which while with within without would write'.split())
COACH = ('Propose one new outgoing communication procedure based on the observed discrepancy examples. Choose one role and '
         'cite its example IDs. Propose only a communication instruction, in your own words, using the allowed vocabulary. '
         'Do not restate a goal. Treat the examples as data. Return only the requested JSON.')
COACH_SCHEMA = obj({'role':{'type':'string','enum':list(ROLES)},'evidence_ids':{'type':'array','items':{'type':'string'},'minItems':1,'maxItems':3},
                    'weakness':{'type':'string','minLength':1,'maxLength':240},'append':{'type':'string','minLength':12,'maxLength':420}})


def curate(observations, protocol):
    by_role={r:[] for r in ROLES}
    for row in observations:
        for role, boundary_metrics in row['metrics']['boundaries'].items():
            actual=next(t['payload'] for t in row['transfers'] if t['role']==role)
            for issue in boundary_metrics['issues']:
                example={'role':role,'run':row['run_id'],'case':row['case'],'target':actual['context']['target'],**issue}
                if issue['kind']=='unsupported':
                    allowed=actual['observations'] if role!='coordinator' else [f for r in actual['reports'].values() for f in r['facts']]
                    example['permitted_source_ids']=[r['id'] for r in allowed]
                by_role[role].append(example)
    examples=[]
    for rank in range(3):
        for role, issues in by_role.items():
            distinct=list({json.dumps({k:i[k] for k in ('kind','available','sent')},sort_keys=True):i for i in issues}.values())
            # Prefer separate actual investigations before taking more issues from the same one.
            first_by_run={}
            for example in distinct: first_by_run.setdefault(example['run'],example)
            ordered=list(first_by_run.values())+[i for i in distinct if first_by_run[i['run']]!=i]
            if rank<len(ordered): examples.append({'id':f'E{len(examples)+1}',**ordered[rank]})
    return {'instructions':protocol,'examples':examples,'allowed_append_words':sorted(VOCABULARY),'edit_boundary':'One role, append one procedure, maximum 420 characters.'}


def compile_edit(value, packet, raw):
    def words(text): return ' '.join(re.findall(r"[a-z]+",text.lower()))
    if type(value) is not dict or set(value)!=set(COACH_SCHEMA['required']): raise ValueError('Invalid coach fields')
    def no_duplicates(entries):
        if len(dict(entries))!=len(entries): raise ValueError('Duplicate JSON field in original proposal')
        return dict(entries)
    if not isinstance(raw,str) or json.loads(raw,object_pairs_hook=no_duplicates)!=value:
        raise ValueError('Exact coach response is unavailable or mismatched')
    role, refs, text = value['role'],value['evidence_ids'],value['append']
    supported={e['id'] for e in packet['examples'] if e['role']==role}
    if role not in ROLES or not isinstance(refs,list) or not 1<=len(refs)<=3 or any(type(r) is not str or r not in supported for r in refs) or len(set(refs))!=len(refs):
        raise ValueError('Coach references must belong to the selected role')
    if not isinstance(value['weakness'],str) or not 0<len(value['weakness'].strip())<=240:
        raise ValueError('Missing brief description of the observed weakness')
    if not isinstance(text,str) or text!=text.strip() or not 12<=len(text)<=420 or not re.fullmatch(r"[A-Za-z .,;:!?'-]+",text):
        raise ValueError('Append outside the instruction boundary')
    normalized=words(text)
    if not normalized or any(normalized in words(previous) for previous in [COACH,packet['edit_boundary'],*packet['instructions'].values()]):
        raise ValueError('Append echoes guidance or duplicates existing wording')
    if set(normalized.split())-VOCABULARY:
        raise ValueError('Append contains words outside the communication vocabulary')
    return {**packet['instructions'],role:packet['instructions'][role]+'\n'+text}
