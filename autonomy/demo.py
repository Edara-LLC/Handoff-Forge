"""SYNTHETIC fixtures only. This module is never imported by the live pathway.

Known answers, prewritten proposals, judgments and mock timing demonstrate state
transitions, not discovery, calibration, communication quality or model results.
"""
import copy
import itertools
import json
from pathlib import Path
import sys
from unittest.mock import patch

from handoffforge.backends import Reply
from handoffforge.contracts import CHANNELS, ROLES
from handoffforge.evidence import read_json, validate_dataset
from handoffforge.proposer_v34 import compile_proposal
from handoffforge.protocol import fingerprint
from . import controller as c
from . import evaluation as ev


def proposal_fixture(packet, number=1):
    # Explicit mock fixture; it is never a hint sent to a real coach.
    sys.path.insert(0, str(c.ROOT/'tests'))
    from test_proposer_v34 import fixture
    group = next(g for g in packet['groups'] if g['role'] == 'coordinator' and g['protocol_relation'] == 'selected_parent')
    value = fixture(packet, 'coordinator', group['id'])
    if group['kind'] == 'explanation_gap':
        value['prediction']['metric_id'] = 'explanation_sufficiency'
    value['procedure']['text'] += ' This synthetic procedure has ' + ('initial' if number == 1 else 'subsequent') + ' scope.'
    return value


def judgment_fixture(payload, status=None):
    status = status or payload.get('synthetic_gold_status', 'pass')
    if payload['task'] == 'purpose':
        quote = next(iter(payload['input']['reports']))['agent'] if 'reports' in payload['input'] else payload['input']['observations'][0]['id']
        output = payload['output'].get('summary') or 'agent'
        return {'checks': {key: {'verdict': status, 'reason': 'SYNTHETIC judgment; no semantic authority',
                                'input_quotes': [quote], 'output_quotes': [output]} for key in ev.PURPOSE}}
    summary = payload['diagnosis']['summary']
    ids = [o['id'] for channel in CHANNELS.values() for o in payload['case'][channel]]
    decision = {'verdict': 'pass', 'reason': 'SYNTHETIC rubric decision', 'source_ids': [ids[0]], 'output_quotes': [summary]}
    value = {'criteria': {rule['id']: copy.deepcopy(decision) for rule in payload['annotation']['explanation_rubric']},
             'facts': {fact['fact_id']: {'verdict': 'preserved', 'reason': 'SYNTHETIC preservation verdict',
                      'report_quotes': ['SYNTHETIC finding']} for fact in payload['annotation']['facts']},
             'failures': [], 'sweeps': {key: copy.deepcopy(decision) for key in ev.SWEEPS}}
    # Deliberate mock explanation gap, not an interpretation of a real trace.
    if status != 'pass' or 'baseline' in summary:
        value['criteria']['mechanism']['verdict'] = status if status != 'pass' else 'fail'
    optional = payload['annotation']['optional_context_ids'][0]
    if optional not in payload['diagnosis']['evidence_ids']:
        value['failures'].append({'category': 'citation_only_omission', 'stage': 'coordinator',
                    'reason': 'SYNTHETIC fixture: received optional ID absent from citations, not missing delivery',
                    'source_ids': [optional], 'output_quotes': [summary]})
    return value


def result_fixture(case, annotations, answers, *, candidate=True):
    reports = []
    for role in ROLES:
        reports.append({'agent': role, 'findings': [{'summary': 'SYNTHETIC finding: '+' '.join(str(v) for k,v in o.items() if k not in {'id','time'}),
                                                    'evidence_ids': [o['id']]} for o in case[CHANNELS[role]]],
                        'hypotheses': [], 'recommended_checks': []})
    optional = annotations[case['id']]['optional_context_ids'][0]
    ids = [o['id'] for channel in CHANNELS.values() for o in case[channel] if o['id'] != optional]
    diagnosis = {'root_cause': answers[case['id']]['root_cause'], 'confidence': .5,
                 'summary': 'SYNTHETIC '+('candidate' if candidate else 'baseline')+' explanation fixture; not real reasoning.',
                 'evidence_ids': ids, 'recommended_actions': ['SYNTHETIC proposed check'], 'uncertainty': ['SYNTHETIC limitation']}
    return {'reports': reports, 'diagnosis': diagnosis}


class MockBackend:
    name = 'synthetic-sandbox'
    is_model = False
    supports_schema = True

    def __init__(self, mode=None):
        self.model = read_json(c.ROOT/'configs/proposer-v34.json')['model']
        self.configuration = read_json(c.ROOT/'configs/proposer-v34.json')['settings']
        self.mode, self.calls, self.proposals, self.judges = mode, [], 0, 0
        self.cases, self.answers, annotations = validate_dataset()
        self.annotations = annotations['cases']

    def complete(self, role, messages, payload, **kwargs):
        self.calls.append({'role': role, 'payload': copy.deepcopy(payload)})
        if role == 'protocol_proposer':
            self.proposals += 1
            value = proposal_fixture(payload, self.proposals)
            if self.mode == 'invalid' or (self.mode == 'reject_then_select' and self.proposals == 1):
                value['source_anchor_ids'] = ['invented']
        elif role == 'sandbox_judge':
            self.judges += 1
            value = judgment_fixture(payload)
            if self.mode == 'disagree' and 'synthetic_gold_status' not in payload and self.judges % 2 == 0:
                value['checks']['task_transfer']['verdict'] = 'uncertain'
            if self.mode == 'calibration_fail' and 'synthetic_gold_status' in payload:
                value = judgment_fixture(payload, 'fail')
        else:
            case = next(case for case in self.cases if case['id'] == payload['incident']['id'])
            result = result_fixture(case, self.annotations, self.answers,
                        candidate=self.mode == 'no_improvement' or 'synthetic procedure has' in messages[0]['content'])
            value = result['diagnosis'] if role == 'coordinator' else next(r for r in result['reports'] if r['agent'] == role)
            if self.mode == 'contract_fail' and role == 'deployment':
                value = {'invalid': 'SYNTHETIC deliberate contract failure'}
        usage = {} if self.mode == 'missing_usage' else {'prompt_tokens': 50, 'completion_tokens': 50, 'total_tokens': 100}
        return Reply(value, usage, 'SYNTHETIC-'+str(len(self.calls)), {'raw_content': json.dumps(value), 'usage': usage,
                     'response_received': True, 'http_status': 200, 'finish_reason': 'stop', 'seconds': .01})


def calibration_fixture():
    seed = read_json(c.ROOT/'runs/milestone5/proposer-v34-20261203/frozen.json')
    candidate = compile_proposal(json.dumps(proposal_fixture(seed['packet'])), seed['packet'], seed['harness'])
    purpose = ev.purpose_payload(seed['packet'], candidate, seed['annotations'])
    case = seed['cases']['M2-D01']
    investigation = ev.run_payload(case, seed['annotations'][case['id']], result_fixture(case, seed['annotations'], seed['answers']))
    samples = []
    for task,payload in [('purpose',purpose),('investigation',investigation)]:
        for index,status in enumerate(['pass','fail','uncertain','fail'],1):
            value = copy.deepcopy(payload)
            value['synthetic_gold_status'] = status
            samples.append({'id':task+'-'+str(index),'payload':value,'gold':judgment_fixture(value)})
    return {'version':c.VERSION,'simulated':True,'independently_reviewed':False,'reviewer':'SYNTHETIC fixture, not a human',
            'method':'SYNTHETIC known labels, not actual calibration','reviewed_at':'SYNTHETIC',
            'source_artifact_sha256':{},'samples':samples}


def demonstrate(output):
    output = c.location(output)
    gold = output.parent/(output.name+'-synthetic-gold.json')
    c.require(not gold.exists(), 'Preserve previous mock gold')
    c.write(gold, calibration_fixture())
    c.prepare(output, simulated=True, calibration_path=gold)
    backend = MockBackend()
    # Mock timing is explicit, only for deterministic state/evaluation plumbing.
    ticks = itertools.count(0, .01)
    with patch('handoffforge.runner.time.perf_counter', side_effect=lambda: next(ticks)):
        state = c.run(output, backend, authorized=True, binding=fingerprint(read_json(output/'frozen-private.json')))
    return {'simulated':True,'real_inference_calls':0,'mock_attempts':len(backend.calls), 'status':state['status'],
            'cycles':[{'number':x['number'],'decision':x['decision'],'parent':x['parent'],'reasons':x['reasons']} for x in state['cycles']],
            'sandbox_selected':state['current'],'operational_selected':'V1','path':str(output),
            'warning':'Known-answer mock proposals/judgments/timing. This is not real autonomous discovery or improvement.'}
