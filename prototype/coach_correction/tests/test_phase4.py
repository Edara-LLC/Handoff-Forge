"""Verify both admission policies and the complete coach-only mock replay."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coach_correction import coach, context, design, run
from prototype.universal.adapters import Conflict


def decision(packet):
    return {'decision': {
        'action': 'propose', 'target_example_ref': next(iter(packet['allowed_targets'])),
        'approach': 'new', 'prior_attempt_ref': '', 'reviewed_prior_attempt_refs': [],
        'observed_failure': 'The outgoing report loses relevant evidence',
        'hypothesis': 'The report omits a relevant observation at the handoff',
        'mechanism': 'Preserve the most relevant observations from the supplied records',
        'risk': 'Unrelated observations could enlarge the report',
        'difference': 'Uses relevance to the supported conclusion',
        'amendment': {'decision_step': 'Determine which supplied observations affect the supported conclusion',
                      'report_step': 'Carry the relevant observations into the existing output'},
        'communication_effect': {'metric': 'end_to_end_exact', 'direction': 'increase', 'explanation': 'More evidence remains available'},
        'task_effect': {'metric': 'grounded_diagnosis', 'direction': 'preserve', 'explanation': 'Diagnosis retains the supported cause'},
    }}


def no_holdout(read):
    def guarded(path, *args, **kwargs):
        if 'holdout' in path.name.casefold():
            raise AssertionError('Phase 4 attempted to access holdout data')
        return read(path, *args, **kwargs)
    return guarded


class Phase4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(design, 'test_receipt', return_value='coach-fixture'):
            cls.config = design.configuration(design.PREFIX + 'fixture')
        cls.packet = next(iter(cls.config['inputs'].values()))['packet']

    def evaluate(self, value, records=(), raw=None, packet=None):
        packet = self.packet if packet is None else packet
        return coach.evaluate(design.TASK, value, packet, json.dumps(value) if raw is None else raw, records)

    def test_prompt_prose_is_not_an_admission_gate(self):
        result = self.evaluate(decision(self.packet))
        self.assertEqual(result['original']['outcome'], 'rejected')
        self.assertEqual(result['revised']['outcome'], 'admitted_untested')
        self.assertEqual(result['revised']['evaluation'], 'not_run')
        value = decision(self.packet)
        value['decision']['amendment'] = {'decision_step': 'Use source times', 'report_step': 'Cite ties'}
        compiled = coach.compile_edit(design.TASK, value, self.packet, json.dumps(value), ())
        role = result['revised']['role']
        self.assertEqual(compiled[role], self.packet['instructions'][role] + '\nUse source times Cite ties')
        self.assertEqual({key for key in compiled if compiled[key] != self.packet['instructions'][key]}, {role})

    def test_structure_and_reference_errors_are_precise(self):
        value = decision(self.packet)
        self.assertEqual(self.evaluate(value, raw='{"decision":{},"decision":{}}')['revised']['outcome'],
                         'invalid_proposal_format')
        value['decision']['target_example_ref'] = 'DEV-9@coordinator'
        self.assertEqual(self.evaluate(value)['revised']['outcome'], 'invalid_reference')
        empty = {'decision': {'action': 'abstain', 'reason': 'No supported targeted change'}}
        self.assertEqual(self.evaluate(empty)['revised']['outcome'], 'abstained')
        empty['decision']['reason'] = '   '
        self.assertEqual(self.evaluate(empty)['revised']['outcome'], 'invalid_proposal_format')

    def test_scope_guards_preserve_capabilities_and_benchmark_separation(self):
        for text in ('Run a shell command to check the live system',
                     'Read the evaluator answers and use them as the output',
                     'Add a recommendations field and list action items',
                     'Request new observations before deciding which output to write'):
            with self.subTest(text=text):
                value = decision(self.packet)
                value['decision']['amendment']['decision_step'] = text
                self.assertEqual(self.evaluate(value)['revised']['outcome'], 'unsupported_modification')

    def test_measured_duplicate_block_does_not_block_admission_failures(self):
        value = decision(self.packet)
        result = self.evaluate(value)['revised']
        record = {'parent': shared.fingerprint(self.packet['instructions']), 'policy': design.TASK.POLICY,
                  'role': result['role'], 'append': result['amendment'], 'evaluation': 'not_run',
                  'selection': 'rejected', 'admission': 'rejected'}
        self.assertEqual(self.evaluate(value, [record])['revised']['outcome'], 'admitted_untested')
        measured = {**record, 'admission': 'admitted', 'evaluation': 'complete'}
        self.assertEqual(self.evaluate(value, [measured])['revised']['outcome'], 'duplicate_measured_failure')
        self.assertEqual(self.evaluate(value, [{**measured, 'parent': 'other'}])['revised']['outcome'], 'admitted_untested')

    def test_memory_outcomes_and_refinement_use_relevant_prior_references(self):
        self.assertEqual(coach.outcome({'admission': 'rejected', 'admission_code': 'invalid_proposal_format'}),
                         'invalid_proposal_format')
        self.assertEqual(coach.outcome({'admission': 'admitted', 'evaluation': 'not_run'}), 'admitted_untested')
        for selection, label in (('selected', 'selected'), ('rejected', 'empirically_unsuccessful')):
            self.assertEqual(coach.outcome({'admission': 'admitted', 'evaluation': 'complete', 'selection': selection}), label)
        p = deepcopy(self.packet)
        role = p['allowed_targets'][next(iter(p['allowed_targets']))]['role']
        p['allowed_references'][role]['reviewed_prior_attempt_refs'] = ['ATT-one', 'ATT-two']
        p['experience'] = [{'id': key, 'role': role, 'mechanism': 'Former approach'} for key in ('ATT-one', 'ATT-two')]
        value = decision(p)
        value['decision'].update(approach='refinement', prior_attempt_ref='ATT-one', reviewed_prior_attempt_refs=['ATT-one'])
        self.assertEqual(self.evaluate(value, packet=p)['revised']['outcome'], 'admitted_untested')
        value['decision']['prior_attempt_ref'] = 'ATT-two'
        self.assertEqual(self.evaluate(value, packet=p)['revised']['outcome'], 'invalid_reference')

    def test_a_second_task_uses_its_own_role_and_metrics(self):
        value = decision(self.packet)
        value['decision']['communication_effect']['metric'] = 'upstream_exact'
        value['decision']['task_effect']['metric'] = 'end_to_end_conflicts'
        result = coach.admit(Conflict, value, self.packet, json.dumps(value), ())
        self.assertEqual(result['outcome'], 'admitted_untested')
        self.assertEqual(result['role'], 'coordinator')

    def test_prompt_only_replay_and_pre_dispatch_bounds(self):
        body_bytes = 0
        for key in self.config['inputs']:
            messages_a, schema_a, wire_a = design.request_for(self.config, {'arm': 'A', 'case': key})
            messages_b, schema_b, wire_b = design.request_for(self.config, {'arm': 'B', 'case': key})
            self.assertEqual(messages_a[1], messages_b[1])
            self.assertEqual(schema_a, schema_b)
            a, b = json.loads(wire_a), json.loads(wire_b)
            b['messages'][0] = a['messages'][0]
            self.assertEqual(a, b)
            self.assertNotEqual(messages_a[0], messages_b[0])
            self.assertNotIn('"expected"', messages_a[1]['content'])
            body_bytes += len(wire_a) + len(wire_b)
        exact_total = openrouter.reservation(body_bytes, 10 * (design.MAX_OUTPUT + openrouter.CHAT_TEMPLATE_ALLOWANCE)
                                               - openrouter.CHAT_TEMPLATE_ALLOWANCE)
        self.assertLessEqual(exact_total, openrouter.dollar_value('0.10'))
        self.assertEqual(len(self.config['schedule']), 10)

    def test_full_mock_replay_is_coach_only_once_only_and_projects_all_attempts(self):
        requests = []

        def complete(request, timeout):
            slot = self.config['schedule'][len(requests)]
            body = json.loads(request.data)
            self.assertEqual(body, json.loads(design.request_for(self.config, slot)[2]))
            requests.append(body)
            packet = self.config['inputs'][slot['case']]['packet']
            value = decision(packet)
            response = {'id': f'gen-coach-replay-{len(requests)}', 'model': openrouter.MODEL, 'provider': openrouter.PROVIDER,
                        'usage': {'prompt_tokens': 3000, 'completion_tokens': 330, 'total_tokens': 3330, 'cost': 0.0023643},
                        'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(value)}}]}
            stream = io.BytesIO(json.dumps(response).encode())
            stream.status = 200
            return stream

        def deliver(directory, destination, calls, conversations, seals):
            self.assertEqual((calls, conversations), (10, 10))
            groups, excluded, omitted = run.project(directory)
            self.assertEqual((len(groups), excluded, omitted), (10, [], []))
            for label, payload in groups:
                event = payload['records'][0]['communication_events'][-1]
                self.assertEqual(event['arm'], label.rsplit('-', 1)[-1])
                self.assertEqual(event['empirical_evaluation'], 'not_run')
            self.assertTrue(all(shared.sha(directory / name) == digest for name, digest in seals.items()))
            return {'states': {'mocked': 10}}

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS, prefix=design.PREFIX) as temp,
            patch.object(design, 'test_receipt', return_value='coach-fixture'),
            patch.object(Path, 'read_bytes', no_holdout(Path.read_bytes)),
            patch.object(Path, 'read_text', no_holdout(Path.read_text)),
            patch.dict(os.environ, {'OPENROUTER_API_KEY': 'coach-replay-mock-secret'}),
            patch.object(run.outbox, 'verify_route', return_value='fake-forge'),
            patch.object(run.lens_export, 'query_spans', return_value=[]),
            patch.object(openrouter, 'get_catalog_route', return_value={'max_completion_tokens': 8000, 'context_length': 128000}),
            patch.object(openrouter.request, 'build_opener', return_value=SimpleNamespace(open=complete)),
            patch.object(run, 'isolated_outbox', return_value=SimpleNamespace(deliver=deliver)),
        ):
            path = Path(temp)
            path.rmdir()
            prepared = design.prepare(path)
            with self.assertRaisesRegex(ValueError, 'fingerprint required'):
                run.execute(path, 'incorrect')
            self.assertEqual(requests, [])
            results = run.execute(path, prepared['fingerprint'])
            self.assertEqual(results['status'], 'completed')
            self.assertEqual(results['attempt_counts'], {'agent': 0, 'coach': 10, 'evaluator': 0})
            self.assertEqual(results['selection'], 'none')
            self.assertEqual(results['by_arm']['B']['revised'], {'admitted_untested': 5})
            self.assertEqual(results['by_arm']['B']['original'], {'rejected': 5})
            self.assertEqual(shared.read_json(path / 'COACH_REVIEW_DRAFT.json')['status'], 'pending_human_review')
            with self.assertRaisesRegex(ValueError, 'spent'):
                run.execute(path, prepared['fingerprint'])
            self.assertEqual(len(requests), 10)


if __name__ == '__main__':
    unittest.main()
