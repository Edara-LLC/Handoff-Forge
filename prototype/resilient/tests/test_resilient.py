"""Offline checks of the unchanged evaluator and the new fault and memory handling."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from handoffforge.backends import ModelError
from prototype import benchmark as b, experiment as original
from prototype.experience import experiment as earlier
from prototype.resilient import coach, experiment, memory
from prototype.tests.fixture import FIRST, MockBackend


class Fixture(MockBackend):
    def __init__(self, frozen, *, fault=None, regress=False):
        super().__init__(frozen)
        self.frozen = frozen
        self.fault = fault
        self.regress = regress
        self.selection_targets = {c['context']['target'] for c in frozen['selection']}
        self.arm_calls = 0

    def complete(self,role,messages,payload,*,response_schema):
        arm = None
        if role=='coordinator' and payload['context']['target'] in self.selection_targets:
            arm = self.frozen['selection_schedules'][self.coaches-1][self.arm_calls]['arm']
            self.arm_calls += 1
        if role=='prototype_coach':
            self.arm_calls = 0
        reply = super().complete(role,messages,payload,response_schema=response_schema)
        if self.regress and arm=='candidate' and self.coaches==1:
            item = reply.value['facts'][0]['id']
            reply.value['conflicts'].append({'first':item,'second':item})
            reply.attempt['raw_content'] = json.dumps(reply.value)
        if self.fault:
            return self.fault(self,role,reply,arm)
        return reply


def bad_output(reply, code, *, usage=True, status=200):
    raw = '{"facts": [  '
    provider = {**reply.attempt,'response_received':status==200,'http_status':status,
                'finish_reason':'length' if code=='length' else 'stop','raw_content':raw,
                'usage':reply.usage if usage else None}
    raise ModelError('fixture provider failure',category='parsing' if status==200 else 'provider',attempt=provider)


class ResilientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.addCleanup(patch.stopall)
        patch.object(experiment.runtime,'ROOT_RUNS',self.base).start()
        patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('unexpected network')).start()
        self.path = self.base/'resilient-offline'
        self.runtime = experiment.runtime

    def prepare(self, cycles=2):
        self.runtime.prepare(self.path,simulated=True,cycles=cycles)
        self.frozen = self.runtime.load(self.path)[1]
        return original.fingerprint(self.frozen)

    def run_fixture(self, **options):
        approval = self.prepare()
        backend = Fixture(self.frozen,**options)
        state = self.runtime.execute(self.path,backend,approval=approval)
        self.runtime.load(self.path)
        return backend,state

    def read(self, cycle, filename):
        return original.read_json(self.path/'cycles'/f'{cycle:02d}'/filename)

    def test_truncated_and_invalid_json_preserve_failed_attempt_and_continue(self):
        codes = {'parent':'length','candidate':'invalid_json'}
        def first_two_fail(backend,role,reply,arm):
            if arm and backend.coaches==1 and arm in codes:
                bad_output(reply,codes.pop(arm))
            return reply

        backend,state = self.run_fixture(fault=first_two_fail)
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['counts']['coach'],2)
        self.assertEqual(state['reported_tokens'],140*sum(state['counts'].values()))
        self.assertEqual(state['unknown_usage_attempts'],0)
        self.assertEqual(state['cycles'][0]['decision'],'rejected')
        self.assertEqual(state['cycles'][1]['parent'],self.frozen['baseline_fingerprint'])
        result = self.read(1,'comparison.json')
        self.assertEqual((result['planned'],result['recorded'],result['passed']),(16,16,False))
        self.assertNotIn('primary_mean_paired_gain',result)
        row = self.read(1,'coach-experience.json')
        self.assertIsNone(row['aggregate_performance'])
        self.assertEqual(row['partial_measurements']['completed'],{'parent':7,'candidate':7})
        failures = row['partial_measurements']['execution_failures']
        self.assertEqual({(f['arm'],f['failure']) for f in failures},
                         {('parent','truncated_output'),('candidate','invalid_json_output')})
        attempts = [original.read_json(self.path/a['file']) for a in state['attempts']]
        failed = [r for r in attempts if r['status']=='failed']
        self.assertEqual(len(failed),2)
        for record in failed:
            self.assertEqual(record['provider']['raw_content'],'{"facts": [  ')
            self.assertEqual(record['provider']['http_status'],200)
            self.assertEqual(record['token_usage']['total_tokens'],140)
            self.assertGreater(record['reserved_tokens'],140)
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        latest = packets[1]['previous_cycle_feedback']
        self.assertNotIn('aggregate_performance',latest)
        self.assertEqual(latest['partial_measurements'],row['partial_measurements'])

    def test_invalid_schema_during_development_uses_only_completed_runs(self):
        def missing_fields(backend,role,reply,arm):
            if len(backend.calls)==1:
                reply.value = {}
                reply.attempt['raw_content'] = '{}'
            return reply
        backend,state = self.run_fixture(fault=missing_fields)
        failed = self.read(1,'development/development-01.json')
        self.assertEqual(failed['failure'],'invalid_report_schema')
        self.assertEqual(len(failed['transfers']),1)
        self.assertEqual(failed['tokens'],140)
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        self.assertNotIn('development-01',{e['case'] for e in packets[0]['examples']})
        self.assertEqual(packets[1]['previous_cycle_feedback']['development_coverage']['completed'],3)
        self.assertEqual(state['status'],'completed')

    def test_all_development_failures_skip_coach_only_for_that_cycle(self):
        def fail_initial_development(backend,role,reply,arm):
            if len(backend.calls)<=4:
                bad_output(reply,'length')
            return reply
        backend,state = self.run_fixture(fault=fail_initial_development)
        self.assertEqual(state['cycles'][0]['decision'],'skipped')
        self.assertEqual(state['counts']['coach'],1)
        latest = next(p for role,p in backend.calls if role=='prototype_coach')['previous_cycle_feedback']
        self.assertIsNone(latest['attempt'])
        self.assertEqual(latest['admission'],'not_attempted')
        self.assertEqual(latest['development_coverage']['completed'],0)

    def test_bad_coach_output_records_original_and_continues(self):
        def bad_first_coach(backend,role,reply,arm):
            if role=='prototype_coach' and backend.coaches==1:
                bad_output(reply,'invalid_json')
            return reply
        backend,state = self.run_fixture(fault=bad_first_coach)
        self.assertEqual(state['status'],'completed')
        row = self.read(1,'coach-experience.json')
        self.assertEqual((row['admission'],row['admission_reason'],row['evaluation']),
                         ('rejected','invalid_json_output','not_run'))
        self.assertEqual(row['proposal_raw_fingerprint'],original.fingerprint('{"facts": [  '))
        self.assertEqual(state['counts']['coach'],2)

    def test_unknown_usage_and_provider_denial_still_stop(self):
        for name,details in [('unknown',{'usage':False}),('unauthorized',{'status':401})]:
            with self.subTest(name=name):
                self.path = self.base/name
                def fail(backend,role,reply,arm):
                    bad_output(reply,'length',**details)
                backend,state = self.run_fixture(fault=fail)
                self.assertEqual(state['status'],'stopped')
                self.assertEqual(len(backend.calls),1)
                self.assertEqual(len(state['cycles']),1)
                self.assertEqual(state['cycles'][0]['decision'],'stopped')
                self.assertEqual(state['counts'],{'agent':1,'coach':0})
                if name=='unknown':
                    self.assertEqual(state['unknown_usage_attempts'],1)
                    self.assertIn('Missing usage',state['stop_reason'])

    def test_approval_integrity_emergency_and_budget_fail_closed(self):
        approval = self.prepare()
        backend = Fixture(self.frozen)
        with self.assertRaisesRegex(ValueError,'approval'):
            self.runtime.execute(self.path,backend,approval='wrong')
        self.assertEqual(backend.calls,[])
        (self.path/'STOP').touch()
        with self.assertRaisesRegex(ValueError,'stopped'):
            self.runtime.preflight(self.path)
        (self.path/'STOP').unlink()
        (self.path/'holdout-private.json').write_text('[]',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Holdout file mismatch'):
            self.runtime.execute(self.path,backend,approval=approval)
        self.assertEqual(backend.calls,[])
        self.path = self.base/'budget'
        self.prepare()
        self.frozen['policy']['max_agent_attempts'] = 1
        original.write(self.path/'frozen-private.json',self.frozen)
        manifest = original.read_json(self.path/'manifest.json')
        manifest['fingerprint'] = original.fingerprint(self.frozen)
        original.write(self.path/'manifest.json',manifest)
        state = self.runtime.execute(self.path,backend,approval=manifest['fingerprint'])
        self.assertEqual(state['status'],'stopped')
        self.assertIn('agent attempt budget exhausted',state['stop_reason'])
        self.assertEqual(len(backend.calls),1)

    def test_audit_write_and_runtime_integrity_errors_still_stop(self):
        approval = self.prepare()
        backend = Fixture(self.frozen)
        original_write = original.write
        def fail_response_write(path, value):
            if path.parent.name=='attempts' and value['status']=='failed':
                raise OSError('fixture audit storage failure')
            return original_write(path,value)
        def faulty(backend,role,reply,arm):
            bad_output(reply,'length')
        backend.fault = faulty
        with patch('autonomy.controller.write',side_effect=fail_response_write):
            state = self.runtime.execute(self.path,backend,approval=approval)
        self.assertEqual(state['status'],'stopped')
        self.assertIn('audit storage failure',state['stop_reason'])
        self.assertEqual(len(backend.calls),1)

        self.path = self.base/'mid-run-integrity'
        approval = self.prepare()
        backend = Fixture(self.frozen)
        with patch.object(self.runtime,'sources',side_effect=[self.frozen['sources']]*2+[{}]):
            state = self.runtime.execute(self.path,backend,approval=approval)
        self.assertEqual(state['status'],'stopped')
        self.assertIn('Source or policy changed',state['stop_reason'])
        self.assertEqual(state['selected'],self.frozen['baseline_fingerprint'])

    def test_quantitative_regression_feedback_reaches_next_coach(self):
        backend,state = self.run_fixture(regress=True)
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        result = packets[1]['previous_cycle_feedback']['aggregate_performance']
        self.assertEqual(state['cycles'][0]['decision'],'rejected')
        self.assertEqual(state['cycles'][1]['parent'],self.frozen['baseline_fingerprint'])
        self.assertGreater(result['paired_gain_percentage_points'],0)
        self.assertEqual(result['count_delta_candidate_minus_parent']['inconsistent_conflicts'],8)
        self.assertIn('inconsistent_conflict_regression',result['failed_gates'])
        self.assertNotIn('selection-',json.dumps(packets))
        self.assertNotIn('holdout-',json.dumps(packets))

    def test_auto_selection_continues_with_child(self):
        backend,state = self.run_fixture()
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        self.assertEqual(state['cycles'][0]['decision'],'selected')
        self.assertEqual(state['cycles'][1]['parent'],state['cycles'][0]['selected'])
        self.assertTrue(packets[1]['instructions']['logs'].endswith(FIRST))
        self.assertTrue(packets[1]['previous_cycle_feedback']['aggregate_performance']['passed_frozen_gates'])

    def test_real_history_metrics_and_privacy(self):
        self.prepare()
        seed = experiment.checked_seed()
        self.assertEqual(len(seed),7)
        self.assertEqual(len({r['attempt_sha256'] for r in seed}),7)
        self.assertTrue(all(r['evidence_origin']=='genuine_execution' for r in seed))
        self.assertEqual([r['evaluation'] for r in seed],['not_run']*5+['complete','incomplete'])
        complete,partial = seed[-2:]
        gain = complete['aggregate_performance']
        self.assertEqual(gain['primary_score_pct'],{'parent':95.3125,'candidate':100.0})
        self.assertEqual(gain['count_delta_candidate_minus_parent']['missed_conflicts'],-6)
        self.assertEqual(gain['count_delta_candidate_minus_parent']['inconsistent_conflicts'],4)
        self.assertIsNone(partial['aggregate_performance'])
        self.assertEqual(partial['partial_measurements']['execution_failures'],
                         [{'arm':'parent','role':'coordinator','failure':'truncated_output','count':1}])
        rows = memory.rows_at(memory.HISTORY/'cycles/01','development')
        live = {**self.frozen,'simulated':False}
        packet = coach.curate(rows,b.initial_protocol(),seed+[dict(seed[0],evidence_origin='synthetic_fixture',
                                append='Synthetic private sentinel should never leave the fixture')],None,live)
        serialized = json.dumps(packet)
        self.assertLessEqual(coach.request_size(packet,live),24000)
        self.assertNotIn('selection-',serialized)
        self.assertNotIn('holdout-',serialized)
        self.assertNotIn('Synthetic private sentinel',serialized)
        self.assertEqual(sum(entry['attempt_count'] for entry in packet['experience']),7)
        self.assertFalse(any('decision_reasons' in r for e in packet['experience'] for r in e['recent_attempts']))
        with self.assertRaisesRegex(ValueError,'completed development'):
            coach.curate([{**rows[0],'arm':'parent'}],b.initial_protocol(),seed,None,live)

    def test_frozen_scope_and_evaluation_match_both_live_predecessors(self):
        self.prepare(cycles=10)
        new = self.frozen
        for loader,path in ((original.load, original.ROOT/'runs/prototype/communication-five-cycle-20261206'),
                            (earlier.load,memory.HISTORY)):
            _,old,_ = loader(path)
            for key in ('development','selection','holdout_fingerprint','holdout_schedule','baseline','baseline_fingerprint',
                        'quality','regressions','settings','model','coach_schema','generator_seeds'):
                self.assertEqual(new[key],old[key],key)
            self.assertEqual(new['selection_schedules'][:5],old['selection_schedules'])
        self.assertIs(self.runtime.b.assess,b.assess)
        self.assertIs(self.runtime.b.compare,b.compare)
        self.assertEqual(self.runtime.preflight(self.path)['policy'],
                         {'seconds':14400,'max_request_bytes':24000,'max_output_tokens':4096,'cycles':10,
                          'investigations':200,'max_coach_attempts':10,'max_agent_attempts':800,'total':810,
                          'max_reserved_tokens':23587200})
        for plan in new['selection_schedules']:
            self.assertEqual(len(plan),16)
            for case in new['selection']:
                groups = [[r['arm'] for r in plan if r['case']==case['id'] and r['repetition']==i] for i in (1,2)]
                self.assertEqual(groups[0],groups[1][::-1])


if __name__=='__main__':
    unittest.main()
