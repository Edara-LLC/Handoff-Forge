"""Verify chronology categories, prompt isolation, and the full mocked replay."""
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coordinator_chronology import design,diagnostics,run


class ChronologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(design,'test_receipt',return_value='chronology-fixture-receipt'):
            cls.config = design.configuration('incident-coordinator-chronology-ab-fixture')
        _,archive = design.saved_archive()
        cls.archive = archive
        cls.replies = {r['case']:r['attempt']['value'] for r in archive if r['cycle']==10}

    def test_normalized_time_distinguishes_earlier_equal_and_reversed(self):
        records = {'a':{'time':'2026-01-01T09:00:00-05:00'},'b':{'time':'2026-01-01T14:00:00+00:00'},
                   'c':{'time':'2026-01-01T14:02:00+00:00'}}
        def link(a,b):
            return {'first':a,'second':b,'relation':'before'}
        value = [link('a','c'),link('a','b'),link('c','a'),link('a','c'),link('a','missing')]
        valid,counts,issues = diagnostics.classify(value,records,set(records))
        self.assertEqual(valid,[link('a','c')])
        self.assertEqual(dict(counts),{'equal_timestamp':1,'reversed_timestamp':1,'duplicate':1,'unknown_endpoint':1})
        self.assertEqual(value[1],link('a','b'))
        self.assertEqual(issues[0]['relationship'],link('a','b'))

    def test_every_historical_chronology_score_matches_the_existing_evaluator(self):
        cases = design.development_cases()
        counts = 0
        for trial in self.archive:
            attempt = trial['attempt']
            official = trial['investigation']['metrics']
            audit = diagnostics.compare(cases[trial['case']],attempt['payload'],attempt['value'])
            self.assertEqual([audit['required_covered'],audit['required_total']],official['end_to_end_relationships'])
            self.assertEqual(sum(audit['invalid'].values()),official['errors'].get('inconsistent_relationship',0))
            self.assertEqual(audit['required_covered']+sum(audit['missing'].values()),audit['required_total'])
            counts += sum(audit['invalid'].values())
        self.assertEqual(counts,15)

    def test_only_chronology_text_changes_on_the_wire(self):
        prefix = self.config['prompts']['A'][:-len(design.ORIGINAL_ENDING)]
        self.assertTrue(self.config['prompts']['B'].startswith(prefix))
        for case,item in self.config['inputs'].items():
            a,schema_a,body = design.request_for(self.config,{'case':case,'arm':'A'})
            b,schema_b,_ = design.request_for(self.config,{'case':case,'arm':'B'})
            self.assertEqual(body,json.dumps(item['wire_request']).encode())
            self.assertEqual(schema_a,schema_b)
            self.assertIn('evidence_assessment',schema_b['properties'])
            self.assertNotEqual(a['messages'][0],b['messages'][0])
            b['messages'][0] = a['messages'][0]
            self.assertEqual(a,b)
            self.assertNotIn('"expected"',a['messages'][1]['content'])

    def test_cost_and_schedule_are_bounded(self):
        schedule = self.config['schedule']
        self.assertEqual(len({(r['case'],r['arm'],r['repetition']) for r in schedule}),24)
        for case in self.config['inputs']:
            pairs = {tuple(r['arm'] for r in schedule if r['case']==case and r['repetition']==rep) for rep in (1,2)}
            self.assertEqual(pairs,{('A','B'),('B','A')})
        self.assertLess(Decimal(self.config['conservative_total_usd']),Decimal('0.25'))

    def test_all_24_mock_calls_keep_the_frozen_grades_and_telemetry(self):
        requests = []

        def deny_holdout(method):
            def checked(path,*args,**kwargs):
                if 'holdout' in path.name:
                    raise AssertionError('Chronology preparation accessed holdout data')
                return method(path,*args,**kwargs)
            return checked

        def complete(req,timeout):
            slot = self.config['schedule'][len(requests)]
            body = json.loads(req.data)
            self.assertEqual(body,design.request_for(self.config,slot)[0])
            requests.append(body)
            envelope = {'id':f'gen-chronology-fixture-{len(requests)}','model':openrouter.MODEL,'provider':openrouter.PROVIDER,
                        'usage':{'prompt_tokens':1000,'completion_tokens':350,'total_tokens':1350,'cost':0.0009585},
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps(self.replies[slot['case']])}}]}
            stream = io.BytesIO(json.dumps(envelope).encode())
            stream.status = 200
            return stream

        def deliver(directory,destination,max_calls,max_conversations,seals):
            self.assertEqual(shared.state_at(directory)['status'],'completed')
            groups,omitted,unprojected = run.project(directory)
            self.assertEqual((len(groups),omitted,unprojected),(12,[],[]))
            for group,payload in groups:
                for record in payload['records']:
                    event = record['communication_events'][-1]
                    self.assertEqual(event['type'],'coordinator_chronology_prompt_replay')
                    self.assertEqual(event['chronology_prompt_arm'],group[-1])
            return {'states':{'mocked':12}}

        with TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='incident-coordinator-chronology-ab-') as tmp, patch.object(
            design,'test_receipt',return_value='chronology-fixture-receipt'), patch.dict(os.environ,{'OPENROUTER_API_KEY':'chronology-mock-key'}), patch.object(
            Path,'read_bytes',deny_holdout(Path.read_bytes)), patch.object(Path,'read_text',deny_holdout(Path.read_text)), patch.object(
            run.runner.outbox,'verify_route',return_value='forge-fixture'), patch.object(run.runner.lens_export,'query_spans',return_value=[]), patch.object(
            openrouter,'get_catalog_route',return_value={'max_completion_tokens':8192,'context_length':128000}), patch.object(
            openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)), patch.object(
            run.runner,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)):
            directory = Path(tmp)
            directory.rmdir()
            frozen = design.prepare(directory)
            with self.assertRaisesRegex(ValueError,'fingerprint required'):
                run.execute(directory,'incorrect')
            self.assertFalse(requests)
            results = run.execute(directory,frozen['fingerprint'])
            self.assertEqual(results['attempt_counts'],{'agent':24,'coach':0})
            self.assertEqual(results['aggregate']['A']['metrics'],results['aggregate']['B']['metrics'])
            self.assertEqual(results['aggregate']['A']['chronology_diagnostics'],results['aggregate']['B']['chronology_diagnostics'])
            self.assertEqual(results['spend']['reported_usd'],'0.0230040')
            with self.assertRaisesRegex(ValueError,'spent'):
                run.execute(directory,frozen['fingerprint'])
            self.assertEqual(len(requests),24)


if __name__=='__main__':
    unittest.main()
