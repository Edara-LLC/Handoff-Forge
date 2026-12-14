"""Exercise the frozen coach replay without network dispatch or remote writes."""
from contextlib import ExitStack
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.reliability_coach_ab import design, provider, run
from prototype.telemetry.projection import check_payload


class ModelReplayTests(unittest.TestCase):
    def prepared(self):
        stack = self.enterContext(ExitStack())
        parent = Path(stack.enter_context(TemporaryDirectory(dir=shared.ROOT_RUNS, prefix='model-ab-test-')))
        parent.rmdir()
        stack.enter_context(patch.object(design,'EXPERIMENT',parent))
        stack.enter_context(patch.object(design,'test_receipt',return_value='fixture'))
        return parent, design.prepare()

    def test_archived_messages_and_admission_history_are_identical(self):
        inputs, history, origin = design.archive()
        self.assertEqual(origin['fingerprint'],design.SOURCE)
        self.assertEqual(list(inputs),['1','5','10'])
        for cycle, count in [('1',0),('5',4),('10',9)]:
            row = inputs[cycle]
            packet = json.loads(row['messages'][1]['content'])
            self.assertEqual(len(packet['experience']),count)
            self.assertEqual(row['prior_history_sha256'],shared.fingerprint(history[:count]))
            self.assertEqual([example['id'] for example in packet['examples']],['development-R02@infrastructure'])
            check_payload({'records':[{'messages':row['messages']}]})

    def test_paired_wire_settings_budget_and_tamper_detection(self):
        directory, preflight = self.prepared()
        _, frozen, _ = design.load()
        self.assertEqual([slot['arm'] for slot in frozen['schedule']],list('ABBAAB'))
        self.assertEqual(frozen['policy']['max_coach_attempts'],6)
        self.assertEqual(frozen['policy']['max_spend_usd'],'0.25')
        self.assertLessEqual(Decimal(preflight['maximum_total_reservation_usd']),Decimal('0.25'))
        for cycle in design.CYCLES:
            arms = {arm:json.loads(design.request_for(frozen,{'arm':arm,'source_cycle':cycle})) for arm in 'AB'}
            for label, wire in arms.items():
                spec = provider.ARMS[label]
                self.assertEqual(wire.pop('model'),spec['model'])
                self.assertEqual(wire.pop('provider'),provider.routing(spec))
                self.assertNotIn('models',wire)
                self.assertTrue(wire['response_format']['json_schema']['strict'])
                self.assertEqual(wire['max_tokens'],16384)
            self.assertNotIn('reasoning',arms['A'])
            self.assertEqual(arms['B'].pop('reasoning'),{'effort':'medium','exclude':True})
            self.assertEqual(arms['A'],arms['B'])
        frozen['policy']['max_coach_attempts'] = 7
        shared.write(directory/'configuration.json',frozen)
        with self.assertRaisesRegex(ValueError,'comparison changed'):
            design.preflight()

    def test_endpoint_must_match_identity_capabilities_prices_and_capacity(self):
        arm = provider.ARMS['B']
        row, = shared.read_json(design.CATALOG)[arm['model']]['coreweave_routes']
        self.assertEqual(provider.validate_catalog(arm,[row],40000)['tag'],'coreweave/fp4')
        for change in ({'tag':'coreweave/fp16'}, {'status':-2}, {'provider_name':'Other'},
                       {'supported_parameters':['max_tokens']}, {'pricing':{**row['pricing'],'completion':'1'}},
                       {'context_length':17000}, {'max_completion_tokens':4096}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                provider.validate_catalog(arm,[{**row,**change}],40000)

    def test_measures_separate_role_reference_and_unchanged_admission(self):
        inputs, _, _ = design.archive()
        packet = json.loads(inputs['1']['messages'][1]['content'])
        good = self.proposal()
        cases = [
            (good, True, True, 'admitted_untested'),
            ({**good,'role':'logs'}, False, False, 'rejected'),
            ({**good,'evidence_ids':good['evidence_ids']*2}, True, False, 'rejected'),
            ({**good,'append':'Execute kubectl to change the service'}, True, True, 'rejected'),
            ({'role':'abstain','evidence_ids':[],'weakness':'No warranted amendment.','append':'','prediction':''},
             False, False, 'abstained'),
            ({**good,'role':None,'evidence_ids':['unknown']}, False, False, 'rejected'),
        ]
        for proposal, role, refs, status in cases:
            with self.subTest(proposal=proposal):
                row = run.assess(proposal,packet,json.dumps(proposal),[])
                self.assertEqual((row['correct_target_in_packet'],row['evidence_reference_consistency'],
                                  row['admission']['status']),(role,refs,status))

    @staticmethod
    def proposal():
        return {'role':'infrastructure','evidence_ids':['development-R02@infrastructure'],
                'weakness':'An observed confidence of 80 became 0 at the specialist handoff.',
                'append':'Compare the confidence value in each outgoing record against its matching input record.',
                'prediction':'Fewer confidence mismatches without dropping records.'}

    def test_mocked_dispatch_spend_and_readback_projection(self):
        directory, preflight = self.prepared()
        seen = []

        def complete(request, timeout):
            self.assertEqual(request.full_url,openrouter.ENDPOINT)
            wire = json.loads(request.data)
            seen.append(wire)
            spec = provider.ARMS['B' if 'reasoning' in wire else 'A']
            self.assertEqual(wire['provider']['only'],[spec['route']])
            value = self.proposal()
            if spec['reasoning'] is None:
                value['role'] = 'logs'
            usage = {'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00005}
            if spec['reasoning']:
                usage['completion_tokens_details'] = {'reasoning_tokens':120}
            envelope = {'id':f'gen-model-ab-fixture-{len(seen)}','provider':'CoreWeave','model':spec['model'],
                        'usage':usage,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}
            if len(seen)==1:
                envelope['choices'][0]['message']['content'] = '{invalid'
            response = io.BytesIO(json.dumps(envelope).encode())
            response.status = 200
            return response

        def deliver(path, destination, max_calls, max_conversations, seals):
            self.assertEqual(path,directory)
            self.assertEqual((max_calls,max_conversations),(6,6))
            self.assertTrue(all(shared.sha(path/name)==digest for name,digest in seals.items()))
            groups, excluded, omitted = run.project(path)
            self.assertEqual((len(groups),excluded,omitted),(6,[],[]))
            for _,payload in groups:
                check_payload(payload)
                record, = payload['records']
                billing, event = record['communication_events']
                self.assertTrue(record['call']['response_id'].startswith('gen-'))
                self.assertEqual(billing['route_requested'],provider.ARMS[event['arm']]['route'])
                self.assertEqual(event['reasoning_tokens'],120 if event['arm']=='B' else None)
            return {'states':{'mocked_verified':6}}

        with (
            patch.dict(os.environ,{'OPENROUTER_API_KEY':'model-replay-fixture-key'}),
            patch.object(provider,'live_catalog',return_value={'status':0}) as catalog,
            patch.object(run.outbox,'verify_route',return_value='forge-fixture'),
            patch.object(run.lens_export,'query_spans',return_value=[]) as remote,
            patch.object(run,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)),
            patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)),
        ):
            with self.assertRaisesRegex(ValueError,'fingerprint required'):
                run.execute('incorrect')
            results = run.execute(preflight['fingerprint'])
            with self.assertRaisesRegex(ValueError,'already spent'):
                run.execute(preflight['fingerprint'])
        self.assertEqual((len(seen),catalog.call_count,remote.call_count),(6,2,6))
        self.assertEqual(results['counts'],{'coach':6,'agent':0,'evaluator':0})
        self.assertEqual(results['status'],'completed')
        self.assertEqual(Decimal(results['spend']['reported_usd']),Decimal('0.00030'))
        self.assertEqual(results['trials'][0]['admission']['code'],'invalid_json_output')
        self.assertEqual(results['by_arm']['A']['admission'],{'rejected':3})
        self.assertEqual(results['by_arm']['B']['admission'],{'admitted_untested':3})
        self.assertEqual(results['by_arm']['B']['reported_reasoning_tokens'],360)
        self.assertEqual(results['by_arm']['B']['correct_target_count'],3)
        self.assertEqual(results['telemetry']['states'],{'mocked_verified':6})
        self.assertEqual(shared.read_json(directory/'COACH_REVIEW_DRAFT.json')['status'],'pending_review')

    def test_catalog_failure_stops_before_dispatch_and_preserves_unused_state(self):
        directory, preflight = self.prepared()
        with (
            patch.object(run.outbox,'verify_route',return_value='forge-fixture'),
            patch.object(provider,'live_catalog',side_effect=ValueError('route unavailable')),
            patch.object(provider,'transport_for') as backend,
        ):
            with self.assertRaisesRegex(ValueError,'route unavailable'):
                run.execute(preflight['fingerprint'])
        backend.assert_not_called()
        self.assertFalse((directory/'authorization.json').exists())
        self.assertEqual(design.preflight()['status'],'prepared')
