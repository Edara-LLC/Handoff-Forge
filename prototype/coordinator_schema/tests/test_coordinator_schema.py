"""Offline replay of both schema arms with an isolated structured-output fixture."""
import io
import json
import os
from decimal import Decimal
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coordinator_prompt import run as original
from prototype.coordinator_schema import assessment, design, run


def fixture_entry(ref):
    return {'source_ref':ref,'relevance':'irrelevant','evidence_role':'context','explanation':'Fixture assessment.'}


class SchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(design,'test_receipt',return_value='schema-offline-fixture'):
            cls.config = design.configuration('incident-coordinator-schema-ab-fixture')

    def test_wire_changes_only_the_response_schema(self):
        for case,item in self.config['inputs'].items():
            a,base,body = design.request_for(self.config,{'case':case,'arm':'A'})
            b,extended,_ = design.request_for(self.config,{'case':case,'arm':'B'})
            self.assertEqual(a,item['wire_request'])
            self.assertEqual(body,json.dumps(item['wire_request']).encode())
            self.assertEqual(extended['required'],[assessment.FIELD]+base['required'])
            self.assertEqual({k:v for k,v in extended['properties'].items() if k!=assessment.FIELD}, base['properties'])
            field = extended['properties'][assessment.FIELD]
            delivered = json.loads(a['messages'][1]['content'])['allowed_source_refs']
            self.assertEqual(field['items']['properties']['source_ref']['enum'],delivered)
            self.assertEqual(field['minItems'],field['maxItems'])
            self.assertEqual(field['minItems'],len(delivered))
            b['response_format'] = a['response_format']
            self.assertEqual(a,b)

    def test_duplicate_foreign_and_missing_refs_are_distinguished(self):
        value = {assessment.FIELD:[fixture_entry('L1'),fixture_entry('L1'),fixture_entry('Z99'),
                                   {**fixture_entry('D1'),'explanation':'   '}]}
        scored = assessment.structural(value,['L1','D1','M1'])
        self.assertEqual(scored['status'],'incomplete')
        self.assertEqual(scored['duplicate_refs'],['L1'])
        self.assertEqual(scored['foreign_refs'],['Z99'])
        self.assertEqual(scored['missing_or_invalid_refs'],['D1','L1','M1'])
        self.assertEqual(scored['malformed_entries'],1)
        self.assertEqual(scored['factual_consistency'],'pending_human_review')

    def test_irrelevant_records_can_be_assessed_without_being_final_citations(self):
        value = {assessment.FIELD:[fixture_entry('L1'),fixture_entry('D1')]}
        score = assessment.structural(value,['L1','D1'])
        self.assertEqual(score['status'],'complete')
        self.assertEqual(score['exactly_once_valid_refs'],['D1','L1'])
        self.assertNotIn('source_refs',value)

    def test_assessment_cannot_supply_missing_diagnostic_references(self):
        case = 'development-M2-D02'
        item = self.config['inputs'][case]
        user = json.loads(item['wire_request']['messages'][1]['content'])
        source = design.development_cases()[case]
        value = {'root_cause':'connection_pool_exhaustion','uncertainty':'supported',
                 'source_refs':['L1','D1','M1'],'evidence_ids':['L1','D1','M1'],'relationships':[]}
        grade = original.grade(source,user,item['specialist_checks'],value)
        self.assertEqual(grade['metrics']['grounded_diagnosis'],0)
        token = run.ARM.set('B')
        try:
            for rows in ([],[fixture_entry(ref) for ref in user['allowed_source_refs']]):
                extended = {**value,assessment.FIELD:rows}
                self.assertEqual(run.grade(source,user,item['specialist_checks'],extended),grade)
        finally:
            run.ARM.reset(token)

    def test_cost_and_counterbalanced_schedule(self):
        schedule = self.config['schedule']
        self.assertEqual(len({(row['case'],row['arm'],row['repetition']) for row in schedule}),24)
        for case in self.config['inputs']:
            self.assertEqual({tuple(r['arm'] for r in schedule if r['case']==case and r['repetition']==rep) for rep in (1,2)},
                             {('A','B'),('B','A')})
        self.assertLess(Decimal(self.config['conservative_total_usd']),Decimal('0.25'))
        self.assertEqual(self.config['scope']['holdout_attempts'],0)

    def test_run_all_24_mocked_gateway_requests_and_seal_assessment_review(self):
        requests = []

        def blocked_holdout(method):
            def audited(path,*args,**kwargs):
                if 'holdout' in path.name:
                    raise AssertionError('Unexpected holdout access')
                return method(path,*args,**kwargs)
            return audited

        def complete(req,timeout):
            slot = self.config['schedule'][len(requests)]
            body = json.loads(req.data)
            self.assertEqual(body,design.request_for(self.config,slot)[0])
            requests.append(body)
            content = json.loads(body['messages'][1]['content'])
            value = {'root_cause':'insufficient_evidence','uncertainty':'unresolved',
                     'source_refs':[],'evidence_ids':[],'relationships':[]}
            if slot['arm']=='B':
                value[assessment.FIELD] = [fixture_entry(ref) for ref in content['allowed_source_refs']]
            stream = io.BytesIO(json.dumps({'id':f'gen-schema-fixture-{len(requests)}','model':openrouter.MODEL,
                'provider':openrouter.PROVIDER,'usage':{'prompt_tokens':1100,'completion_tokens':100,'total_tokens':1200,'cost':0.000852},
                'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}).encode())
            stream.status = 200
            return stream

        def deliver(directory,destination,max_calls,max_conversations,seals):
            self.assertEqual(len(requests),24)
            self.assertEqual(shared.state_at(directory)['status'],'completed')
            groups,omitted,unprojected = run.project(directory)
            self.assertEqual((len(groups),omitted,unprojected),(12,[],[]))
            for group,payload in groups:
                for record in payload['records']:
                    event = record['communication_events'][-1]
                    self.assertEqual(event['schema_variant'],group[-1])
                    self.assertEqual(event['type'],'coordinator_schema_replay')
                    self.assertEqual(event['response_format_sha256'],shared.fingerprint(record['response_format']))
            return {'states':{'mocked':12}}

        with TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='incident-coordinator-schema-ab-') as tmp, patch.object(
            design,'test_receipt',return_value='schema-offline-fixture'), patch.dict(os.environ,{'OPENROUTER_API_KEY':'schema-fixture-key'}), patch.object(
            Path,'read_bytes',blocked_holdout(Path.read_bytes)), patch.object(Path,'read_text',blocked_holdout(Path.read_text)), patch.object(
            run.runner.outbox,'verify_route',return_value='local-forge-fixture'), patch.object(run.runner.lens_export,'query_spans',return_value=[]), patch.object(
            openrouter,'get_catalog_route',return_value={'max_completion_tokens':8192,'context_length':128000}), patch.object(
            openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)), patch.object(
            run.runner,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)):
            directory = Path(tmp)
            directory.rmdir()
            frozen = design.prepare(directory)
            with self.assertRaisesRegex(ValueError,'fingerprint required'):
                run.execute(directory,'wrong')
            self.assertFalse(requests)
            result = run.execute(directory,frozen['fingerprint'])
            self.assertEqual(result['attempt_counts'],{'agent':24,'coach':0})
            self.assertEqual(result['aggregate']['A']['metrics'],result['aggregate']['B']['metrics'])
            self.assertNotIn('assessment',result['aggregate']['A'])
            expected_records = sum(len(json.loads(body['messages'][1]['content'])['allowed_source_refs'])
                                   for slot,body in zip(self.config['schedule'],requests) if slot['arm']=='B')
            self.assertEqual(result['aggregate']['B']['assessment']['unique_valid_records'],expected_records)
            self.assertEqual(result['aggregate']['B']['assessment']['complete_trials'],12)
            self.assertEqual(result['aggregate']['B']['assessment']['factual_consistency'],'pending_human_review')
            template = shared.read_json(directory/'ASSESSMENT_HUMAN_REVIEW.json')
            self.assertEqual(len(template['trials']),12)
            self.assertTrue(all(row['factual_judgment'] is None for trial in template['trials'] for row in trial['assessments']))
            self.assertNotIn('"expected"',json.dumps(template))
            with self.assertRaisesRegex(ValueError,'spent'):
                run.execute(directory,frozen['fingerprint'])
            self.assertEqual(len(requests),24)


if __name__=='__main__':
    unittest.main()
