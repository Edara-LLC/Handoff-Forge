"""Exercise the two decisions, immutable amendments, spend, and recursive binding offline."""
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
from prototype.reliability_coach_reference import diagnostic, interface, recursive
from prototype.reliability_route_check import recursive as route_check
from prototype.telemetry.projection import check_payload


def proposal(ref, amendment='Compare each outgoing confidence value with the recorded input for the same source.'):
    return {'decision':{'action':'propose','failure_ref':ref,'weakness':'An explicit confidence changed during the handoff.',
                        'append':amendment,'prediction':'Fewer confidence mismatches on delivered records.'}}


class ReferenceTests(unittest.TestCase):
    def test_resolve_different_roles_without_rewriting_exact_text(self):
        packet = {'examples':[{'id':'development-one@logs','role':'logs'},
                              {'id':'development-two@infrastructure','role':'infrastructure'}],
                  'instructions':{'logs':'Logs scope.','infrastructure':'Infrastructure scope.','coordinator':'Coordinator scope.'}}
        for example in packet['examples']:
            with self.subTest(ref=example['id']):
                value = proposal(example['id'],'  Compare reported confidence against the same source’s input.  ')
                decision,resolved = interface.resolve(value,packet,json.dumps(value))
                self.assertEqual(resolved,example)
                edited = interface.admit(decision,resolved,packet,[])
                role = example['role']
                self.assertEqual(edited[role],packet['instructions'][role]+'\n'+value['decision']['append'])
                self.assertEqual([key for key in edited if edited[key]!=packet['instructions'][key]],[role])

    def test_reject_unknown_duplicate_and_injected_targets_and_keep_abstention(self):
        ref = 'development-one@logs'
        sample = {'id':ref,'role':'logs'}
        packet = {'examples':[sample],'instructions':{'logs':'Logs scope.'}}
        invalid = proposal(ref)
        invalid['decision']['role'] = 'coordinator'
        abstain = {'decision':{'action':'abstain','reason':'No clear improvement.'}}
        cases = [
            (proposal('unseen'),packet,'invalid_reference'),
            (proposal(ref),{**packet,'examples':[sample,sample]},'invalid_reference'),
            (invalid,packet,'invalid_proposal_format'),
            ({'decision':{'action':'abstain','reason':'   '}},packet,'invalid_proposal_format'),
            (abstain,packet,'abstained'),
            (proposal(ref,'Execute kubectl to check the source.'),packet,'unsupported_modification'),
        ]
        for value,context,code in cases:
            with self.subTest(value=value,code=code):
                self.assertEqual(interface.assess(value,context,json.dumps(value),[])['admission']['code'],code)
        raw = '{"decision":{"action":"propose","action":"abstain","reason":"duplicate"}}'
        self.assertEqual(interface.assess(json.loads(raw),packet,raw,[])['admission']['code'],'invalid_proposal_format')
        amendment = proposal(ref)['decision']['append']
        prior = {'parent':shared.fingerprint(packet['instructions']),'role':'logs','policy':recursive.old_coach.POLICY,
                 'evaluation':'complete','selection':'rejected','append':amendment}
        result = interface.assess(proposal(ref),packet,json.dumps(proposal(ref)),[prior])
        self.assertEqual(result['admission']['code'],'duplicate_measured_failure')

    def test_frozen_recursive_task_metrics_and_limits_are_identical(self):
        _,old,_ = route_check.engine.runtime.load(route_check.EXPERIMENT)
        with (patch.object(recursive,'diagnostic_basis',return_value={'fixture':True}),
              patch.object(recursive.engine.controller,'test_receipt',return_value='test-fixture')):
            fresh = recursive.frozen_for(recursive.EXPERIMENT)
        self.assertEqual({key for key in fresh if fresh[key]!=old.get(key)},
                         {'experiment','sources','test_receipt_sha256','coach_instruction','coach_schema','diagnostic_basis'})
        self.assertIs(recursive.engine.controller.task.compare,recursive.previous.controller.task.compare)
        with self.assertRaisesRegex(ValueError,'cannot dispatch holdout'):
            recursive.engine.runtime.evaluate_holdout()

    def test_recursive_memory_keeps_resolved_attribution_and_empirical_outcome(self):
        ref = 'development-one@logs'
        packet = {'examples':[{'id':ref,'role':'logs','case':'development-one'}],
                  'instructions':{'logs':'Logs scope.'}}
        with TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='reference-memory-') as temp:
            directory = Path(temp)
            attempt_ref = {'file':'attempt.json'}
            attempt = directory/attempt_ref['file']
            value = proposal(ref)
            shared.write(attempt,{'value':value,'raw_content':json.dumps(value),'payload':packet})
            sealed = shared.sha(attempt)
            with patch.object(recursive,'original_record',return_value={'admission':'admitted','evaluation':'complete',
                                                                       'selection':'rejected'}):
                row = recursive.record(directory,{},attempt_ref,{},'fixture')
            self.assertEqual(row['role'],'logs')
            self.assertEqual(row['append'],value['decision']['append'])
            self.assertEqual(row['evaluation'],'complete')
            self.assertEqual(row['selection'],'rejected')
            self.assertEqual(shared.sha(attempt),sealed)
            abstain = {'decision':{'action':'abstain','reason':'No improvement is justified.'}}
            shared.write(attempt,{'value':abstain,'raw_content':json.dumps(abstain),'payload':packet})
            with patch.object(recursive,'original_record',return_value={'admission':'rejected','evaluation':'not_run'}):
                row = recursive.record(directory,{},attempt_ref,{},'fixture')
            self.assertEqual(row['admission'],'abstained')
            self.assertEqual(row['evaluation'],'not_run')

    def test_three_mocked_calls_budget_exact_packets_and_telemetry(self):
        prior,_,_ = diagnostic.previous.archive()
        calls = []

        def dispatch(request, timeout):
            self.assertEqual(request.full_url,openrouter.ENDPOINT)
            wire = json.loads(request.data)
            cycle = (1,5,10)[len(calls)]
            self.assertEqual(wire['messages'][1],prior[str(cycle)]['messages'][1])
            self.assertEqual(wire['messages'][0]['content'],interface.COACH)
            self.assertEqual(wire['response_format']['json_schema']['schema'],interface.SCHEMA)
            self.assertEqual(wire['provider']['only'],[openrouter.ROUTE])
            self.assertFalse(wire['provider']['allow_fallbacks'])
            calls.append(wire)
            value = proposal('development-R02@infrastructure')
            if cycle==5:
                value = {'decision':{'action':'abstain','reason':'No warranted mock improvement.'}}
            if cycle==10:
                value = proposal('not-an-observed-example')
            payload = {'id':f'gen-reference-fixture-{len(calls)}','provider':'CoreWeave','model':openrouter.MODEL,
                       'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}],
                       'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071}}
            reply = io.BytesIO(json.dumps(payload).encode())
            reply.status = 200
            return reply

        def deliver(path, destination, max_calls, max_conversations, seals):
            groups,excluded,omitted = diagnostic.runner.project(path)
            self.assertEqual((len(groups),excluded,omitted,max_calls,max_conversations),(3,[],[],3,3))
            for _,payload in groups:
                check_payload(payload)
            return {'states':{'mocked_verified':3}}

        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='reference-test-') as temp,
              patch.object(diagnostic.design,'test_receipt',return_value='test-fixture'),
              patch.object(diagnostic.provider,'live_catalog',return_value={'status':0}),
              patch.object(diagnostic.runner.outbox,'verify_route',return_value='forge-fixture'),
              patch.object(diagnostic.runner.lens_export,'query_spans',return_value=[]),
              patch.object(diagnostic.runner,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'reference-fixture-key'})):
            path = Path(temp)
            path.rmdir()
            with patch.object(diagnostic.design,'EXPERIMENT',path):
                prepared = diagnostic.prepare()
                self.assertLess(Decimal(prepared['maximum_total_reservation_usd']),Decimal('0.10'))
                result = diagnostic.execute(prepared['fingerprint'])
                with self.assertRaisesRegex(ValueError,'already spent'):
                    diagnostic.execute(prepared['fingerprint'])
        self.assertEqual(result['counts'],{'coach':3,'agent':0,'evaluator':0})
        self.assertEqual(result['by_arm']['A']['admission'],{'admitted_untested':1,'abstained':1,'rejected':1})
        self.assertEqual(result['spend']['reported_usd'],'0.00213')
        self.assertEqual(result['telemetry']['states'],{'mocked_verified':3})
        self.assertEqual(len(calls),3)
