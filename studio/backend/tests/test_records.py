import ast
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Barrier
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.main import create_app,ROOT
from app.records import Records

COMPLETE='20261129T035159Z-96d9c695ed5b'
FAILED='20261129T034957Z-996716b00ca4'


class RealRecordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records=Records(ROOT)
        cls.overview=cls.records.overview()

    def test_actual_run_discovery_and_recommended_baseline(self):
        rows=self.records.run_list()
        self.assertGreaterEqual(len(rows),79)
        self.assertEqual(self.overview['recommended_run'],COMPLETE)
        self.assertTrue(next(r for r in rows if r['id']==COMPLETE)['is_selected_protocol'])

    def test_concurrent_cold_catalog_reads_are_complete_and_consistent(self):
        records=Records(ROOT);read=records.read;barrier=Barrier(4)
        expected={row['id'] for row in self.records.run_list()}
        def slower_read(path,base=None):
            if Path(path).name=='metadata.json':time.sleep(.001)
            return read(path,base)
        def load(_):
            barrier.wait(timeout=10)
            return {row['id'] for row in records.run_list()}
        with patch.object(records,'read',side_effect=slower_read),ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(load,range(4)))
        for result in results:self.assertEqual(result,expected)

    def test_completed_run_roundtrips_exact_inputs_outputs_and_handoffs(self):
        r=self.records.run(COMPLETE)
        trace=[json.loads(s) for s in (self.records.directory(COMPLETE)/'trace.jsonl').read_text(encoding='utf-8').splitlines()]
        received=json.loads(next(e for e in trace if e['event']=='model_request' and e['recipient']=='coordinator')['payload']['messages'][1]['content'])
        self.assertEqual(r['agents']['coordinator']['input'],received)
        self.assertEqual([a['handoff'] for role,a in r['agents'].items() if role!='coordinator'],received['reports'])
        self.assertEqual(r['final']['root_cause'],'connection_pool_exhaustion')
        self.assertEqual(r['handoff_count'],3)
        self.assertEqual(r['tokens'],2840)

    def test_numeric_values_units_and_context_are_preserved(self):
        r=self.records.run(COMPLETE)
        m2=next(e for e in r['evidence'] if e['id']=='M2')
        self.assertEqual(m2['source']['value'],18)
        self.assertEqual(m2['source']['unit'],'ms')
        self.assertIn('17-22ms',m2['source']['scope'])

    def test_failed_run_has_real_rejection_without_coordinator_or_diagnosis(self):
        r=self.records.run(FAILED)
        self.assertEqual(r['status'],'failed')
        self.assertEqual(r['agents']['deployment']['validation'],'rejected')
        self.assertIsNotNone(r['agents']['deployment']['output'])
        self.assertIsNone(r['agents']['deployment']['handoff'])
        self.assertIsNone(r['agents']['coordinator']['input'])
        self.assertIsNone(r['final'])
        self.assertEqual(r['events'][-1]['kind'],'run_failed')

    def test_delivery_and_citation_are_different_observations(self):
        r=self.records.run(COMPLETE);m2=next(e for e in r['evidence'] if e['id']=='M2')
        self.assertTrue(m2['delivered']);self.assertTrue(m2['received']);self.assertFalse(m2['cited'])
        self.assertNotIn('meaning_lost',m2)

    def test_event_order_and_original_identities_are_preserved(self):
        r=self.records.run(COMPLETE)
        self.assertEqual([e['sequence'] for e in r['events']],list(range(1,18)))
        self.assertEqual(r['events'][4]['event_id'],COMPLETE+':event:0005')
        self.assertEqual(r['events'][4]['edge_id'],'logs-coordinator')
        self.assertLess(r['agents']['logs']['request_index'],r['agents']['deployment']['request_index'])

    def test_protocol_owner_and_prepared_status_reflect_real_artifacts(self):
        ex={e['id']:e for e in self.records.experiments()}
        old=ex['proposer-v31-20261129'];new=ex['proposer-v32-20261130']
        self.assertEqual(old['owner_disposition'],'do_not_advance_to_phase_b')
        self.assertFalse(old['formal_review_recorded']);self.assertEqual(old['trials_count'],0)
        self.assertEqual(old['changed_roles'],['coordinator']);self.assertEqual(old['structural_status'],'Passed')
        self.assertEqual(new['phase_a'],'not_started');self.assertEqual(new['attempt_count'],0)
        self.assertIsNone(new['proposal']);self.assertEqual(new['offline_tests'],310)

    def test_recorded_mock_experiments_are_identified_as_simulated(self):
        self.assertTrue(next(e for e in self.records.experiments() if e['id']=='mock-cycle-20261127')['simulated'])
        self.assertFalse(next(e for e in self.records.experiments() if e['id']=='proposer-v31-20261129')['simulated'])

    def test_existing_semantic_assessment_keeps_unconfirmed_provenance(self):
        value=self.records.run(COMPLETE)['semantic_review']
        self.assertFalse(value['confirmed']);self.assertIn('DRAFT',value['reviewer'])
        self.assertNotIn('requirement',json.dumps(value));self.assertNotIn('expected_root_cause',json.dumps(value))


class SafetyAndCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.data=self.root/'data';self.data.mkdir()
        original=Records(ROOT);d=original.directory(COMPLETE)
        self.directory=self.root/'runs'/COMPLETE
        shutil.copytree(d,self.directory)
        case=json.loads((d/'incident.json').read_text(encoding='utf-8'))
        (self.data/'incidents.json').write_text(json.dumps([case]),encoding='utf-8')

    def test_missing_terminal_state_does_not_become_success_from_result(self):
        (self.directory/'state.json').unlink()
        r=Records(self.root).run(COMPLETE)
        self.assertEqual(r['status'],'incomplete');self.assertIsNone(r['final'])
        self.assertEqual(r['terminal_authority'],'unavailable')

    def test_missing_usage_is_unknown_not_zero(self):
        state=json.loads((self.directory/'state.json').read_text());state['accounting'].pop('token_usage')
        (self.directory/'state.json').write_text(json.dumps(state))
        self.assertIsNone(Records(self.root).run(COMPLETE)['tokens'])

    def test_unknown_private_scenario_is_not_discovered(self):
        p=self.directory/'incident.json';case=json.loads(p.read_text());case['summary']='PRIVATE HOLDOUT'
        p.write_text(json.dumps(case))
        self.assertEqual(Records(self.root).run_list(),[])

    def test_identifier_traversal_and_outside_file_access_are_rejected(self):
        records=Records(self.root)
        for value in ['../.env','..\\.env','/etc/passwd','%2e%2e','a/b','a:b']:
            with self.subTest(value=value),self.assertRaises(ValueError):records.directory(value)
        with self.assertRaises(ValueError):records.read(ROOT/'data/answers.json')

    def test_sensitive_keys_bearer_and_embedded_known_secret_are_redacted(self):
        secret='SYNTHETIC-credential-for-test-only'
        (self.root/'.env').write_text('WANDB_API_KEY='+secret)
        r=Records(self.root)
        value=r.sanitize({'api_key':secret,'value':'Bearer '+secret,'output':'some '+secret,'json':'{"authorization":"anything-sensitive"}'})
        raw=json.dumps(value)
        self.assertNotIn(secret,raw);self.assertNotIn('anything-sensitive',raw)
        self.assertEqual(value['api_key'],'[REDACTED]')

    def test_malformed_trace_cannot_return_a_successful_normalized_run(self):
        (self.directory/'trace.jsonl').write_text('malformed')
        self.assertEqual(Records(self.root).run_list(),[])

    def test_rejected_output_is_never_inferred_to_be_delivered(self):
        rows=[json.loads(x) for x in (self.directory/'trace.jsonl').read_text().splitlines()]
        response=next(e for e in rows if e['event']=='model_response')
        response['payload'].update(outcome='failed',failure_category='validation',error='Synthetic rejected output')
        (self.directory/'trace.jsonl').write_text('\n'.join(json.dumps(e) for e in rows))
        r=Records(self.root).run(COMPLETE)
        self.assertTrue(all(not e['delivered'] for e in r['evidence'] if e['owner']=='logs'))
        self.assertIn('Rejected response',str(r['warnings']))

    def test_adapter_does_not_import_inference_or_research_runtime(self):
        for name in ['records.py','main.py']:
            tree=ast.parse((Path(__file__).parents[1]/'app'/name).read_text(encoding='utf-8'))
            modules=[n.module or '' for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)]
            self.assertFalse(any('handoffforge' in m or 'backends' in m or 'optimizer' in m for m in modules))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.client=TestClient(create_app(ROOT))
    def test_health_and_all_read_endpoints_work_without_network_inference(self):
        with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No outbound requests')):
            for path in ['/api/health','/api/overview','/api/runs','/api/runs/'+COMPLETE,'/api/runs/'+FAILED,'/api/runs/'+COMPLETE+'/events','/api/runs/'+COMPLETE+'/agents/coordinator','/api/protocols','/api/experiments','/api/experiments/proposer-v31-20261129']:
                self.assertEqual(self.client.get(path).status_code,200,path)

    def test_execution_mutation_and_generic_file_routes_do_not_exist(self):
        for route in ['/api/run','/api/propose','/api/approve','/api/promote','/api/files','.env','/.env','/data/answers.json','/api/runs/unknown']:
            self.assertIn(self.client.get(route).status_code,[404,400])
        for method in ['post','put','delete','patch']:
            self.assertEqual(getattr(self.client,method)('/api/runs').status_code,405)

    def test_cors_is_local_only_and_sensitive_evaluator_fields_absent(self):
        response=self.client.get('/api/runs/'+COMPLETE,headers={'Origin':'https://untrusted.example'})
        self.assertNotIn('access-control-allow-origin',response.headers)
        raw=response.text
        for value in ['expected_root_cause','diagnostic_sets','explanation_rubric','WANDB_API_KEY','Authorization']:
            self.assertNotIn(value,raw)
        self.assertEqual(response.headers['cache-control'],'no-store')

    def test_foreign_host_is_not_accepted(self):
        self.assertEqual(self.client.get('/api/health',headers={'Host':'attacker.example'}).status_code,400)


if __name__=='__main__':unittest.main()
