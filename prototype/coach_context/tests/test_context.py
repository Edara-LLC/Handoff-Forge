"""Replay the real failed packets and verify the one-call staging boundary offline."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from prototype import experiment as shared
from prototype.coach_context import cli, context
from prototype.incident_reference.tests.test_reference import reply
from prototype.universal import adapters, experience

TASK = adapters.Incident
DECIDE = 'Compare the reported observations against their stated timing before describing a pattern.'
REPORT = 'Select the source IDs that support the documented pattern.'


def choice(packet,role='logs'):
    target = next(key for key,value in packet['allowed_targets'].items() if value['role']==role)
    return {'action':'propose','target_example_ref':target,'approach':'new',
            'reviewed_prior_attempt_refs':packet['allowed_references'][role]['reviewed_prior_attempt_refs'],
            'observed_failure':'The fixture records an unresolved downstream outcome.',
            'hypothesis':'The source order is useful for distinguishing conditions.',
            'mechanism':'Compare relevant timing and retain the supporting source references.',
            'amendment':{'decision_step':DECIDE,'report_step':REPORT},
            'risk':'Timing alone may not distinguish competing explanations.',
            'difference':'The fixture uses observation timing as a check.',
            'prior_attempt_ref':'',
            'communication_effect':{'metric':'upstream_exact','direction':'preserve','explanation':'Preserve source fidelity.'},
            'task_effect':{'metric':'grounded_diagnosis','direction':'increase','explanation':'Deliver better grounded conclusions.'}}


class ContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proof,cls.parent,cls.history,cls.packet,cls.frozen = cli.checked_archive()

    def test_replays_all_five_recorded_requests_with_role_coverage(self):
        d,f,state,_ = cli.prior.commands.load_plan(cli.ORIGIN)
        historical = cli.prior.historical()
        for row in state['cycles']:
            folder = d/'cycles'/f"{row['cycle']:02d}"
            old = shared.read_json(folder/'coach-packet.json')
            observed = experience.rows_at(folder,'development')
            packet = context.packet(TASK,observed,old['instructions'],historical,f)
            if row['cycle'] in (2,3,4):
                self.assertEqual(old['allowed_references']['logs']['development_example_refs'],[])
            self.assertLessEqual(context.request_size(TASK,packet,f),24000)
            self.assertTrue(packet['allowed_references']['logs']['development_example_refs'])
            self.assertIn('measured',{entry['outcome'] for entry in packet['experience']})
            if row['cycle']>=3:
                self.assertTrue(any(entry['reason']=='Invalid development_example_refs' for entry in packet['experience']))
            choices = context.schema(TASK,packet)['properties']['target_example_ref']['enum']
            self.assertEqual(set(choices),packet['allowed_targets'].keys()|{'none'})
            for key,target in packet['allowed_targets'].items():
                example = next(x for x in packet['examples'] if x['id']==target['development_example_ref'])
                self.assertEqual((key,example['role']),(f"{example['id']}@{target['role']}",target['role']))
            value = choice(packet)
            edited = context.compile_edit(TASK,value,packet,json.dumps(value),historical)
            self.assertTrue(edited['logs'].endswith(DECIDE+' '+REPORT))
            self.assertNotIn('selection-',json.dumps(packet))
            self.assertNotIn('holdout-',json.dumps(packet))
            self.assertNotIn('"expected"',json.dumps(packet))
            historical.append(shared.read_json(folder/'coach-experience.json'))

    def test_reject_false_binding_or_placeholder_amendment(self):
        value = choice(self.packet)
        for mutation in ({'target_example_ref':'DEV-4@logs'},
                         {'amendment':{'decision_step':'Add a fact-weighting algorithm to the diagnosis.',
                                       'report_step':REPORT}},
                         {'amendment':{'decision_step':'Rank records using the algorithm.',
                                       'report_step':REPORT}},
                         {'reviewed_prior_attempt_refs':['DEV-1@logs']}):
            candidate = {**value,**mutation}
            with self.assertRaises(ValueError):
                context.compile_edit(TASK,candidate,self.packet,json.dumps(candidate),self.history)

    def test_absent_discrepancies_are_ineligible_and_tiny_cap_fails_closed(self):
        f = self.frozen
        no_examples = context.packet(TASK,[],self.parent,self.history,f)
        self.assertEqual(context.schema(TASK,no_examples)['properties']['target_example_ref']['enum'],['none'])
        self.assertTrue(all(v=='no_recorded_development_discrepancy' for v in no_examples['role_status'].values()))
        with self.assertRaisesRegex(ValueError,'Essential role evidence'):
            context.packet(TASK,[],self.parent,self.history,{**f,'policy':{**f['policy'],'max_request_bytes':100}})

    def test_incomplete_and_abstained_feedback_keep_distinct_status(self):
        rows = deepcopy(self.history)
        rows.append({**rows[-1],'attempt_id':'fixture-incomplete','admission':'admitted','evaluation':'incomplete',
                     'partial_measurements':{'completed_by_arm':{'parent':8,'candidate':7}},'aggregate_performance':None})
        rows.append({**rows[-1],'attempt_id':'fixture-abstain','admission':'abstained','evaluation':'not_run'})
        history = context.compact_history(rows,TASK,self.parent,True)
        self.assertEqual({row['outcome'] for row in history},{'measured','failed_admission','incomplete','abstained'})
        self.assertTrue(all(not row['measurement'] for row in history if row['outcome']!='measured'))

    def test_native_controller_stops_after_one_admitted_proposal(self):
        class Fixture:
            is_model = False
            model = self.frozen['model']
            configuration = self.frozen['settings']
            calls = 0

            def complete(self,role,messages,payload,*,response_schema):
                self.calls += 1
                if role!='prototype_coach':
                    raise AssertionError('Unexpected agent call in coach-only stage')
                return reply(choice(payload),'fixture',self.model)

        runtime = cli.runtime
        fixture = Fixture()
        with TemporaryDirectory() as tmp,patch.object(runtime,'ROOT_RUNS',Path(tmp)),patch(
                'urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
            path = runtime.prepare(Path(tmp)/'offline-stage-a',simulated=True)
            preflight = runtime.preflight(path)
            state = runtime.execute(path,fixture,approval=preflight['fingerprint'])
            self.assertEqual(fixture.calls,1)
            self.assertEqual(state['counts'],{'agent':0,'coach':1})
            self.assertEqual(state['cycles'][0]['decision'],'proposal_admitted')
            self.assertEqual(state['selected'],self.proof['selected'])
            self.assertFalse((path/'cycles/01/comparison').exists())
            self.assertEqual(runtime.load(path)[2],state)
            with self.assertRaisesRegex(ValueError,'spent'):
                runtime.execute(path,fixture,approval=preflight['fingerprint'])
        self.assertEqual(cli.PHASE_B['investigations'],16)
        self.assertEqual(cli.PHASE_B['total'],64)


if __name__=='__main__':
    unittest.main()
