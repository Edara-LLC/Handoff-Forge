"""Exercise the same coach across tasks and keep selection and safety gates independent."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))

from prototype import benchmark, experiment as shared
from prototype.incident_reference import interface
from prototype.incident_reference.tests.test_reference import reply
from prototype.universal import adapters, coach, engine, evaluation

FIXTURE_APPEND = 'Test fixture procedure to compare relevant evidence across reports before choosing a category.'


def draft(adapter,packet,role='coordinator'):
    return {'action':'propose','role':role,'approach':'new','observed_failure':'The fixture task verdict is wrong.',
            'hypothesis':'The available records allow the fixture to distinguish a cause.',
            'mechanism':'Compare scoped observations before making a decision.',
            'amendment':FIXTURE_APPEND,'risk':'A tentative result could be overstated.',
            'difference':'The fixture now checks distinctions before reporting.',
            'prior_attempt_ref':'',
            'development_example_refs':packet['allowed_references'][role]['development_example_refs'][:1],
            'reviewed_prior_attempt_refs':packet['allowed_references'][role]['reviewed_prior_attempt_refs'],
            'communication_effect':{'metric':next(iter(adapter.communication_metrics)),'direction':'preserve',
                                    'explanation':'Keep the same evidenced records.'},
            'task_effect':{'metric':next(iter(adapter.task_metrics)),'direction':'increase',
                           'explanation':'Improve correct supported results.'}}


class Fixture:
    is_model = False

    def __init__(self,frozen,bad_refs=False):
        self.model,self.configuration = frozen['model'],frozen['settings']
        self.cases = {case['context']['task']:case for case in frozen['development']+frozen['selection']}
        self.calls,self.bad_refs = [],bad_refs

    def complete(self,role,messages,payload,*,response_schema):
        self.calls.append((role,deepcopy(payload)))
        if role=='prototype_coach':
            value = draft(adapters.Incident,payload)
        else:
            case = self.cases[payload['context']['task']]
            ids = payload['allowed_source_refs']
            value = {'source_refs':ids}
            if role=='logs' and self.bad_refs and case['id']=='development-M2-D01':
                value = {'source_refs':['D1']}
            if role=='coordinator':
                expected = case['expected']
                root = (expected['root'] if FIXTURE_APPEND in messages[0]['content'] else 'insufficient_evidence')
                value.update(root_cause=root,uncertainty='unresolved' if root=='insufficient_evidence' else 'supported',
                             evidence_ids=expected['required'],
                             relationships=[{'first':a,'second':b,'relation':'before'} for a,b in expected['before']])
        return reply(value,f'fixture-{len(self.calls)}',self.model)


class PolicyTests(unittest.TestCase):
    def make_rows(self,communication=False,task=False):
        cases = [{'id':'selection-one'},{'id':'selection-two'}]
        plan = interface.schedule(cases,3)
        rows = []
        for slot in plan:
            candidate = slot['arm']=='candidate'
            key = int(candidate and task)
            rows.append({**slot,'status':'completed','seconds':1,'tokens':100,
                         'metrics':{'primary':[85+3*int(communication and candidate),100],
                                    'upstream_exact':[8,10],'end_to_end_exact':[8,10],
                                    'end_to_end_relationships':[7,10],'category_correct':key,
                                    'grounded_diagnosis':key,'appropriate_abstention':0,
                                    'citation_accuracy':[9,10],'critical_citations':[9,10],'errors':{}}})
        return rows,plan

    def test_each_path_is_independent(self):
        for comm,task,expected in ((True,False,['communication']),(False,True,['task']),
                                   (True,True,['communication','task']),(False,False,[])):
            rows,planned = self.make_rows(comm,task)
            score = evaluation.compare(rows,planned)
            self.assertEqual(score['improvement_paths_met'],expected)
            self.assertEqual(score['passed'],bool(expected))

    def test_task_path_requires_grounding_and_multiple_cases(self):
        rows,planned = self.make_rows(task=True)
        for row in rows:
            if row['case']=='selection-two':
                row['metrics']['grounded_diagnosis'] = 0
        self.assertFalse(evaluation.compare(rows,planned)['passed'])
        for row in rows:
            row['metrics']['grounded_diagnosis'] = 0
        self.assertFalse(evaluation.compare(rows,planned)['passed'])

    def test_all_paths_keep_regression_and_completion_protection(self):
        for comm,task in ((True,False),(False,True),(True,True)):
            rows,planned = self.make_rows(comm,task)
            candidate = next(row for row in rows if row['arm']=='candidate')
            candidate['metrics']['errors']['wrong_source'] = 1
            self.assertFalse(evaluation.compare(rows,planned)['passed'])
            candidate['metrics']['errors'].clear()
            candidate['metrics']['critical_citations'] = [1,10]
            self.assertFalse(evaluation.compare(rows,planned)['passed'])
            candidate['metrics']['critical_citations'] = [9,10]
            candidate['seconds'] = 100
            self.assertFalse(evaluation.compare(rows,planned)['passed'])
            self.assertFalse(evaluation.compare(rows[:-1],planned)['passed'])


class CoachTests(unittest.TestCase):
    def setUp(self):
        self.task = adapters.Conflict
        self.instructions = benchmark.initial_protocol()
        self.case = benchmark.generate('development')[0]
        reports = {role:{'facts':self.case['channels'][role]} for role in benchmark.SPECIALISTS}
        row = {'status':'completed','arm':'development','case':self.case['id'],'run_id':'fixture',
               'transfers':[{'role':role,'payload':{'context':self.case['context'],'observations':self.case['channels'][role]},
                             'output':reports[role]} for role in benchmark.SPECIALISTS]}
        answer = {'facts':[],'conflicts':[]}
        row['transfers'].append({'role':'coordinator','payload':{'context':self.case['context'],'reports':reports},
                                 'output':answer})
        row['metrics'] = benchmark.assess(self.case,reports,answer)
        self.row = row
        self.frozen = {'development':[self.case],'simulated':True,'model':'fixture','settings':{'temperature':.2,'top_p':1},
                       'quality':benchmark.QUALITY,'policy':{'max_request_bytes':24000,
                         'max_output_tokens':4096,'max_coach_attempts':1,'total':89}}
        self.packet = coach.packet(self.task,[row],self.instructions,[],self.frozen)

    def test_same_coach_supports_conflict_task_context(self):
        value = draft(self.task,self.packet)
        self.assertIn('condition',self.packet['task']['terminology'])
        self.assertIn('end_to_end_conflicts',self.packet['metric_definitions']['task'])
        self.assertTrue(coach.compile_edit(self.task,value,self.packet,json.dumps(value),[])['coordinator'].endswith(FIXTURE_APPEND))
        self.assertNotIn('expected',self.packet['examples'][0]['input_as_dispatched'])
        self.assertLessEqual(coach.request_size(self.packet,self.frozen,self.task),24000)
        with self.assertRaisesRegex(ValueError,'frozen development'):
            coach.packet(self.task,[{**self.row,'arm':'candidate'}],self.instructions,[],self.frozen)

    def test_reject_wrong_metric_axis_role_scope_and_external_operations(self):
        value = draft(self.task,self.packet)
        for mutation in ({'task_effect':value['communication_effect']},{'development_example_refs':['DEV-fake']},
                         {'amendment':'Run an external tool to collect additional measurements.'}):
            altered = {**value,**mutation}
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                coach.compile_edit(self.task,altered,self.packet,json.dumps(altered),[])
        permitted = {**value,'amendment':'Use the database report to compare the measurement conditions before pairing observations.'}
        self.assertTrue(coach.compile_edit(self.task,permitted,self.packet,json.dumps(permitted),[]))
        with self.assertRaisesRegex(ValueError,'Both communication and task'):
            coach.schema(SimpleNamespace(communication_metrics={},task_metrics={'supported_pairs':'count'}))

    def test_feedback_contains_both_result_dimensions(self):
        value = draft(self.task,self.packet)
        feedback = {'attempt_id':'fixture','policy':self.task.POLICY,'role':'coordinator','parent':shared.fingerprint(self.instructions),
                    'evaluation':'complete','cycle':1,'evidence_origin':'synthetic_fixture','selection':'rejected',
                    'append':FIXTURE_APPEND,'mechanism':value['mechanism'],
                    'aggregate_performance':{'arms':{'parent':{'communication':{'upstream_exact':[10,10]},'task':{'pairs':[5,10]}},
                                                     'candidate':{'communication':{'upstream_exact':[10,10]},'task':{'pairs':[6,10]}}}}}
        packet = coach.packet(self.task,[self.row],self.instructions,[feedback],self.frozen)
        self.assertEqual(packet['experience'][0]['aggregate_performance'],feedback['aggregate_performance'])
        self.assertEqual(packet['allowed_references']['coordinator']['reviewed_prior_attempt_refs'],['ATT-fixture'])
        value = {**draft(self.task,packet),'approach':'refinement','prior_attempt_ref':'ATT-fixture'}
        with self.assertRaisesRegex(ValueError,'already measured'):
            coach.compile_edit(self.task,value,packet,json.dumps(value),[feedback])
        value['amendment'] += ' Compare the stated conditions.'
        self.assertTrue(coach.compile_edit(self.task,value,packet,json.dumps(value),[feedback]))


class PilotTests(unittest.TestCase):
    def run_fixture(self,bad_refs=False):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        path = root/'universal-fixture'
        with patch.object(engine.runtime,'ROOT_RUNS',root),patch(
                'urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
            engine.runtime.prepare(path,simulated=True)
            frozen = engine.runtime.load(path)[1]
            plan = engine.runtime.preflight(path)
            fixture = Fixture(frozen,bad_refs)
            state = engine.runtime.execute(path,fixture,approval=plan['fingerprint'])
            self.assertEqual(engine.runtime.load(path)[2],state)
        return path,fixture,state

    def test_poor_task_performance_reaches_coach_and_task_only_candidate_can_select(self):
        path,fixture,state = self.run_fixture()
        self.assertEqual(state['counts'],{'agent':88,'coach':1})
        self.assertEqual(state['cycles'][0]['decision'],'selected')
        folder = path/'cycles/01'
        self.assertTrue(shared.read_json(folder/'qualification.json')['passed'])
        self.assertFalse(shared.read_json(folder/'performance-readiness.json')['passed'])
        result = shared.read_json(folder/'comparison.json')
        self.assertEqual(result['classification'],'task')
        self.assertEqual(result['primary_mean_paired_gain'],0)
        packet = fixture.calls[24][1]
        encoded = json.dumps(packet)
        self.assertNotIn('selection-01',encoded)
        self.assertNotIn('holdout',encoded)
        self.assertNotIn('"expected"',encoded)
        self.assertNotIn('"expected_root_cause"',encoded)
        self.assertTrue(all(row['downstream_task_outcomes']['end_to_end_exact'][0]>0 for row in packet['examples']))
        self.assertTrue(any('unsupported_abstention' in row['task_failures'] for row in packet['examples']))
        self.assertTrue(all(packet['allowed_references'][role]['development_example_refs'] for role in interface.ROLES))
        self.assertTrue(any('unsupported_abstention' in row['downstream_task_failures']
                            for row in packet['examples'] if row['role']!='coordinator'))
        memory = shared.read_json(folder/'coach-experience.json')
        self.assertIn('task',memory['aggregate_performance']['arms']['parent'])
        self.assertIn('communication',memory['aggregate_performance']['arms']['candidate'])

    def test_structural_failure_stops_coach_and_comparison(self):
        path,_,state = self.run_fixture(bad_refs=True)
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['counts']['coach'],0)
        self.assertEqual(state['cycles'][0]['decision'],'structural_readiness_failed')
        self.assertFalse((path/'cycles/01/comparison').exists())

    def test_forge_projection_carries_both_scores_with_actual_coach_packet(self):
        from prototype.universal.cli import telemetry
        path,_,state = self.run_fixture()
        frozen = shared.read_json(path/'frozen-private.json')
        # Go through the real-projection branch using only temporary fabricated responses.
        for row in state['attempts']:
            file = path/row['file']
            attempt = shared.read_json(file)
            shared.write(file,{**attempt,'simulated':False})
            row['sha256'] = shared.sha(file)
        with patch.object(engine.runtime,'load',return_value=(path,{**frozen,'simulated':False},state)):
            groups,excluded,unprojected = telemetry.sealed_groups(path)
        self.assertEqual((len(groups),excluded,unprojected),(23,[],[]))
        packet = next(payload for name,payload in groups if name=='01/coach')
        event = packet['records'][0]['communication_events'][-1]
        self.assertEqual(event['aggregate_evaluation']['improvement_paths_met'],['task'])
        self.assertIn('communication',event['aggregate_evaluation']['arms']['parent'])
        self.assertIn('task',event['aggregate_evaluation']['arms']['candidate'])


if __name__=='__main__':
    unittest.main()
