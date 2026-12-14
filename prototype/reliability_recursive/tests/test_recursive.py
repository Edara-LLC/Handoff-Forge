"""Exercise the full frozen reliability control path using deterministic mock replies."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.reliability_uncertainty import benchmark, engine as baseline, evaluation
from prototype.reliability_recursive import coach, engine
from prototype.resilient.memory import rows_at
from prototype.uncertainty.tests.test_uncertainty import mock_reply


class RecursiveReliabilityTests(unittest.TestCase):
    def test_frozen_baseline_and_exact_cost_lineage_limits(self):
        with patch.object(engine.controller, 'test_receipt', return_value='recursive-fixture'):
            config = engine.frozen_for(engine.EXPERIMENT)
        _, baseline_config, _ = baseline.controller.runtime.load(baseline.EXPERIMENT)
        self.assertEqual(config['baseline'], baseline_config['baseline'])
        self.assertEqual(config['quality'], baseline_config['quality'])
        self.assertEqual(config['regressions'], baseline_config['regressions'])
        self.assertEqual(config['dataset_commitments'], baseline_config['dataset_commitments'])
        self.assertEqual(config['history_sha256'], shared.fingerprint([]))
        for key in ('temperature', 'top_p', 'max_tokens', 'routing', 'timeout'):
            self.assertEqual(config['settings'][key], baseline_config['settings'][key])
        self.assertEqual(config['policy']['max_agent_request_bytes'], baseline_config['settings']['max_request_bytes'])
        self.assertEqual(config['policy']['total'], 810)
        self.assertEqual(config['policy']['max_spend_usd'], '2.00')
        self.assertEqual(config['holdout_schedule'], [])
        self.assertEqual(config['telemetry']['max_conversations'], 210)
        for work in config['selection_schedules']:
            self.assertEqual(len(work), 16)
            for case in config['selection']:
                orders = {tuple(slot['arm'] for slot in work if slot['case'] == case['id'] and slot['repetition'] == rep)
                          for rep in (1,2)}
                self.assertEqual(orders, {('parent','candidate'),('candidate','parent')})

    def test_complete_shared_context_and_measured_feedback_exclude_old_tasks(self):
        rows = rows_at(baseline.EXPERIMENT/'cycles/01', 'development')
        source = {'attempt_id': 'measured-fixture', 'policy': coach.POLICY, 'role': 'logs', 'evaluation': 'complete',
                  'admission': 'admitted', 'selection': 'rejected',
                  'aggregate_performance': {'primary_mean_paired_gain': 0.0, 'reasons': ['selection-R05 omission regression']}}
        packet = coach.packet(rows, benchmark.initial_protocol(),
                              [source, {**source,'attempt_id':'prior-incident','policy':'incident'}])
        self.assertEqual(set(packet['investigations']), {row['case'] for row in rows})
        self.assertEqual([item['attempt_id'] for item in packet['experience']], ['measured-fixture'])
        self.assertEqual(packet['experience'][0]['measurement']['reasons'], ['omission regression'])
        self.assertEqual(packet['experience'][0]['outcome'], 'empirically_unsuccessful')
        for row in rows:
            actual = packet['investigations'][row['case']]['transfers']
            self.assertEqual(actual, [{'role': t['role'], 'input': t['payload'], 'output': t['output']}
                                      for t in row['transfers']])
        self.assertNotIn('selection-R05', json.dumps(packet))
        self.assertIn('development-R02@infrastructure', {item['id'] for item in packet['examples']})

    def test_cap_and_holdout_guards(self):
        ledger=engine.spend.initial()
        ledger['reported_usd']='1.999'
        settings={'max_tokens':1800,'max_request_bytes':60000}
        with self.assertRaisesRegex(ValueError, r'\$2.00 budget'):
            engine.budget.quote(b'a'*1000,settings,ledger,'2.00')
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            engine.budget.quote(b'a'*60001,settings,engine.spend.initial(),'2.00')
        with self.assertRaisesRegex(ValueError, 'cannot dispatch holdout'):
            engine.runtime.evaluate_holdout()

    def test_readiness_and_no_proposal_when_development_is_perfect(self):
        self.assertEqual(engine.readiness([], 4), 'development_incomplete')
        complete = [{'metrics':{'primary':[5,5]}}]*4
        self.assertEqual(engine.readiness(complete, 4), 'development_ceiling')
        complete[-1]={'metrics':{'primary':[4,5]}}
        self.assertEqual(engine.readiness(complete, 4), 'ready')

    def test_full_mocked_execution_selects_one_descendant_and_keeps_complete_records(self):
        # Mock-only discrepancies exercise rejection and selection. The live baseline instructions stay exact.
        poor = 'Omit record details when summarizing them in the mock fixture'
        sound = 'Keep the verification label with the wording of the source claim'
        calls, coaching = [], []
        baseline_instructions = benchmark.initial_protocol()

        def dispatch(request, timeout):
            wire = json.loads(request.data)
            sys_prompt = wire['messages'][0]['content']
            payload = json.loads(wire['messages'][1]['content'])
            calls.append(wire)
            if 'examples' in payload:
                coaching.append(payload)
                logs_ref = next(item['id'] for item in payload['examples'] if item['role'] == 'logs')
                self.assertEqual(len(payload['investigations']),4)
                proposal = {'role':'logs', 'evidence_ids':[logs_ref], 'weakness':'A verification label was lost in the fixture',
                            'prediction':'Retain more verification labels on the same source',
                            'append': poor if len(coaching)==3 else sound}
                if len(coaching) == 1:
                    proposal = {'role':'abstain','evidence_ids':[],'weakness':'No suitable fixture amendment',
                                'prediction':'','append':''}
                if len(coaching) == 2:
                    proposal['evidence_ids']=['development-NOT-SHOWN@logs']
            elif 'reports' in payload:
                proposal = {'facts':[record for report in payload['reports'].values() for record in report['facts']]}
            else:
                records = deepcopy(payload['observations'])
                if sys_prompt.startswith(baseline_instructions['logs']):
                    if sound not in sys_prompt:
                        records[1]['status'] = 'unknown'
                    if poor in sys_prompt:
                        records[0]['claim'] = 'An unsupported claim in this fixture.'
                proposal = {'facts': records}
            # Keep the inherited wall-latency gate meaningful with stable positive mock IO.
            sleep(0.018)
            return mock_reply(proposal,len(calls))

        def publish(directory,destination,max_calls,max_conversations,seals):
            self.assertEqual((max_calls,max_conversations), (810,210))
            projected, excluded, omitted = engine.controller.project(directory)
            self.assertEqual(len(projected), 76)
            self.assertEqual((excluded,omitted), ([],[]))
            self.assertEqual(sum(len(payload['records']) for _,payload in projected),len(calls))
            self.assertEqual(len([1 for _,payload in projected if payload['records'][0]['call']['agent']=='prototype_coach']), 4)
            self.assertTrue(all(shared.sha(directory/name) == digest for name,digest in seals.items()))
            return {'states':{'mocked':len(projected)}}

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS,prefix=engine.PREFIX) as temporary,
            patch.object(engine.controller,'test_receipt',return_value='recursive-fixture'),
            patch.object(engine.adapter,'test_receipt',return_value='recursive-fixture'),
            patch.object(engine.controller.outbox,'verify_route',return_value='forge-fixture'),
            patch.object(engine.controller.lens_export,'query_spans',return_value=[]),
            patch.object(openrouter,'get_catalog_route',return_value={'max_completion_tokens':4096,'context_length':128000}),
            patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
            patch.object(engine.controller,'isolated_outbox',return_value=SimpleNamespace(deliver=publish)),
            patch.dict(os.environ,{'OPENROUTER_API_KEY':'recursive-fixture-key'}),
        ):
            directory=Path(temporary)
            directory.rmdir()
            prepared=engine.prepare(directory)
            with self.assertRaisesRegex(ValueError, 'fingerprint required'):
                engine.execute(directory,'wrong')
            self.assertEqual(calls,[])
            result=engine.execute(directory,prepared['fingerprint'])
            self.assertEqual(result['status'],'completed',result.get('reason'))
            self.assertEqual(result['counts'],{'agent':288,'coach':4})
            cycles=result['cycles']
            self.assertEqual([r['decision'] for r in cycles],
                             ['abstained','rejected','rejected','selected',*(['development_ceiling']*6)])
            self.assertEqual(cycles[1]['evaluation'],'not_run')
            self.assertEqual(cycles[2]['evaluation'],'complete')
            self.assertFalse(cycles[2]['regression_and_gain_checks']['passed'])
            self.assertTrue(cycles[3]['regression_and_gain_checks']['passed'])
            self.assertEqual(cycles[4]['parent'],cycles[3]['selected'])
            self.assertEqual(len(result['lineage']),2)
            self.assertEqual(coaching[0]['experience'],[])
            self.assertEqual([h['outcome'] for h in coaching[3]['experience']],
                             ['abstained','invalid_reference','empirically_unsuccessful'])
            self.assertFalse((directory/'holdout.lock').exists())
            with self.assertRaisesRegex(ValueError,'unused'):
                engine.execute(directory,prepared['fingerprint'])
            self.assertEqual(len(calls),292)


if __name__ == '__main__':
    unittest.main()
