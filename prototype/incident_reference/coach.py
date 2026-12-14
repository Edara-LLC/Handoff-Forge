"""Ground proposals in recorded evidence flow and use separate reference namespaces."""
from copy import deepcopy
import json

from handoffforge.protocol import fingerprint
from prototype import benchmark
from prototype.incident import coach as previous_coach
from . import interface

POLICY = 'structured-incident-reference-1'
ABSTAIN = previous_coach.ABSTAIN
RENAME = {'evidence_ids':'development_example_refs','reviewed_attempt_ids':'reviewed_prior_attempt_refs',
          'prior_attempt':'prior_attempt_ref'}
FIELDS = {RENAME.get(key,key):value for key,value in previous_coach.SCHEMA['properties'].items()}
SCHEMA = benchmark.obj({
    **FIELDS,
    'development_example_refs':{**FIELDS['development_example_refs'],
                                'description':'DEV references from the selected role, for observed evidence.'},
    'reviewed_prior_attempt_refs':{**FIELDS['reviewed_prior_attempt_refs'],
                                   'description':'ATT references for prior proposals only. Empty when none are listed.'},
    'prior_attempt_ref':{**FIELDS['prior_attempt_ref'],
                         'description':'Exact ATT reference for the previous mechanism being refined, or empty.'},
})
COACH = (
    'Choose one eligible role and propose one reusable procedure for improving its outgoing evidence communication. '
    'Use the exact development contrasts to distinguish an omitted source, invalid identity, relationship error, '
    'or downstream synthesis mistake. Use only that role’s listed inputs, outputs, and capabilities. '
    'The harness resolves selected references automatically; agents cannot create observations, collect diagnostics, '
    'modify instrumentation, query systems or configure other roles. Do not propose an incident-specific repair. '
    'Explain the weakness, hypothesis, mechanism and rationale, what it preserves, the predicted change in one '
    'listed observable, and a regression risk. Inspect the role’s complete instruction and the prior mechanisms. '
    'Explain what materially differs, or justify refinements using an explicitly identified prior attempt and new '
    'development evidence. Admit uncertainty and abstain if no worthwhile change is supported. '
    'Use development_example_refs only for DEV IDs in the selected role’s allowed list. Use '
    'reviewed_prior_attempt_refs for exactly the ATT IDs in that role’s allowed list, or [] if none. '
    'For a refinement put its precise ATT reference in prior_attempt_ref. Use an empty string when no prior attempt '
    'applies. Never put source record IDs into either reference list. For abstention set role, approach and '
    'prediction_metric to none, leave both reference lists and all text fields except rationale empty, '
    'and give your reason in rationale. Return only the requested JSON.'
)


def aliases(records):
    return [{**r,'attempt_id':'ATT-'+r['attempt_id'],'policy':previous_coach.POLICY}
            for r in records if r['attempt_id'] and r['policy']==POLICY]


def contrasts(observations):
    seen_cases, by_role = set(), {role:0 for role in interface.ROLES}
    options = []
    for run in observations:
        if run['arm']!='development' or run['case'] not in {'development-'+key for key in interface.DEVELOPMENT_IDS}:
            raise ValueError('Only frozen development records may reach the coach')
        transfers = {t['role']:t for t in run['transfers']}
        downstream = transfers.get('coordinator',{}).get('payload',{}).get('reports',{})
        for role,transfer in transfers.items():
            boundary = run.get('metrics',{}).get('boundaries',{}).get(role,{})
            failures = (transfer.get('reference_check',{}).get('issues',[]) + boundary.get('issues',[]))
            if not failures:
                continue
            issue = failures[0]
            exact = issue.get('available')
            if exact is None:
                payload = transfer['payload']
                exact = (payload.get('observations') or
                         [rec for report in payload.get('reports',{}).values() for rec in report['facts']])
            received = downstream.get(role) if role!='coordinator' else transfer.get('output')
            options.append({'role':role,'case':run['case'],'run':run['run_id'],
                            'kind':issue['kind'],'source_id':issue.get('source_id',issue.get('ref')),
                            'authorized_source':exact,'actual_response':transfer.get('raw_output'),
                            'discrepancy':issue,'downstream_handoff':received,
                            'permitted_source_ids':transfer['payload']['allowed_source_refs']})
    selection = []
    while options and len(selection)<8:
        index = min(range(len(options)),key=lambda i:(by_role[options[i]['role']],
                    options[i]['case'] in seen_cases,options[i]['case'],options[i]['role']))
        item = options.pop(index)
        if by_role[item['role']]>=2:
            continue
        by_role[item['role']] += 1
        seen_cases.add(item['case'])
        selection.append({'id':f'DEV-{len(selection)+1}',**item})
    return selection


def curate(observations,instructions,records,previous,frozen):
    parent = fingerprint(instructions)
    history = [r for r in aliases(records) if frozen['simulated'] or r['evidence_origin']=='genuine_execution']
    history.sort(key=lambda r:(r['parent']!=parent,r['evaluation']!='complete',-r['cycle']))
    examples = contrasts(observations)
    packet = {'instructions':instructions,'examples':examples,
              'experience':[previous_coach.feedback(row,parent) for row in history[:4]],
              'edit_boundary':previous_coach.EDIT_BOUNDARY,
              'role_contracts':{role:{'inputs':('Task and its assigned source observations with allowed source IDs.'
                                              if role!='coordinator' else 'Task and the three resolved reports with allowed IDs.'),
                                      'output_fields':interface.response_schema(role,[])['required'],
                                      'capabilities':'Select and reason over supplied information. No tools or external actions.'}
                                for role in interface.ROLES},
              'observables':list(previous_coach.OBSERVABLES)}

    def bounds():
        packet['allowed_references'] = {role:{
            'development_example_refs':[row['id'] for row in examples if row['role']==role],
            'reviewed_prior_attempt_refs':[row['attempt_id'] for row in packet['experience'] if row['role']==role],
        } for role in interface.ROLES}
        # Compute bytes with the actual system instruction and schema.
        prior = {'model':frozen['model'],'messages':[{'role':'system','content':COACH},
                 {'role':'user','content':json.dumps(packet,ensure_ascii=False)}],
                 'response_format':previous_coach.json_response_format('prototype_coach',SCHEMA),
                 'max_tokens':frozen['policy']['max_output_tokens'],
                 'temperature':frozen['settings']['temperature'],'top_p':frozen['settings']['top_p']}
        return len(json.dumps(prior).encode())

    while bounds()>frozen['policy']['max_request_bytes'] and len(examples)>1:
        examples.pop()
    if examples and bounds()>frozen['policy']['max_request_bytes']:
        raise ValueError('Coach contrasts exceed the frozen byte budget')
    return packet


def compile_edit(value,packet,raw,records):
    def unique(entries):
        data = dict(entries)
        if len(data)!=len(entries):
            raise ValueError('Duplicate JSON field in original proposal')
        return data

    if type(value) is not dict or set(value)!=set(SCHEMA['required']):
        raise ValueError('Invalid reference coach fields')
    if not isinstance(raw,str) or json.loads(raw,object_pairs_hook=unique)!=value:
        raise ValueError('Exact raw proposal does not match the parsed object')
    translated = {key:value[RENAME.get(key,key)] for key in previous_coach.SCHEMA['required']}
    for field in previous_coach.TEXT_LIMITS.keys()-{'prior_attempt'}:
        if isinstance(translated[field],str):
            translated[field] = translated[field].strip()
    role = translated['role']
    if translated['action']=='propose' and role in interface.ROLES:
        allowed = packet['allowed_references'][role]
        refs = translated['evidence_ids']
        if (not isinstance(refs,list) or not refs or any(not isinstance(ref,str) or
                ref not in allowed['development_example_refs'] for ref in refs)):
            raise ValueError('Development example references must be allowed DEV IDs for the chosen role')
        reviewed = translated['reviewed_attempt_ids']
        if (not isinstance(reviewed,list) or not all(isinstance(ref,str) for ref in reviewed) or
                set(reviewed)!=set(allowed['reviewed_prior_attempt_refs'])):
            raise ValueError('Prior attempt acknowledgment must match the allowed ATT IDs for the chosen role')
        mechanism = translated['mechanism']
        if isinstance(mechanism,str) and translated['approach']=='new' and any(
                r['role']==role and isinstance(r['mechanism'],str) and
                previous_coach.normalize(r['mechanism'])==previous_coach.normalize(mechanism)
                for r in packet['experience']):
            raise ValueError('New mechanism repeats a previously listed mechanism')
    elif translated['action']=='abstain':
        if translated['prior_attempt']:
            raise ValueError('Abstention cannot reference a prior mechanism')
    return previous_coach.compile_edit(translated,packet,json.dumps(translated),aliases(records))
