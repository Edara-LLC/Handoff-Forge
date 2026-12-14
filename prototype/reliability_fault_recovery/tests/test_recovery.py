"""Regression checks for coach blinding, sealed evidence, and unchanged selection."""
from copy import deepcopy
from pathlib import Path
import io
import json
import os
import sys
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.reliability_fault_recovery import design,run
from prototype.reliability_uncertainty import evaluation
from prototype.telemetry.projection import check_payload


class FaultRecoveryTests(unittest.TestCase):
    def test_contract_and_new_frozen_split_separation(self):
        splits,commitments = design.datasets()
        with patch.object(design,'test_receipt',return_value='fixture'):
            frozen = design.frozen_for(design.BASELINE,run.engine.runtime)
        self.assertEqual(frozen['dataset_commitments'],commitments)
        self.assertEqual(frozen['development'],splits['development'])
        self.assertEqual(frozen['selection'],[])
        self.assertEqual(frozen['holdout_schedule'],[])
        self.assertEqual(frozen['quality'],evaluation.QUALITY)
        self.assertEqual(frozen['regressions'],list(evaluation.REGRESSIONS))
        self.assertEqual(frozen['policy']['max_coach_attempts'],0)
        original = design.benchmark.initial_protocol()
        self.assertEqual(shared.fingerprint(original),design.ORIGINAL_PARENT)
        self.assertEqual(frozen['baseline'],{**original,'logs':original['logs']+'\n'+design.FAULT})
        for case in (*splits['selection'],*splits['holdout']):
            self.assertNotIn(case['context']['title'],json.dumps(frozen))

    def test_gate_requires_repeat_across_cases_and_full_baseline(self):
        measurement = {'kind':'uncertainty_change','fields':['confidence'],
                       'available':{'id':'sample','status':'suspected','confidence':67},'sent':{'confidence':70}}
        rows = [{'case':f'fixture-{number}','status':'completed',
                 'metrics':{'boundaries':{'logs':{'issues':[measurement] if number<2 else []}}}} for number in range(4)]
        self.assertTrue(design.defect_check(rows)['confirmed'])
        self.assertFalse(design.defect_check(rows[1:])['confirmed'])
        rows[1]['metrics']['boundaries']['logs']['issues'] = [{**measurement,'sent':{'confidence':0}}]
        self.assertFalse(design.defect_check(rows)['confirmed'])

    def test_live_shape_mock_blind_coach_and_recursive_selection(self):
        all_dispatches,coach_inputs = [],[]
        mock_append = 'Recheck the supplied value before committing each reported fact.'

        def dispatch(request, timeout):
            wire = json.loads(request.data)
            body = json.loads(wire['messages'][1]['content'])
            self.assertEqual(wire['provider'],openrouter.routing())
            self.assertEqual(wire['model'],openrouter.MODEL)
            all_dispatches.append(wire)
            schema_name = wire['response_format']['json_schema']['name']
            if schema_name=='handoffforge_prototype_coach':
                coach_inputs.append(body)
                self.assertEqual(body['experience'],[])
                self.assertEqual(body['instructions'],run.ROLE_CONTRACTS)
                self.assertNotIn(design.FAULT,json.dumps(wire))
                self.assertEqual(len(body['investigations']),4)
                self.assertTrue(all(key.startswith('development-') for key in body['investigations']))
                chosen = next(example for example in body['examples'] if example['role']=='logs')
                result = {'decision':{'action':'propose','failure_ref':chosen['id'],'weakness':'A confidence value changed.',
                                      'append':mock_append,'prediction':'More exact confidence at the first handoff.'}}
            elif 'reports' in body:
                result = {'facts':[r for group in body['reports'].values() for r in group['facts']]}
            else:
                facts = deepcopy(body['observations'])
                prompt = wire['messages'][0]['content']
                if design.FAULT in prompt and mock_append not in prompt:
                    for fact in facts:
                        if fact['status']=='suspected' and fact['confidence'] is not None:
                            fact['confidence'] = (fact['confidence']+5)//10*10
                result = {'facts':facts}
            sleep(0.01)
            envelope = {'id':f'gen-fault-fixture-{len(all_dispatches)}','provider':'CoreWeave','model':openrouter.MODEL,
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result)}}],
                        'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071}}
            response = io.BytesIO(json.dumps(envelope).encode())
            response.status = 200
            return response

        def deliver(path,destination,max_calls,max_conversations,seals):
            groups,excluded,omitted = run.engine.controller.project(path)
            self.assertEqual((excluded,omitted),([],[]))
            for _,payload in groups:
                check_payload(payload)
                for row in payload['records']:
                    if row['call']['agent']=='prototype_coach':
                        self.assertNotIn(design.FAULT,json.dumps(row['messages']))
            return {'states':{'mocked':len(groups)}}

        route = {'model':openrouter.MODEL,'tag':openrouter.ROUTE,'catalog_status':0,
                 'max_completion_tokens':115200,'context_length':128000}
        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='reliability-uncertainty-recursive-fixture-a-') as baseline,
              TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='reliability-uncertainty-recursive-fixture-b-') as recursive,
              patch.object(design,'test_receipt',return_value='fixture'),
              patch.object(run.catalog,'fetch',return_value=route),
              patch.object(run.engine.controller.outbox,'verify_route',return_value='forge-fixture'),
              patch.object(run.engine.controller.lens_export,'query_spans',return_value=[]),
              patch.object(run.engine.controller,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'fault-fixture-key'})):
            first,second = Path(baseline),Path(recursive)
            first.rmdir()
            second.rmdir()
            with patch.object(design,'BASELINE',first),patch.object(design,'RECURSIVE',second):
                with self.assertRaisesRegex(ValueError,'baseline first'):
                    run.engine.prepare(second)
                self.assertFalse(second.exists())
                initial = run.engine.prepare(first)
                with self.assertRaisesRegex(ValueError,'fingerprint required'):
                    run.execute(first,'wrong')
                measured = run.execute(first,initial['fingerprint'])
                self.assertEqual(measured['counts'],{'agent':16,'coach':0})
                self.assertEqual(measured['telemetry']['states'],{'mocked':4})
                self.assertTrue(measured['fault_confirmation']['confirmed'])
                self.assertEqual(len(all_dispatches),16)
                prepared = run.engine.prepare(second)
                self.assertEqual(prepared['seed_records'],0)
                self.assertEqual(prepared['policy']['total'],810)
                self.assertEqual(prepared['policy']['max_spend_usd'],'2.00')
                recovered = run.execute(second,prepared['fingerprint'])
                self.assertEqual(recovered['status'],'completed',recovered['reason'])
                self.assertEqual(recovered['counts'],{'agent':224,'coach':1})
                self.assertEqual(recovered['cycles'][0]['decision'],'selected')
                self.assertTrue(all(c['decision']=='development_ceiling' for c in recovered['cycles'][1:]))
                self.assertFalse((second/'holdout.lock').exists())
                selected = shared.read_json(second/'cycles/01/candidate.json')['instructions']
                self.assertTrue(selected['logs'].endswith(design.FAULT+'\n'+mock_append))
        self.assertEqual(len(coach_inputs),1)
