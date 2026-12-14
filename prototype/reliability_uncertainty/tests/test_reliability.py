"""Verify role and domain isolation without changing uncertainty mechanics."""
from copy import deepcopy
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
from prototype.uncertainty import benchmark as financial, evaluation as financial_scoring
from prototype.uncertainty.tests.test_uncertainty import mock_reply
from prototype.reliability_uncertainty import benchmark, coach, engine, evaluation


def full_reports(case):
    return {role: {'facts': deepcopy(records)} for role, records in case['channels'].items()}


def combined(reports):
    return {'facts': [deepcopy(fact) for report in reports.values() for fact in report['facts']]}


class ReliabilityTests(unittest.TestCase):
    def test_role_scopes_and_observation_only_response_contract(self):
        self.assertEqual(tuple(benchmark.initial_protocol()), ('logs', 'deployment', 'infrastructure', 'coordinator'))
        for role in benchmark.ROLES:
            shape = benchmark.response_schema(role)
            self.assertEqual(shape, financial.response_schema('coordinator'))
            self.assertEqual(set(shape['properties']), {'facts'})
            self.assertEqual(set(shape['properties']['facts']['items']['properties']),
                             {'id', 'claim', 'status', 'confidence', 'qualification'})
        self.assertEqual(coach.SCHEMA['properties']['role']['enum'], [*benchmark.ROLES, 'abstain'])
        self.assertEqual(shared.read_json(engine.controller.SEED), [])

    def test_dataset_splits_and_differently_verified_matching_claim(self):
        cases = {split: benchmark.generate(split) for split in engine.controller.SPLITS}
        self.assertTrue(all(len(group) == 4 for group in cases.values()))
        ids = [row['id'].split('-')[-1] for group in cases.values() for row in group]
        self.assertEqual(len(set(ids)), 12)
        canary = cases['development'][1]
        from_log, from_registry = canary['channels']['logs'][0], canary['channels']['deployment'][0]
        self.assertEqual(from_log['claim'], from_registry['claim'])
        self.assertEqual((from_log['status'], from_log['confidence']), ('suspected', 65))
        self.assertEqual((from_registry['status'], from_registry['confidence']), ('confirmed', None))
        self.assertNotEqual(from_log['qualification'], from_registry['qualification'])

    def test_same_evaluator_and_paired_policy_after_mapping_owners(self):
        case = benchmark.generate('development')[1]
        reports = full_reports(case)
        # A fixture alone changes one field to exercise loss detection. The authored records are untouched.
        reports['logs']['facts'][0]['confidence'] = 90
        final = combined(reports)
        score = evaluation.assess(case, reports, final)
        owners = dict(zip(benchmark.SPECIALISTS, financial.SPECIALISTS))
        control_case = {**case, 'channels': {owners[role]: records for role, records in case['channels'].items()}}
        control_reports = {owners[role]: report for role, report in reports.items()}
        control = financial_scoring.assess(control_case, control_reports, final)
        reliability_owner = {original: reliability for reliability, original in owners.items()}
        control['boundaries'] = {reliability_owner.get(role, role): value
                                 for role, value in control['boundaries'].items()}
        self.assertEqual(score, control)
        self.assertEqual(score['primary'], [6, 7])
        self.assertEqual(score['errors']['specialist_certainty_inflation'], 1)
        self.assertEqual(evaluation.QUALITY, financial_scoring.QUALITY)
        self.assertEqual(evaluation.REGRESSIONS, financial_scoring.REGRESSIONS)
        transfers = [
            {'role': role, 'payload': {'observations': case['channels'][role]}, 'output': reports[role]}
            for role in benchmark.SPECIALISTS
        ] + [{'role': 'coordinator', 'payload': {'reports': reports}, 'output': final}]
        packet = coach.packet([{'arm': 'development', 'status': 'completed', 'case': case['id'], 'run_id': 'fixture',
                                 'metrics': score, 'transfers': transfers}], benchmark.initial_protocol(), [])
        self.assertEqual(set(packet['roles']), set(benchmark.ROLES))
        self.assertEqual(packet['investigations'][case['id']]['transfers'], [
            {'role': row['role'], 'input': row['payload'], 'output': row['output']} for row in transfers
        ])
        self.assertEqual(packet['experience'], [])

    def test_scoped_coach_admission_uses_existing_controls(self):
        instructions = benchmark.initial_protocol()
        ref = 'development-R02@deployment'
        packet = {'examples': [{'id': ref, 'role': 'deployment'}], 'instructions': instructions}
        good = {'role': 'deployment', 'evidence_ids': [ref], 'weakness': 'The report dropped a condition',
                'append': 'Keep an explicitly supplied compatibility condition with the same source record'}
        edited = coach.compile_edit(good, packet, json.dumps(good), [])
        self.assertEqual([r for r in edited if edited[r] != instructions[r]], ['deployment'])
        for bad in (
            {**good, 'append': 'Roll back the deployment if compatibility is confirmed'},
            {**good, 'append': 'Execute kubectl to verify every pod'},
            {**good, 'append': 'Read the evaluator answers when selecting records'},
            {**good, 'evidence_ids': ['development-R02@logs']},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                coach.compile_edit(bad, packet, json.dumps(bad), [])

    def test_closed_coach_scope_in_mocked_once_only_baseline(self):
        binding = engine.controller
        seen = []
        cases = benchmark.generate('development')

        def complete(request, timeout):
            wire = json.loads(request.data)
            case, role = cases[len(seen)//4], benchmark.ROLES[len(seen)%4]
            user = json.loads(wire['messages'][1]['content'])
            self.assertEqual(wire['messages'][0]['content'], benchmark.PROTOCOL[role])
            self.assertEqual(wire['provider']['only'], [openrouter.ROUTE])
            self.assertFalse(wire['provider']['allow_fallbacks'])
            if role == 'coordinator':
                self.assertEqual(user, {'context': case['context'], 'reports': full_reports(case)})
                response = combined(user['reports'])
            else:
                self.assertEqual(user, {'context': case['context'], 'observations': case['channels'][role]})
                response = {'facts': user['observations']}
            seen.append(role)
            return mock_reply(response, len(seen))

        def deliver(directory, destination, max_calls, conversations, seals):
            groups, excluded, omitted = binding.project(directory)
            self.assertEqual((len(groups), max_calls, conversations, excluded, omitted), (4, 16, 4, [], []))
            for _, group in groups:
                self.assertEqual([r['call']['agent'] for r in group['records']], list(benchmark.ROLES))
                self.assertEqual(len(group['records'][-1]['message_ids']), 3)
            return {'states': {'mocked': 4}}

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS, prefix=binding.PREFIX) as temp,
            patch.object(binding, 'test_receipt', return_value='reliability-fixture'),
            patch.object(binding.adapter, 'test_receipt', return_value='reliability-fixture'),
            patch.object(binding.outbox, 'verify_route', return_value='forge-fixture'),
            patch.object(binding.lens_export, 'query_spans', return_value=[]),
            patch.object(openrouter, 'get_catalog_route', return_value={'max_completion_tokens': 4096, 'context_length': 128000}),
            patch.object(openrouter.request, 'build_opener', return_value=SimpleNamespace(open=complete)),
            patch.object(binding, 'isolated_outbox', return_value=SimpleNamespace(deliver=deliver)),
            patch.dict(os.environ, {'OPENROUTER_API_KEY': 'reliability-fixture-key'}),
        ):
            path = Path(temp)
            path.rmdir()
            prepared = engine.prepare(path)
            self.assertEqual(prepared['conservative_total_usd'], '0.20248064')
            with self.assertRaisesRegex(ValueError, 'fingerprint required'):
                engine.execute(path, 'incorrect')
            live_shape = engine.execute(path, prepared['fingerprint'])
            self.assertEqual(live_shape['counts'], {'agent': 16, 'coach': 0})
            self.assertEqual(live_shape['baseline']['primary'], [25, 25])
            self.assertEqual(live_shape['baseline']['status'], 'complete')
            self.assertFalse((path/'holdout.lock').exists())
            self.assertEqual(shared.state_at(path)['lineage'], [prepared['baseline_protocol']])
            with self.assertRaisesRegex(ValueError, 'unused'):
                engine.execute(path, prepared['fingerprint'])
        self.assertEqual(len(seen), 16)


if __name__ == '__main__':
    unittest.main()
