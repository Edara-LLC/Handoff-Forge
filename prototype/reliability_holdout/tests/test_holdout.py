"""Verify the frozen holdout path with fixture data and no network calls."""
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
from prototype.reliability_holdout import design, run, trace
from prototype.reliability_uncertainty import benchmark, evaluation
from prototype.telemetry.projection import check_payload


def fixtures():
    return [dict(id=f'holdout-fixture-{number}',context={'title':f'Fixture {number}','task':'Carry supplied records'},
                 channels={role:[{'id':f'F{number}-{role}','claim':'Fixture observation','status':'suspected',
                                   'confidence':77,'qualification':'Fixture condition'}] for role in benchmark.SPECIALISTS})
            for number in range(4)]


class HoldoutTests(unittest.TestCase):
    def test_original_lineage_and_case_commitments_with_counterbalance(self):
        with patch.object(design,'test_receipt',return_value='fixture'):
            f = design.configuration()
        self.assertEqual(f['origin']['parent'],design.PARENT)
        self.assertEqual(f['origin']['candidate'],design.CHILD)
        self.assertEqual(f['case_commitments']['cases'],design.HOLDOUT)
        self.assertEqual(f['origin']['selected_cycle'],4)
        self.assertEqual(f['quality'],evaluation.QUALITY)
        self.assertEqual(f['regressions'],list(evaluation.REGRESSIONS))
        self.assertEqual(f['policy']['max_agent_attempts'],64)
        self.assertEqual(f['policy']['max_spend_usd'],'0.25')
        self.assertEqual(f['policy']['max_coach_attempts'],0)
        self.assertEqual(f['telemetry']['max_spans'],128)
        self.assertEqual(f['settings']['routing'],openrouter.routing())
        self.assertFalse({'cases','coach_schema','coach_instruction'}.intersection(f))
        grouped = {}
        for left,right in zip(f['schedule'][::2],f['schedule'][1::2],strict=True):
            self.assertEqual((left['case'],left['repetition']),(right['case'],right['repetition']))
            grouped.setdefault(left['case'],set()).add((left['arm'],right['arm']))
        self.assertEqual(len(grouped),4)
        self.assertTrue(all(orders=={('parent','candidate'),('candidate','parent')} for orders in grouped.values()))

    def test_transport_stops_before_over_budget_request(self):
        ledger = run.engine.spend.initial()
        ledger['reported_usd'] = '0.2499'
        with self.assertRaisesRegex(ValueError,r'\$0.25 budget'):
            run.engine.budget.quote(b'a'*2000,{'max_tokens':1800,'max_request_bytes':15000},ledger,'0.25')

    def test_once_only_mocked_pairs_keep_gate_failure_distinct_from_aggregate_gain(self):
        cases = fixtures()
        commit = {'cases':design.HOLDOUT,'scoring_references':shared.fingerprint(benchmark.references(cases)),
                  'snapshot_sha256':'fixture','count':4}
        protocols,_,_,_ = design.selected_protocols()
        calls,regressed = [],set()

        def complete(request, timeout):
            wire = json.loads(request.data)
            trial = frozen['schedule'][len(calls)//4]
            role = benchmark.ROLES[len(calls)%4]
            expected = protocols[trial['arm']][role]
            self.assertEqual(request.full_url,openrouter.ENDPOINT)
            self.assertEqual(wire['messages'][0]['content'],expected)
            self.assertEqual(wire['provider'],openrouter.routing())
            self.assertNotIn('models',wire)
            payload = json.loads(wire['messages'][1]['content'])
            self.assertEqual(set(payload),{'context','reports' if role=='coordinator' else 'observations'})
            facts = ([row for report in payload['reports'].values() for row in report['facts']]
                     if role=='coordinator' else deepcopy(payload['observations']))
            if role=='infrastructure' and (trial['case'].endswith('1') and trial['arm']=='parent' or
                      trial['case'].endswith('0') and trial['arm']=='candidate' and trial['repetition']==1):
                facts[0]['confidence'] = 0
                regressed.add((trial['case'],trial['repetition'],trial['arm']))
            calls.append(trial)
            envelope = {'id':f'gen-holdout-fixture-{len(calls)}','provider':'CoreWeave','model':openrouter.MODEL,
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'facts':facts})}}],
                        'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071}}
            reply = io.BytesIO(json.dumps(envelope).encode())
            reply.status = 200
            return reply

        def publish(path, destination, max_calls, max_conversations, seals):
            groups,excluded,omitted = trace.project(path)
            self.assertEqual((len(groups),excluded,omitted,max_calls,max_conversations),(16,[],[],64,16))
            self.assertTrue(destination['includes_holdout'])
            for _,payload in groups:
                check_payload(payload)
                self.assertEqual(len(payload['records']),4)
                self.assertEqual(len(payload['records'][-1]['message_ids']),3)
                self.assertNotIn('qualification_preservation',json.dumps(payload))
            return {'states':{'mocked_verified':16}}

        route = {'tag':openrouter.ROUTE,'model':openrouter.MODEL,'catalog_status':0,'context_length':128000,
                 'max_completion_tokens':115200}
        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='holdout-fixture-') as temp,
              patch.object(design,'test_receipt',return_value='fixture'),
              patch.object(design,'held_cases',return_value=(cases,commit)),
              patch.object(run.catalog,'fetch',return_value=route),
              patch.object(trace.delivery,'verify_route',return_value='forge-fixture'),
              patch.object(trace.delivery,'deliver',side_effect=publish),
              patch.object(run.lens_export,'query_spans',return_value=[]),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'holdout-fixture-key'})):
            path = Path(temp)
            path.rmdir()
            with patch.object(design,'EXPERIMENT',path):
                prepared = design.prepare()
                _,frozen,_ = design.load()
                self.assertNotIn('Fixture observation',json.dumps(frozen))
                with self.assertRaisesRegex(ValueError,'fingerprint required'):
                    run.execute('wrong')
                result = run.execute(prepared['fingerprint'])
                with self.assertRaisesRegex(ValueError,'already used'):
                    run.execute(prepared['fingerprint'])
        self.assertEqual(len(calls),64)
        self.assertEqual(len(regressed),3)
        self.assertEqual(result['counts'],{'agent':64,'coach':0,'evaluator':0})
        self.assertTrue(result['complete'] and result['aggregate_primary_improved'])
        self.assertFalse(result['passed_every_holdout_gate'])
        reasons = result['regression_and_efficiency_checks']['reasons']
        self.assertIn('holdout-fixture-0 specialist_confidence_changed regression',reasons)
        self.assertEqual(result['aggregates']['parent']['confidence']['end_to_end_preservation'],[22,24])
        self.assertEqual(result['aggregates']['candidate']['confidence']['end_to_end_preservation'],[23,24])
        self.assertEqual(result['aggregates']['candidate']['qualification_preservation'],[24,24])
        self.assertEqual(result['spend']['reported_usd'],'0.04544')
        self.assertEqual(result['telemetry']['states'],{'mocked_verified':16})
