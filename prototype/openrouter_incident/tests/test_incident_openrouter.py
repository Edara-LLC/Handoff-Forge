"""Offline validation of the exact incident freeze and cumulative spend guard."""
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))

from handoffforge.backends import ModelError
from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coach_context.tests.test_context import choice
from prototype.incident_reference.tests.test_reference import Fixture
from prototype.openrouter_incident import cli, engine, spend
from prototype.universal import experience


class BudgetTests(unittest.TestCase):
    def test_charges_accumulate_and_unknown_calls_retain_full_reserve(self):
        ledger = spend.initial()
        settings = {'max_tokens': 4096, 'max_request_bytes': 24000}
        wire = b'A' * 10000
        amount = spend.quote(wire, settings, ledger, '1.00')
        ledger['pending'] = {'reserved_usd': str(amount)}
        self.assertFalse(spend.settle(ledger, {'provider': {'actual_cost_usd': '0.0008'}}))
        ledger['pending'] = {'reserved_usd': str(amount)}
        self.assertFalse(spend.settle(ledger, {}))
        self.assertEqual(spend.amounts(ledger), (Decimal('0.0008'), amount))
        ledger['reported_usd'] = '0.99'
        with self.assertRaisesRegex(ValueError, 'Remaining'):
            spend.quote(wire, settings, ledger, '1.00')
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            spend.quote(b'X' * 24001, settings, ledger, '1.00')

    def test_billing_anomaly_is_visible_and_stops(self):
        ledger = {**spend.initial(), 'pending': {'reserved_usd': '0.005'}}
        self.assertTrue(spend.settle(ledger, {'provider': {'actual_cost_usd': '0.00501'}}))
        self.assertEqual(ledger['reported_usd'], '0.00501')


class IncidentTests(unittest.TestCase):
    def test_frozen_replayed_role_packets_with_real_wire_byte_accounting(self):
        directory, frozen, state = engine.continuation.engine.runtime.load(engine.ORIGIN)
        proof, parent, _, _, _ = engine.replay.checked_archive()
        records = engine.historical()
        self.assertEqual(len(records), 7)
        self.assertTrue(all(row['evidence_origin'] == 'genuine_execution' for row in records))
        settings = engine.openrouter_replay.configure(frozen['settings'], 24000)
        for cycle in state['cycles']:
            rows = experience.rows_at(directory / 'cycles' / f"{cycle['cycle']:02d}", 'development')
            active = {**frozen, 'coach_instruction': engine.context.COACH, 'settings': settings}
            packet = engine.context.packet(engine.TASK, rows, parent, records, active)
            self.assertLessEqual(engine.request_size(engine.TASK, packet, active), 24000)
            self.assertEqual(set(packet['role_status']), set(engine.TASK.communication['roles']))
            self.assertEqual(set(packet['allowed_targets']),
                             set(engine.context.schema(engine.TASK, packet)['properties']['target_example_ref']['enum']) - {'none'})
            self.assertTrue({'measured', 'failed_admission'} <= {row['outcome'] for row in packet['experience']})
            self.assertFalse(any(x in json.dumps(packet) for x in ('"expected"', 'selection-', 'holdout-')))
        self.assertEqual(shared.fingerprint(parent), proof['selected'])

    def test_exact_freeze_and_mock_dispatch_persist_cost_and_dynamic_targets(self):
        with TemporaryDirectory(dir=shared.ROOT_RUNS) as tmp, patch.object(engine,'test_receipt',return_value='fixture'), patch.object(
              engine.adapter,'test_receipt',return_value='fixture'), patch.dict(os.environ, {'OPENROUTER_API_KEY':'fixture-key'}), patch(
              'urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
            path = Path(tmp)
            path.rmdir()
            engine.prepare(path)
            report = engine.preflight(path)
            _, frozen, _ = engine.runtime.load(path)
            backend = cli.backend_for(frozen)
            fixture = Fixture(frozen, mode='empty')
            self.assertEqual((report['policy']['cycles'], report['policy']['total']), (5, 445))
            self.assertEqual(report['spend_cap_usd'], '1.00')
            self.assertFalse(report['holdout_execution'])

            def completion(role, messages, payload, *, response_schema):
                active = shared.state_at(path)['openrouter_spend']['pending']
                self.assertEqual(active['wire_sha256'], backend.wire_sha256)
                if len(fixture.calls) >= 25:
                    raise ModelError('Fixture transport failure without billing receipt')
                reply = fixture.complete(role, messages, payload, response_schema=response_schema)
                if role == 'prototype_coach':
                    self.assertEqual(set(response_schema['properties']['target_example_ref']['enum']),
                                     set(payload['allowed_targets']) | {'none'})
                    # An invalid selector is reported and preserved, followed by the next cycle.
                    reply.value = {**choice(payload), 'target_example_ref': 'unknown'}
                    reply.attempt['raw_content'] = json.dumps(reply.value)
                reply.attempt['actual_cost_usd'] = '0.0001'
                return reply

            with patch.object(backend,'complete',side_effect=completion):
                state = engine.runtime.execute(path, backend, approval=report['fingerprint'])
            self.assertEqual(state['counts'], {'agent': 25, 'coach': 1})
            self.assertEqual(state['cycles'][0]['decision'], 'rejected')
            self.assertEqual(state['status'], 'stopped')
            self.assertEqual(state['openrouter_spend']['reported_usd'], '0.0025')
            self.assertGreater(Decimal(state['openrouter_spend']['uncertain_usd']), 0)
            self.assertIsNone(state['openrouter_spend']['pending'])
            self.assertFalse((path/'holdout.lock').exists())


if __name__ == '__main__':
    unittest.main()
