"""Test prompt isolation, unchanged scoring and all 24 wire requests offline."""
import io
import json
from decimal import Decimal
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coordinator_prompt import design, run
from prototype.openrouter_incident import spend


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(design,'test_receipt',return_value='offline-fixture'):
            cls.config = design.configuration('incident-coordinator-prompt-ab-fixture')
        cls.cases = design.development_cases()

    def test_only_system_text_differs_and_original_bytes_match(self):
        for case,item in self.config['inputs'].items():
            a,schema_a,body_a = design.request_for(self.config,{'case':case,'arm':'A'})
            b,schema_b,body_b = design.request_for(self.config,{'case':case,'arm':'B'})
            self.assertEqual(body_a, json.dumps(item['wire_request']).encode())
            self.assertEqual(len(body_a), item['original_request_bytes'])
            self.assertEqual(schema_a,schema_b)
            self.assertNotEqual(body_a,body_b)
            self.assertEqual(a['model'],openrouter.MODEL)
            self.assertEqual(a['provider']['only'],['coreweave/fp16'])
            self.assertFalse(a['provider']['allow_fallbacks'])
            b['messages'][0]['content'] = a['messages'][0]['content']
            self.assertEqual(a,b)
            self.assertNotIn('"expected"',a['messages'][1]['content'])

    def test_counterbalance_and_cost_ceiling(self):
        schedule = self.config['schedule']
        self.assertEqual(len(schedule),24)
        for case in self.cases:
            pairs = [tuple(row['arm'] for row in schedule if row['case']==case and row['repetition']==n) for n in (1,2)]
            self.assertEqual(set(pairs),{('A','B'),('B','A')})
        self.assertEqual(len({(x['case'],x['arm'],x['repetition']) for x in schedule}),24)
        self.assertLess(Decimal(self.config['conservative_total_usd']),Decimal('0.25'))

    def test_original_trials_reproduce_existing_evaluator_results(self):
        for case,item in self.config['inputs'].items():
            user = json.loads(item['wire_request']['messages'][1]['content'])
            grade = run.grade(self.cases[case],user,item['specialist_checks'],item['original_output'])
            source = shared.read_json(shared.ROOT/item['source_record'])['metrics']
            self.assertEqual(grade['metrics'],{key:source[key] for key in run.MEASUREMENTS})
            self.assertEqual(grade['false_abstention'],int(case!='development-M2-D10'))

    def test_invalid_reference_is_recorded_without_inventing_a_score(self):
        item = next(iter(self.config['inputs'].values()))
        case = next(iter(self.cases.values()))
        payload = json.loads(item['wire_request']['messages'][1]['content'])
        value = {**item['original_output'],'evidence_ids':['unknown']}
        grade = run.grade(case,payload,item['specialist_checks'],value)
        self.assertEqual(grade['unsupported_structured_items'],1)
        self.assertIsNone(grade['metrics'])

    def test_reserved_cost_blocks_before_dispatch(self):
        slot = self.config['schedule'][0]
        transport = Mock()
        transport.state = {'attempts':[],'openrouter_spend':{**spend.initial(),'reported_usd':'0.249'}}
        transport.stop.side_effect = RuntimeError('Remaining $0.25 experiment budget')
        with self.assertRaisesRegex(RuntimeError,'0.25'):
            run.dispatch(transport,self.config,self.cases,slot)
        transport.call.assert_not_called()

    def test_preflight_and_24_mocked_calls_and_postseal_projection(self):
        def blocked_holdout(method):
            def guarded(path,*args,**kwargs):
                if 'holdout' in path.name:
                    raise AssertionError('Offline Coordinator replay accessed holdout data')
                return method(path,*args,**kwargs)
            return guarded

        open_requests = []

        def complete(req,timeout):
            body = json.loads(req.data)
            slot = self.config['schedule'][len(open_requests)]
            open_requests.append(body)
            self.assertEqual(body,design.request_for(self.config,slot)[0])
            value = self.config['inputs'][slot['case']]['original_output']
            reply = io.BytesIO(json.dumps({'id':f'gen-coordinator-fixture-{len(open_requests)}',
                    'model':openrouter.MODEL,'provider':openrouter.PROVIDER,
                    'usage':{'prompt_tokens':890,'completion_tokens':90,'total_tokens':980,'cost':0.0006958},
                    'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}).encode())
            reply.status = 200
            return reply

        def delivery(directory,destination,max_calls,max_conversations,seals):
            self.assertEqual(len(open_requests),24)
            self.assertEqual(shared.state_at(directory)['status'],'completed')
            groups,omitted,unprojected = run.project(directory)
            self.assertEqual((len(groups),omitted,unprojected),(12,[],[]))
            self.assertEqual(sum(len(group['records']) for _,group in groups),24)
            self.assertTrue(all(len(group['records'])==2 for _,group in groups))
            return {'states':{'mocked':12}}

        with TemporaryDirectory(dir=shared.ROOT_RUNS) as tmp, patch.object(shared,'ROOT_RUNS',Path(tmp)), patch.object(
                design,'test_receipt',return_value='offline-fixture'), patch.dict(os.environ,{'OPENROUTER_API_KEY':'openrouter-fixture'}), patch.object(
                Path,'read_bytes',blocked_holdout(Path.read_bytes)), patch.object(Path,'read_text',blocked_holdout(Path.read_text)), patch.object(
                run.outbox,'verify_route',return_value='forge-fixture'), patch.object(run.lens_export,'query_spans',return_value=[]), patch.object(
                openrouter,'get_catalog_route',return_value={'max_completion_tokens':8192,'context_length':128000}), patch.object(
                openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)), patch.object(
                run,'isolated_outbox',return_value=SimpleNamespace(deliver=delivery)):
            directory = Path(tmp)/'incident-coordinator-prompt-ab-fixture'
            prepared = design.prepare(directory)
            with self.assertRaisesRegex(ValueError,'Exact Coordinator A/B fingerprint'):
                run.execute(directory,'incorrect')
            self.assertFalse(open_requests)
            results = run.execute(directory,prepared['fingerprint'])
            self.assertEqual(results['attempt_counts'],{'agent':24,'coach':0})
            self.assertEqual(results['aggregate']['A']['false_abstentions'],10)
            self.assertEqual(results['aggregate']['B']['metrics']['grounded_diagnosis'],2)
            self.assertEqual(results['spend']['reported_usd'],'0.0166992')
            with self.assertRaisesRegex(ValueError,'spent'):
                run.execute(directory,prepared['fingerprint'])
            self.assertEqual(len(open_requests),24)


if __name__=='__main__':
    unittest.main()
