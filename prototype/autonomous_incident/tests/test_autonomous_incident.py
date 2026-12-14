"""Check mutually exclusive decisions, role packets, scoring, and real controller recursion offline."""
import json
import os
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.backends import ModelError, Reply
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.autonomous_incident import cli, coach, engine
from prototype.coach_context.tests.test_context import choice
from prototype.universal import evaluation, experience

FIXTURE_DECIDE = 'Compare recorded observations using their time order before choosing the main explanation.'
FIXTURE_REPORT = 'Cite the source references that support the time ordering used in the explanation.'


def fixture_proposal(packet,role):
    value = choice(packet,role)
    value.update(amendment={'decision_step':FIXTURE_DECIDE,'report_step':FIXTURE_REPORT},
                 mechanism='Test fixture combines timing with source-backed classification.')
    return {'decision':value}


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(engine,'test_receipt',return_value='fixture-receipt'):
            cls.frozen = engine.frozen_for(engine.EXPERIMENT)
        cls.history = engine.historical()
        cls.dev = experience.rows_at(engine.prior.EXPERIMENT/'cycles/05','development')
        cls.packet = coach.context.packet(engine.TASK,cls.dev,cls.frozen['baseline'],cls.history,cls.frozen)

    def test_valid_proposals_and_disjoint_abstention(self):
        packet = self.packet
        shapes = coach.schema(engine.TASK,packet)['properties']['decision']['anyOf']
        self.assertEqual(shapes[0]['required'],['action','reason'])
        self.assertEqual(shapes[0]['properties']['action']['enum'],['abstain'])
        self.assertEqual(shapes[1]['properties']['action']['enum'],['propose'])
        self.assertEqual(shapes[1]['properties']['target_example_ref']['enum'],list(packet['allowed_targets']))
        for role in engine.TASK.communication['roles']:
            proposal = fixture_proposal(packet,role)
            amended = coach.compile_edit(engine.TASK,proposal,packet,json.dumps(proposal),self.history)
            self.assertEqual([r for r,value in amended.items() if value!=packet['instructions'][r]],[role])
        abstain = {'decision':{'action':'abstain','reason':'Available records do not justify a change.'}}
        with self.assertRaisesRegex(ValueError,'^Coach abstained$'):
            coach.compile_edit(engine.TASK,abstain,packet,json.dumps(abstain),self.history)
        for invalid in ({'decision':{**abstain['decision'],'target_example_ref':next(iter(packet['allowed_targets']))}},
                        {'decision':{'action':'abstain','reason':'   '}}, {'decision':{'action':'abstain','reason':'x'*241}}):
            with self.assertRaisesRegex(ValueError,'Abstention requires'):
                coach.compile_edit(engine.TASK,invalid,packet,json.dumps(invalid),self.history)

    def test_context_keeps_every_eligible_role_and_selected_example(self):
        grown = {**self.frozen['baseline'],'coordinator':self.frozen['baseline']['coordinator']+'\n'+('a'*420+'\n')*9}
        development = deepcopy(self.dev)
        for row in development:
            transfer = row['transfers'][-1]
            refs = transfer['payload']['allowed_source_refs']
            transfer['raw_output']['evidence_assessment'] = [{'source_ref':ref,'explanation':'x'*240,
                'relevance':'relevant','evidence_role':'context'} for ref in refs]
            transfer['assessment_structure'] = {'status':'complete','expected_records':len(refs),'exactly_once_valid_refs':refs,
                'missing_or_invalid_refs':[],'duplicate_refs':[],'foreign_refs':[],'malformed_entries':0}
        packet = coach.context.packet(engine.TASK,development,grown,self.history,self.frozen)
        self.assertEqual({entry['role'] for entry in packet['allowed_targets'].values()},set(engine.TASK.communication['roles']))
        self.assertLessEqual(coach.request_size(engine.TASK,packet,self.frozen),24000)
        self.assertEqual(packet['instructions'],grown)
        wire = json.dumps(packet)
        for blocked in ('"expected"','selection-01','holdout-'):
            self.assertNotIn(blocked,wire)
        self.assertIn('evidence_assessment',packet['communication']['roles']['coordinator']['output_fields'])

    def test_extended_coordinator_reply_keeps_five_fields_visible_in_coach_context(self):
        row = next(r for r in self.dev if r['metrics']['category_correct']==0)
        evidence = next(e for e in engine.TASK.failure_evidence(row) if e['role']=='coordinator')
        source = evidence['input_as_dispatched']['allowed_source_refs'][0]
        evidence['output_as_returned'] = {'evidence_assessment':[{'source_ref':source,'explanation':'x'*220}]*6,
                                         **evidence['output_as_returned']}
        view = coach.compact_example({'id':'fixture',**evidence},48)
        self.assertIn('root_cause',view['response'])
        self.assertIn('evidence_ids',view['response'])
        self.assertIn('assessment_examples',view)

    def test_freeze_uses_manual_baseline_and_unchanged_gates(self):
        f = self.frozen
        self.assertEqual(f['manual_baseline']['origin'],'manual_research_baseline')
        self.assertEqual(f['quality'],evaluation.QUALITY)
        self.assertEqual(f['regressions'],list(evaluation.REGRESSIONS))
        self.assertEqual(f['policy']['total'],890)
        self.assertEqual(f['policy']['max_spend_usd'],'2.00')
        self.assertEqual(f['holdout_schedule'],[])
        self.assertEqual([len(s) for s in f['selection_schedules']],[16]*10)
        self.assertEqual(len(self.history),12)

    def test_first_selection_is_executed_in_next_cycle_and_abstention_seals(self):
        with TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='incident-autonomous-assessment-ten-cycle-') as tmp, patch.object(
                engine,'test_receipt',return_value='fixture-receipt'), patch.object(
                engine.adapter,'test_receipt',return_value='fixture-receipt'), patch.object(
                cli.commands.commands,'checked_test_receipt',return_value='fixture-receipt'), patch.dict(
                os.environ,{'OPENROUTER_API_KEY':'fixture-key','WANDB_API_KEY':'fixture-forge-key',
                            'WANDB_BASE_URL':'https://api.wandb.ai','WF_TRACE_SERVER_URL':''}), patch(
                'urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
            path = Path(tmp)
            path.rmdir()
            cli.commands.commands.prepare(path,'agent_lens')
            report = cli.commands.preflight(path)
            self.assertEqual(report['plan']['telemetry']['max_spans'],1780)
            self.assertEqual(report['new_inference_attempts'],0)
            _,f,_ = engine.runtime.load(path)
            backend = openrouter.OpenRouterBackend(**{key:f['settings'][key] for key in ('max_tokens','temperature','top_p',
                                                                                     'timeout','max_request_bytes','max_cost_usd')})
            cases = {row['context']['task']:row for row in f['development']+f['selection']}
            weaker = [row['id'] for row in f['selection'] if row['expected']['root']!='insufficient_evidence'][:2]
            coach_calls = []
            coordinators = []

            def complete(role,messages,payload,*,response_schema):
                if role=='prototype_coach':
                    self.assertEqual(json.loads(messages[1]['content']),payload)
                    self.assertIn('anyOf',response_schema['properties']['decision'])
                    coach_calls.append(payload)
                    value = (fixture_proposal(payload,'coordinator') if len(coach_calls)==1 else
                             {'decision':{'action':'abstain','reason':'No additional fixture amendment is justified.'}})
                elif len(coach_calls)==2:
                    raise ModelError('Fixture stop after demonstrating descendant and abstention')
                elif role=='coordinator':
                    coordinators.append((len(coach_calls),messages[0]['content']))
                    case = cases[payload['context']['task']]
                    expected = case['expected']
                    ids = payload['allowed_source_refs']
                    amended = FIXTURE_DECIDE in messages[0]['content']
                    defect = case['id'].startswith('development-') or (case['id'] in weaker and not amended)
                    root = 'insufficient_evidence' if defect else expected['root']
                    self.assertIn('evidence_assessment',response_schema['properties'])
                    value = {'source_refs':ids,'root_cause':root,'uncertainty':'unresolved' if root=='insufficient_evidence' else 'supported',
                             'evidence_ids':expected['required'],'relationships':[{'first':a,'second':b,'relation':'before'} for a,b in expected['before']],
                             'evidence_assessment':[{'source_ref':ref,'relevance':'relevant','evidence_role':'context',
                                                     'explanation':'Offline fixture assessment.'} for ref in ids]}
                else:
                    self.assertNotIn('evidence_assessment',response_schema['properties'])
                    value = {'source_refs':payload['allowed_source_refs']}
                now = utc_now()
                usage = {'prompt_tokens':90,'completion_tokens':30,'total_tokens':120}
                return Reply(value,usage,'fixture',{'raw_content':json.dumps(value),'seconds':.5,'started_at':now,'ended_at':now,
                                               'actual_cost_usd':'0.00008520'})

            with patch.object(backend,'complete',side_effect=complete):
                state = engine.runtime.execute(path,backend,approval=report['plan']['inference_fingerprint'])
            default = f['baseline_fingerprint']
            self.assertEqual([c['decision'] for c in state['cycles']],['selected','abstained','stopped'])
            self.assertEqual(state['lineage'],[default,state['cycles'][0]['selected']])
            self.assertEqual(state['counts'],{'agent':113,'coach':2})
            self.assertFalse((path/'holdout.lock').exists())
            self.assertEqual(coach_calls[1]['instructions']['coordinator'],coordinators[-1][1])
            self.assertIn(FIXTURE_DECIDE,coordinators[-1][1])
            self.assertTrue(any(row['selection']=='selected' for row in coach_calls[1]['experience']))
            quality = shared.read_json(path/'cycles/01/assessment-quality.json')
            self.assertEqual(quality['candidate']['complete_trials'],8)
            self.assertEqual(quality['candidate']['semantics'],'pending_human_review')


if __name__=='__main__':
    unittest.main()
