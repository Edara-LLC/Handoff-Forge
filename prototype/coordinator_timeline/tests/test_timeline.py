"""Test time semantics and the complete comparison with a mocked provider."""
from collections import Counter
from copy import deepcopy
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coordinator_chronology import design as phase3
from prototype.coordinator_timeline import design, run, timeline


def link(first, second):
    return {'first': first, 'second': second, 'relation': 'before'}


def observation(source, time):
    return {'id': source, 'time': time, 'detail': 'An event description mentions 01:00 local time.'}


def deny_holdout(read):
    def checked(path, *args, **kwargs):
        if 'holdout' in path.name.lower():
            raise AssertionError('Offline timeline comparison accessed holdout data')
        return read(path, *args, **kwargs)
    return checked


class TimelineTests(unittest.TestCase):
    def test_groups_cross_specialist_ties_using_recorded_instants_only(self):
        reports = {'alpha': {'facts': [observation('L2', '2026-01-01T09:01:00-05:00'),
                                       observation('L1', '2026-01-01T09:00:00-05:00')]},
                   'beta': {'facts': [observation('D1', '2026-01-01T14:00:00Z'),
                                      observation('D0', '2026-01-01T15:59:59.500000+02:00')]}}
        original = deepcopy(reports)
        view = timeline.build(reports)
        self.assertEqual([group['recorded_at_utc'] for group in view['groups']],
                         ['2026-01-01T13:59:59.500000Z', '2026-01-01T14:00:00Z', '2026-01-01T14:01:00Z'])
        self.assertCountEqual(view['groups'][1]['observations'], [
            {'source_ref': 'L1', 'specialist': 'alpha', 'recorded_time_as_delivered': '2026-01-01T09:00:00-05:00'},
            {'source_ref': 'D1', 'specialist': 'beta', 'recorded_time_as_delivered': '2026-01-01T14:00:00Z'},
        ])
        self.assertEqual(view['unplaced_observations'], [])
        self.assertNotIn('01:00 local time', json.dumps(view))
        self.assertEqual(reports, original)

    def test_bad_timestamps_are_kept_out_of_comparable_groups(self):
        values = (None, '', '2026-01-01T12:00:00', '2026-01-01T12:00:00-00:00',
                  '2026-02-31T12:00:00Z', '2026-01-01T12:00:00+01:60', '2026-01-01',
                  '2026-01-01T12:00:00.1234567Z', 1767268800, '0001-01-01T00:00:00+01:00')
        facts = [observation(str(i), value) for i, value in enumerate(values)]
        facts.append({'id': 'no-time', 'detail': 'At 12:35 a symptom appeared.'})
        view = timeline.build({'logs': {'facts': facts}})
        self.assertEqual(view['groups'], [])
        self.assertEqual(len(view['unplaced_observations']), len(facts))
        self.assertEqual(Counter(item['reason'] for item in view['unplaced_observations']),
                         {'missing_timestamp': 3, 'ambiguous_timezone': 2, 'malformed_timestamp': 6})
        self.assertEqual([item['recorded_time_as_delivered'] for item in view['unplaced_observations']],
                         [*values, None])

    def test_shadow_flags_unavailable_equal_and_reversed_without_repair(self):
        reports = {'logs': {'facts': [observation('a', '2026-01-01T09:00:00-05:00'),
                                      observation('b', '2026-01-01T14:00:00Z'),
                                      observation('c', '2026-01-01T14:01:00Z'),
                                      observation('bad', None), observation('d', '2026-01-01T14:02:00Z')]},
                   'database': {'facts': [observation('d', '2026-01-01T14:03:00Z')]}}
        raw = [link('a', 'c'), link('b', 'a'), link('c', 'a'), link('bad', 'a'),
               link('absent', 'a'), link('d', 'a'), {'first': 'c'}]
        original = deepcopy(raw)
        result = timeline.shadow_validate(raw, reports)
        self.assertEqual(result['retained'], [link('a', 'c')])
        self.assertEqual(result['issue_counts'],
                         {'equal_timestamp': 1, 'reversed_timestamp': 1,
                          'unavailable_temporal_evidence': 3, 'malformed_relationship': 1})
        self.assertEqual([row['endpoints'] for row in result['flagged'] if 'endpoints' in row], [
            {'bad': 'missing_timestamp'}, {'absent': 'source_not_delivered'}, {'d': 'ambiguous_source_reference'},
        ])
        self.assertEqual(raw, original)
        self.assertEqual(timeline.shadow_validate(None, reports)['issue_counts'], {'malformed_relationships': 1})


class TimelineReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(design, 'test_receipt', return_value='timeline-fixture-receipt'):
            cls.config = design.configuration(design.PREFIX + 'fixture')
        cls.parent = shared.read_json(phase3.EXPERIMENT / 'configuration.json')

    def test_all_archived_requests_differ_only_by_the_recorded_timeline(self):
        self.assertEqual(self.config['prompts'], {'A': self.parent['prompts']['A'], 'B': self.parent['prompts']['A']})
        self.assertNotEqual(self.config['prompts']['B'], self.parent['prompts']['B'])
        for case, item in self.parent['inputs'].items():
            a, schema_a, body_a = design.request_for(self.config, {'case': case, 'arm': 'A'})
            b, schema_b, _ = design.request_for(self.config, {'case': case, 'arm': 'B'})
            self.assertEqual(body_a, json.dumps(item['wire_request']).encode('utf-8'))
            self.assertEqual(a, item['wire_request'])
            self.assertEqual(schema_a, schema_b)
            self.assertIn('evidence_assessment', schema_a['properties'])
            input_a, input_b = (json.loads(wire['messages'][1]['content']) for wire in (a, b))
            timeline_b = input_b.pop(timeline.FIELD)
            self.assertEqual(input_a, input_b)
            b['messages'][1] = a['messages'][1]
            self.assertEqual(a, b)
            placed = [entry for group in timeline_b['groups'] for entry in group['observations']]
            self.assertEqual(timeline_b['unplaced_observations'], [])
            self.assertCountEqual(
                [(row['specialist'], row['source_ref'], row['recorded_time_as_delivered']) for row in placed],
                [(agent, fact['id'], fact['time']) for agent, fact in timeline.observations(input_a['reports'])],
            )
            self.assertEqual(len(placed), len(input_a['allowed_source_refs']))

    def test_spending_and_counterbalancing_preserve_phase3_bounds(self):
        schedule = self.config['schedule']
        self.assertEqual(schedule, self.parent['schedule'])
        self.assertEqual(self.config['scope'], self.parent['scope'])
        self.assertEqual(self.config['telemetry'], self.parent['telemetry'])
        self.assertEqual(self.config['settings'], self.parent['settings'])
        self.assertEqual(len({(row['case'], row['arm'], row['repetition']) for row in schedule}), 24)
        for case in self.config['inputs']:
            orders = {tuple(row['arm'] for row in schedule if row['case'] == case and row['repetition'] == rep)
                      for rep in (1, 2)}
            self.assertEqual(orders, {('A', 'B'), ('B', 'A')})
        self.assertLess(Decimal(self.config['conservative_total_usd']), Decimal('0.25'))

    def test_mocked_full_replay_keeps_raw_and_shadow_separate_and_projects_telemetry(self):
        requests = []
        original = shared.read_json(phase3.EXPERIMENT / 'results.json')
        replies = {(row['case'], row['repetition']): row['value'] for row in original['trials'] if row['arm'] == 'A'}

        def complete(request, timeout):
            slot = self.config['schedule'][len(requests)]
            wire = json.loads(request.data)
            self.assertEqual(wire, design.request_for(self.config, slot)[0])
            requests.append(wire)
            reply = replies[slot['case'], slot['repetition']]
            response = {
                'id': f'gen-timeline-fixture-{len(requests)}', 'model': openrouter.MODEL, 'provider': openrouter.PROVIDER,
                'usage': {'prompt_tokens': 1000, 'completion_tokens': 350, 'total_tokens': 1350, 'cost': 0.0009585},
                'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(reply)}}],
            }
            stream = io.BytesIO(json.dumps(response).encode())
            stream.status = 200
            return stream

        def deliver(directory, destination, max_calls, max_conversations, seals):
            self.assertEqual((max_calls, max_conversations), (24, 12))
            self.assertEqual(shared.state_at(directory)['status'], 'completed')
            self.assertTrue(all(shared.sha(directory / name) == digest for name, digest in seals.items()))
            groups, excluded, omitted = run.project(directory)
            self.assertEqual((len(groups), excluded, omitted), (12, [], []))
            self.assertEqual(sum(len(payload['records']) for _, payload in groups), 24)
            for group, payload in groups:
                for record in payload['records']:
                    event = record['communication_events'][-1]
                    self.assertEqual(event['type'], 'coordinator_timeline_replay')
                    self.assertEqual(event['timeline_in_request'], group.endswith('/B'))
                    self.assertEqual(timeline.FIELD in json.loads(record['messages'][1]['content']), group.endswith('/B'))
                    self.assertTrue(record['call']['raw_content'])
            return {'states': {'mocked': 12}}

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS, prefix=design.PREFIX) as tmp,
            patch.object(design, 'test_receipt', return_value='timeline-fixture-receipt'),
            patch.dict(os.environ, {'OPENROUTER_API_KEY': 'timeline-mock-key'}),
            patch.object(Path, 'read_bytes', deny_holdout(Path.read_bytes)),
            patch.object(Path, 'read_text', deny_holdout(Path.read_text)),
            patch.object(run.runner.outbox, 'verify_route', return_value='forge-fixture'),
            patch.object(run.runner.lens_export, 'query_spans', return_value=[]),
            patch.object(openrouter, 'get_catalog_route', return_value={'max_completion_tokens': 8192,
                                                                      'context_length': 128000}),
            patch.object(openrouter.request, 'build_opener', return_value=SimpleNamespace(open=complete)),
            patch.object(run.runner, 'isolated_outbox', return_value=SimpleNamespace(deliver=deliver)),
        ):
            directory = Path(tmp)
            directory.rmdir()
            frozen = design.prepare(directory)
            with self.assertRaisesRegex(ValueError, 'fingerprint required'):
                run.execute(directory, 'incorrect')
            self.assertEqual(requests, [])
            results = run.execute(directory, frozen['fingerprint'])
            self.assertEqual(results['attempt_counts'], {'agent': 24, 'coach': 0})
            self.assertEqual(results['spend']['reported_usd'], '0.0230040')
            for arm in 'AB':
                summary = results['aggregate'][arm]
                self.assertEqual(summary['metrics'], original['aggregate']['A']['metrics'])
                self.assertEqual(summary['chronology_diagnostics'], original['aggregate']['A']['chronology_diagnostics'])
                self.assertEqual(summary['chronology_shadow']['flagged_items'], {'equal_timestamp': 2})
                shadow = summary['chronology_shadow']['diagnostics']
                self.assertEqual((shadow['required_covered'], shadow['required_total']), (18, 46))
                self.assertEqual(shadow['invalid']['equal_timestamp'], 0)
            for row in results['trials']:
                attempt = shared.read_json(directory / row['attempt_file'])
                self.assertEqual(row['value'], replies[row['case'], row['repetition']])
                self.assertEqual(json.loads(attempt['raw_content']), row['value'])
            with self.assertRaisesRegex(ValueError, 'spent'):
                run.execute(directory, frozen['fingerprint'])
            self.assertEqual(len(requests), 24)


if __name__ == '__main__':
    unittest.main()
