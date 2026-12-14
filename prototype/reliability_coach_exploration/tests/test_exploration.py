"""Verify a prompt-only replay against the sealed three-abstention baseline."""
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
from prototype.reliability_coach_exploration import diagnostic, recursive
from prototype.telemetry.projection import check_payload


class ExplorationTests(unittest.TestCase):
    def test_system_prompt_is_the_only_wire_change(self):
        old,_ = diagnostic.comparison_baseline()
        with patch.object(diagnostic.design,'test_receipt',return_value='fixture'):
            fresh = diagnostic.configuration()
        for slot in old['schedule']:
            old_wire = json.loads(diagnostic.design.request_for(old,slot))
            new_wire = json.loads(diagnostic.design.request_for(fresh,slot))
            self.assertEqual(new_wire['messages'][0]['content'],diagnostic.COACH)
            self.assertNotEqual(new_wire['messages'][0],old_wire['messages'][0])
            self.assertEqual(new_wire['messages'][1],old_wire['messages'][1])
            new_wire['messages'][0] = old_wire['messages'][0]
            self.assertEqual(new_wire,old_wire)
        for key in ('settings','policy','scope','schedule','schema','telemetry'):
            self.assertEqual(fresh[key],old[key])
        self.assertLessEqual(Decimal(fresh['maximum_total_reservation_usd']),Decimal('0.10'))
        self.assertEqual(fresh['origin']['comparison_baseline']['fingerprint'],diagnostic.COMPARISON_BASELINE)
        self.assertIs(diagnostic.runner.assess,diagnostic.prior.assess)
        self.assertIs(recursive.interface.compile_edit,diagnostic.prior.interface.compile_edit)

    def test_recursive_scope_does_not_change_benchmark_or_gates(self):
        _,previous,_ = diagnostic.source_run()
        with patch.object(recursive.runner,'diagnostic_basis',return_value={'fixture':True}), \
             patch.object(diagnostic.design,'test_receipt',return_value='fixture'):
            fresh = recursive.runner.frozen_for(recursive.EXPERIMENT)
        self.assertEqual({key for key in fresh if fresh[key]!=previous.get(key)},
                         {'experiment','coach_instruction','coach_schema','sources','test_receipt_sha256',
                          'edit_diagnostic_basis','prior_measured_rejections_sha256'})
        self.assertEqual(fresh['coach_instruction'],diagnostic.COACH)

    def test_mocked_replay_preserves_abstention_and_version_diff(self):
        requests = []

        def dispatch(request, timeout):
            self.assertEqual(request.full_url,openrouter.ENDPOINT)
            wire = json.loads(request.data)
            requests.append(wire)
            self.assertEqual(wire['provider'],openrouter.routing())
            self.assertEqual(wire['messages'][0]['content'],diagnostic.COACH)
            packet = json.loads(wire['messages'][1]['content'])
            ref = next(row for row in packet['examples'] if row['role']=='deployment')
            reply = {'decision':{'action':'abstain','reason':'No fixture-supported edit.'}}
            if len(requests)==1:
                reply = {'decision':{'action':'propose','operation':'APPEND','failure_ref':ref['id'],
                                     'text':'Compare the field to the delivered source before reporting it.',
                                     'weakness':'A fixture value changed at the handoff.',
                                     'prediction':'Improve exact field preservation.'}}
            envelope = {'id':f'gen-exploration-fixture-{len(requests)}','model':openrouter.MODEL,'provider':'CoreWeave',
                        'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071},
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps(reply)}}]}
            response = io.BytesIO(json.dumps(envelope).encode())
            response.status = 200
            return response

        def deliver(directory, destination, max_calls, max_conversations, seals):
            groups,excluded,omitted = diagnostic.runner.project(directory)
            self.assertEqual((len(groups),excluded,omitted,max_calls,max_conversations),(3,[],[],3,3))
            for _,payload in groups:
                check_payload(payload)
            return {'states':{'mocked_verified':3}}

        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='coach-explore-fixture-') as temp,
              patch.object(diagnostic.design,'test_receipt',return_value='fixture'),
              patch.object(diagnostic.prior.provider,'live_catalog',return_value={'status':0}),
              patch.object(diagnostic.runner.outbox,'verify_route',return_value='forge-fixture'),
              patch.object(diagnostic.runner.lens_export,'query_spans',return_value=[]),
              patch.object(diagnostic.runner,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'exploration-fixture-key'})):
            path = Path(temp)
            path.rmdir()
            with patch.object(diagnostic.design,'EXPERIMENT',path):
                ready = diagnostic.prepare()
                result = diagnostic.execute(ready['fingerprint'])
                self.assertEqual(result['counts'],{'coach':3,'agent':0,'evaluator':0})
                self.assertEqual(result['trials'][0]['role'],'deployment')
                self.assertEqual(result['trials'][0]['admission']['status'],'admitted_untested')
                self.assertTrue(result['trials'][0]['version_diff']['unified_diff'])
                self.assertEqual([row['admission']['status'] for row in result['trials'][1:]],['abstained']*2)
                self.assertEqual(result['telemetry']['states'],{'mocked_verified':3})
                with self.assertRaisesRegex(ValueError,'already spent'):
                    diagnostic.execute(ready['fingerprint'])
