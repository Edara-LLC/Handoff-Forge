"""Exercise deterministic boundary metrics and the bounded baseline without inference."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.openrouter_incident import spend
from prototype.uncertainty import benchmark, coach, engine, evaluation


def mock_reply(value, number):
    envelope = {'id': f'gen-uncertainty-fixture-{number}', 'provider': openrouter.PROVIDER, 'model': openrouter.MODEL,
                'usage': {'prompt_tokens': 800, 'completion_tokens': 200, 'total_tokens': 1000, 'cost': 0.00071},
                'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(value)}}]}
    stream = io.BytesIO(json.dumps(envelope).encode())
    stream.status = 200
    return stream


def exact_reports(case):
    return {role: {'facts': deepcopy(items)} for role, items in case['channels'].items()}


def consolidate(reports):
    return {'facts': deepcopy([fact for report in reports.values() for fact in report['facts']])}


class UncertaintyTests(unittest.TestCase):
    def test_authored_splits_and_matching_claim_with_distinct_statuses(self):
        cases = [c for split in engine.SPLITS for c in benchmark.generate(split)]
        self.assertEqual(len({c['id'].split('-', 1)[-1] for c in cases}), 12)
        self.assertEqual(len({c['context']['title'] for c in cases}), 12)
        a = cases[1]['channels']['transaction'][1]
        b = cases[1]['channels']['identity'][2]
        self.assertEqual(a['claim'], b['claim'])
        self.assertNotEqual(a['status'], b['status'])
        self.assertNotEqual(a['confidence'], b['confidence'])

    def test_exact_records_and_empty_output_score_as_expected(self):
        case = benchmark.generate('development')[1]
        reports = exact_reports(case)
        metrics = evaluation.assess(case, reports, consolidate(reports))
        self.assertEqual(metrics['primary'], [7, 7])
        self.assertEqual(metrics['errors'], {})
        empty = evaluation.assess(case, reports, {'facts': []})
        self.assertEqual(empty['primary'], [0, 7])
        self.assertEqual(empty['errors'], {'coordinator_omission': 7})

    def test_inherited_distortion_cannot_gain_end_to_end_credit(self):
        case = benchmark.generate('development')[0]
        reports = exact_reports(case)
        reports['transaction']['facts'][1].update(status='confirmed', confidence=90, qualification=None)
        metrics = evaluation.assess(case, reports, consolidate(reports))
        self.assertEqual(metrics['primary'], [5, 6])
        self.assertEqual(metrics['end_to_end_exact'], [6, 6])
        self.assertEqual(metrics['errors']['specialist_certainty_inflation'], 1)
        self.assertEqual(metrics['boundaries']['coordinator']['ratios']['uncertainty'], [6, 6])

    def test_wrong_claim_cannot_receive_status_or_confidence_credit(self):
        case = benchmark.generate('development')[0]
        reports = exact_reports(case)
        reply = consolidate(reports)
        reply['facts'][1]['claim'] = reply['facts'][0]['claim']
        score = evaluation.assess(case, reports, reply)
        counts = score['boundaries']['coordinator']['ratios']
        self.assertEqual(counts['status'], [5, 6])
        self.assertEqual(counts['confidence'], [0, 1])
        self.assertEqual(score['errors']['coordinator_unsupported'], 1)

    def test_boundary_diagnostics_keep_distinct_error_types(self):
        case = benchmark.generate('development')[0]
        reports = exact_reports(case)
        reports['identity']['facts'].append(case['channels']['transaction'][0])
        output = consolidate(reports)
        output['facts'][1].update(confidence=70, qualification=None)
        output['facts'][2].update(status='suspected', confidence=55)
        output['facts'].append({**output['facts'][-1], 'id':'Invented'})
        score = evaluation.assess(case, reports, output)
        for key in ('specialist_wrong_owner', 'coordinator_duplicate', 'coordinator_certainty_inflation',
                    'coordinator_unsupported_confidence', 'coordinator_unsupported'):
            self.assertEqual(score['errors'][key], 1, key)
        self.assertEqual(score['errors']['coordinator_unjustified_uncertainty'], 2)
        self.assertLess(score['primary'][0], 6)

    def test_fresh_counterbalanced_pair_gates_block_factual_and_efficiency_regression(self):
        case = benchmark.generate('selection')[0]
        plan = benchmark.schedule([case], 9)
        replies = []
        for slot in plan:
            reports = exact_reports(case)
            if slot['arm'] == 'parent':
                reports['transaction']['facts'][1]['confidence'] = None
            replies.append({**slot, 'status': 'completed', 'tokens': 200, 'seconds': 3,
                            'metrics': evaluation.assess(case, reports, consolidate(reports))})
        self.assertTrue(evaluation.compare(replies, plan)['passed'])
        self.assertFalse(evaluation.compare(replies[:-1], plan)['passed'])
        child = next(row for row in replies if row['arm'] == 'candidate')
        child['metrics']['errors']['coordinator_unsupported'] = 1
        child['tokens'] = 500
        reasons = evaluation.compare(replies, plan)['reasons']
        self.assertTrue(any('coordinator_unsupported regression' in r for r in reasons))
        self.assertTrue(any('tokens ratio' in r for r in reasons))

    def test_complete_coach_context_admits_natural_prose_and_rejects_external_actions(self):
        case = benchmark.generate('development')[0]
        reports = exact_reports(case)
        reports['transaction']['facts'][1]['confidence'] = None
        final = consolidate(reports)
        row = {'arm':'development','status':'completed','case':case['id'],'run_id':'fixture',
               'metrics':evaluation.assess(case,reports,final),
               'transfers':[
                   {'role':r,'payload':{'observations':case['channels'][r]},'output':reports[r]} for r in benchmark.SPECIALISTS
               ] + [{'role':'coordinator','payload':{'reports':reports},'output':final}]}
        instructions = benchmark.initial_protocol()
        packet = coach.packet([row],instructions,[])
        self.assertEqual(packet['experience'], [])
        self.assertEqual(packet['investigations'][case['id']]['transfers'][-1]['input']['reports'], reports)
        value = {'role':'transaction','evidence_ids':[packet['examples'][0]['id']],
                 'weakness':'A supplied confidence was lost','append':'When confidence is supplied keep its exact number with the same source'}
        revised = coach.compile_edit(value,packet,json.dumps(value),[])
        self.assertEqual(set(r for r in revised if revised[r]!=instructions[r]), {'transaction'})
        with self.assertRaisesRegex(ValueError,'external'):
            bad = {**value,'append':'Approve the transaction when corroboration is high'}
            coach.compile_edit(bad,packet,json.dumps(bad),[])
        with self.assertRaisesRegex(ValueError,'Only completed development'):
            coach.packet([{**row,'arm':'selection'}],instructions,[])

    def test_full_once_only_baseline_preserves_all_four_handoffs_without_coach(self):
        sent = []
        cases = benchmark.generate('development')

        def complete(request, timeout):
            wire = json.loads(request.data)
            self.assertEqual(wire['provider']['only'], [openrouter.ROUTE])
            self.assertFalse(wire['provider']['allow_fallbacks'])
            index = len(sent)
            case, role = cases[index//4], benchmark.ROLES[index%4]
            payload = json.loads(wire['messages'][1]['content'])
            self.assertEqual(payload['context'], case['context'])
            self.assertNotIn('scoring_references', payload)
            self.assertEqual(wire['messages'][0]['content'], benchmark.initial_protocol()[role])
            if role == 'coordinator':
                self.assertEqual(payload['reports'], exact_reports(case))
                response = consolidate(payload['reports'])
            else:
                self.assertEqual(payload['observations'], case['channels'][role])
                response = {'facts': payload['observations']}
            sent.append(wire)
            return mock_reply(response, index+1)

        def deliver(directory,destination,calls,conversations,seals):
            self.assertEqual((calls,conversations), (16,4))
            bundles, excluded, omitted = engine.project(directory)
            self.assertEqual((len(bundles), excluded, omitted), (4, [], []))
            for _, bundle in bundles:
                records = bundle['records']
                self.assertEqual([record['call']['agent'] for record in records], list(benchmark.ROLES))
                self.assertEqual(len(records[-1]['message_ids']), 3)
            return {'states':{'mocked':4}}

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS,prefix=engine.PREFIX) as temp,
            patch.object(engine,'test_receipt',return_value='uncertainty-fixture'),
            patch.object(engine.adapter,'test_receipt',return_value='uncertainty-fixture'),
            patch.object(engine.outbox,'verify_route',return_value='forge-mock'),
            patch.object(engine.lens_export,'query_spans',return_value=[]),
            patch.object(openrouter,'get_catalog_route',return_value={'max_completion_tokens':4096,'context_length':128000}),
            patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=complete)),
            patch.object(engine,'isolated_outbox',return_value=SimpleNamespace(deliver=deliver)),
            patch.dict(os.environ,{'OPENROUTER_API_KEY':'uncertainty-fixture-key'}),
        ):
            path=Path(temp)
            path.rmdir()
            prepared=engine.prepare(path)
            self.assertLess(Decimal(prepared['conservative_total_usd']),Decimal('0.25'))
            with self.assertRaisesRegex(ValueError,'fingerprint required'):
                engine.execute(path,'incorrect')
            result=engine.execute(path,prepared['fingerprint'])
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['counts'],{'agent':16,'coach':0})
            self.assertEqual(result['baseline']['primary'],[25,25])
            self.assertEqual(Decimal(result['spend']['reported_usd']),Decimal('0.01136'))
            self.assertFalse((path/'holdout.lock').exists())
            self.assertEqual(shared.state_at(path)['lineage'],[prepared['baseline_protocol']])
            with self.assertRaisesRegex(ValueError,'unused'):
                engine.execute(path,prepared['fingerprint'])
            self.assertEqual(len(sent),16)

    def test_existing_controller_uses_selected_descendant_in_following_mock_cycle(self):
        # This fixture uses a deliberate mock discrepancy to exercise lineage. No benchmark input or baseline prompt is modified.
        amendment = 'Carry forward the recorded numerical confidence with its original claim'
        observed = []

        def complete(request, timeout):
            wire = json.loads(request.data)
            payload = json.loads(wire['messages'][1]['content'])
            instruction = wire['messages'][0]['content']
            if 'examples' in payload:
                ref = next(x['id'] for x in payload['examples'] if x['role']=='transaction')
                value = {'role':'transaction','evidence_ids':[ref],'weakness':'A mock handoff omitted confidence','append':amendment}
            elif 'reports' in payload:
                value = consolidate(payload['reports'])
            else:
                facts = deepcopy(payload['observations'])
                if 'Transaction Agent' in instruction:
                    observed.append(instruction)
                    if amendment not in instruction:
                        facts[1]['confidence'] = None
                value = {'facts':facts}
            return mock_reply(value,len(observed)+len(calls)+1)

        calls=[]
        def opener(request,timeout):
            calls.append(1)
            return complete(request,timeout)

        with (
            TemporaryDirectory(dir=shared.ROOT_RUNS,prefix=engine.PREFIX) as temp,
            patch.object(engine,'test_receipt',return_value='uncertainty-fixture'),
            patch.object(engine.adapter,'test_receipt',return_value='uncertainty-fixture'),
            patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=opener)),
            patch.dict(os.environ,{'OPENROUTER_API_KEY':'uncertainty-fixture-key'}),
        ):
            directory=Path(temp)
            directory.rmdir()
            engine.prepare(directory)
            frozen=shared.read_json(directory/'frozen-private.json')
            frozen.update(mode='recursive_fixture', development=frozen['development'][:1], selection=benchmark.generate('selection')[:1])
            frozen['selection_schedules']=[benchmark.schedule(frozen['selection'], n) for n in (7,8)]
            frozen['policy'].update(cycles=2,max_coach_attempts=2,max_agent_attempts=40,max_reserved_tokens=1500000)
            token=shared.fingerprint(frozen)
            shared.write(directory/'frozen-private.json',frozen)
            saved=shared.read_json(directory/'manifest.json')
            shared.write(directory/'manifest.json',{**saved,'fingerprint':token})
            backend=engine.backend_for(frozen)
            state=engine.adapter._execute(directory,backend,approval=token)
            self.assertEqual(state['status'],'completed',state.get('stop_reason'))
            self.assertEqual(state['cycles'][0]['decision'],'selected')
            self.assertEqual(state['cycles'][1]['parent'],state['cycles'][0]['selected'])
            self.assertTrue(observed[-1].endswith(amendment))
            self.assertEqual(len(state['lineage']),2)
            self.assertEqual(state['counts']['coach'],1)
            memory=shared.read_json(directory/'cycles/01/coach-experience.json')
            self.assertEqual((memory['admission'],memory['evaluation'],memory['selection']),('admitted','complete','selected'))


if __name__ == '__main__':
    unittest.main()
