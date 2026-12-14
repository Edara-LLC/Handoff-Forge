"""Offline checks for matched triplets, separation, and unchanged paired gates."""
from copy import deepcopy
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
from prototype.reliability_three_arm_holdout import design,runner
from prototype.telemetry.projection import check_payload


def fixtures():
    return [{'id':f'holdout-fixture-{index}','context':{'title':f'Fixture {index}','task':'Carry source uncertainty'},
             'channels':{role:[{'id':f'fixture-{index}-{role}','claim':'Fixture observation','status':'suspected',
                                'confidence':78,'qualification':'Fixture condition'}] for role in design.benchmark.SPECIALISTS}}
            for index in range(4)]


class ThreeArmTests(unittest.TestCase):
    def test_schedule_counterbalances_every_case_and_pair(self):
        visits = design.schedule(fixtures())
        self.assertEqual(len(visits),24)
        self.assertEqual(len({tuple(slot.values()) for slot in visits}),24)
        for case in fixtures():
            first,second = ([row['arm'] for row in visits if row['case']==case['id'] and row['repetition']==repeat]
                            for repeat in (1,2))
            self.assertEqual(set(first),set(design.ARMS))
            self.assertEqual(second,first[::-1])
        for index in range(0,len(visits),3):
            group = visits[index:index+3]
            self.assertEqual(len({(slot['case'],slot['repetition']) for slot in group}),1)

    def test_mocked_96_calls_and_separate_gate_verdicts(self):
        cases = fixtures()
        _,source,_ = design.diagnostic.source_run()
        visits = design.schedule(cases)
        protocols = {arm:{**source['baseline'],'logs':arm+' fixture'} for arm in design.ARMS}
        bindings = {'cases':shared.fingerprint(cases),'count':4}
        settings = {**source['settings'],'max_request_bytes':15000,'max_cost_usd':'0.25'}
        calls = []
        def dispatch(request, timeout):
            wire = json.loads(request.data)
            slot,role_index = divmod(len(calls),4)
            visit = visits[slot]
            role = design.benchmark.ROLES[role_index]
            self.assertEqual(wire['provider'],openrouter.routing())
            self.assertEqual(wire['messages'][0]['content'],protocols[visit['arm']][role])
            body = json.loads(wire['messages'][1]['content'])
            self.assertEqual(set(body),{'context','reports' if role=='coordinator' else 'observations'})
            if role=='coordinator':
                facts = [fact for report in body['reports'].values() for fact in report['facts']]
            else:
                facts = deepcopy(body['observations'])
            if role=='logs' and visit['arm']=='defective':
                facts[0]['confidence'] = 80
            calls.append(wire)
            envelope = {'id':f'gen-three-arm-fixture-{len(calls)}','model':openrouter.MODEL,'provider':'CoreWeave',
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'facts':facts})}}],
                        'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071}}
            response = io.BytesIO(json.dumps(envelope).encode())
            response.status = 200
            return response

        def publish(path,destination,max_calls,max_conversations,seals):
            groups,excluded,omitted = runner.trace.project(path)
            self.assertEqual((len(groups),excluded,omitted,max_calls,max_conversations),(24,[],[],96,24))
            for _,payload in groups:
                check_payload(payload)
                self.assertEqual(len(payload['records']),4)
            return {'states':{'mocked_verified':24}}

        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='holdout-three-arm-fixture-') as temp,
              patch.object(design,'held_cases',return_value=(cases,bindings)),
              patch.object(runner.runner.catalog,'fetch',return_value={'tag':openrouter.ROUTE,'model':openrouter.MODEL,
                'catalog_status':0,'max_completion_tokens':115200,'context_length':128000}),
              patch.object(runner.trace.delivery,'verify_route',return_value='forge-fixture'),
              patch.object(runner.trace.delivery,'deliver',side_effect=publish),
              patch.object(runner.runner.lens_export,'query_spans',return_value=[]),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'three-arm-fixture-key'})):
            path = Path(temp)
            path.rmdir()
            frozen = {'version':'fixture','experiment':path.name,'simulated':False,'model':openrouter.MODEL,
                      'origin':{arm:shared.fingerprint(protocols[arm]) for arm in design.ARMS},'protocols':protocols,
                      'settings':settings,'startup_policy':source['startup_policy'],'schedule':visits,'case_commitments':bindings,
                      'quality':source['quality'],'regressions':source['regressions'],'estimated_spend_usd':'0.06816',
                      'test_receipt_sha256':'fixture','max_request_reservation_usd':'0.01265504',
                      'policy':{'max_agent_attempts':96,'max_coach_attempts':0,'max_evaluator_attempts':0,
                                'max_request_bytes':15000,'max_agent_request_bytes':15000,'max_output_tokens':1800,
                                'max_reserved_tokens':96*(15000+1800+1024),'max_spend_usd':'0.25','seconds':1800},
                      'scope':{'retries':0,'fallbacks':0,'protocol_changes':False,'promotion':False},
                      'telemetry':{'destination':design.prior.DESTINATION,'max_calls':96,'max_conversations':24,'max_spans':192}}
            with patch.object(design,'EXPERIMENT',path),patch.object(design,'configuration',return_value=frozen):
                ready = design.prepare()
                result = runner.execute(ready['fingerprint'])
                with self.assertRaisesRegex(ValueError,'already used'):
                    runner.execute(ready['fingerprint'])
        self.assertEqual(result['counts'],{'agent':96,'coach':0,'evaluator':0})
        self.assertEqual(result['spend']['reported_usd'],'0.06816')
        self.assertTrue(result['complete'])
        test = result['comparisons']['recovered_vs_defective']
        self.assertTrue(test['passed_every_holdout_gate'])
        self.assertEqual(test['aggregates']['parent']['primary'],[16,24])
        self.assertEqual(test['aggregates']['candidate']['primary'],[24,24])
        control = result['comparisons']['recovered_vs_original']
        self.assertFalse(control['passed_every_holdout_gate'])
        self.assertEqual(control['aggregate_primary_delta'],0)
        self.assertEqual(result['telemetry']['states'],{'mocked_verified':24})
