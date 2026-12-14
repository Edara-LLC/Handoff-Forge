"""Offline coverage, isolation, dispatch and evaluator checks."""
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
from prototype import benchmark,experiment as shared
from prototype.conflict_followup_holdout import cases,design,runner
from prototype.telemetry.projection import check_payload


class FollowUpHoldoutTests(unittest.TestCase):
    def test_case_balance_and_expected_pairs(self):
        dataset = cases.generate()
        self.assertEqual(len(dataset),8)
        self.assertEqual(len({row['context']['target'] for row in dataset}),8)
        previous = {entry[1] for group in benchmark.CONTEXTS.values() for entry in group}
        self.assertFalse(previous.intersection(row['context']['target'] for row in dataset))
        self.assertEqual([len(row['expected']['conflicts']) for row in dataset],[1,0,0,0,4,0,1,2])
        for case in dataset:
            expected = case['expected']
            all_records = [row for rows in case['channels'].values() for row in rows]
            self.assertEqual(len(all_records),len({row['id'] for row in all_records}),case['id'])
            self.assertEqual(len(expected['facts']),8)
            self.assertEqual(len(all_records)-len(expected['facts']),3)
            self.assertEqual([len(rows) for rows in case['channels'].values()].count(4),2)
            self.assertEqual(set(map(tuple,expected['conflicts'])),benchmark.conflict_pairs(expected['facts']))
            reports = {role:{'facts':[row for row in rows if row['subject']==case['context']['target']]}
                       for role,rows in case['channels'].items()}
            answer = {'facts':expected['facts'],'conflicts':[{'first':a,'second':b} for a,b in expected['conflicts']]}
            for role,report in reports.items():
                benchmark.validate_report(role,report)
            benchmark.validate_report('coordinator',answer)
            score = benchmark.assess(case,reports,answer)['primary']
            self.assertEqual(score[0],score[1])

    def test_counterbalanced_pairs(self):
        dataset = cases.generate()
        schedule = benchmark.schedule(dataset,design.SCHEDULE_SEED)
        self.assertEqual(len(schedule),32)
        self.assertEqual(len({tuple(row.values()) for row in schedule}),32)
        for case in dataset:
            orders = [[row['arm'] for row in schedule if row['case']==case['id'] and row['repetition']==rep] for rep in (1,2)]
            self.assertEqual(orders[0],orders[1][::-1])
        for index in range(0,len(schedule),2):
            self.assertEqual({(row['case'],row['repetition']) for row in schedule[index:index+2]},
                             {(schedule[index]['case'],schedule[index]['repetition'])})

    def test_mocked_once_only_128_calls_and_private_export_boundary(self):
        fixtures = [{**case,'id':f'fixture-{batch}-{index}'} for batch in range(2)
                    for index,case in enumerate(benchmark.generate('development'))]
        visits = benchmark.schedule(fixtures,design.SCHEDULE_SEED)
        protocols = {'parent':benchmark.initial_protocol(),'candidate':{**benchmark.initial_protocol(),
                     'coordinator':'Test fixture only'}}
        settings = {'base_url':openrouter.BASE_URL,'project':None,'timeout':180,'max_tokens':4096,
                    'temperature':0.2,'top_p':1.0,'max_request_bytes':24000,'max_cost_usd':'0.50',
                    'api_gateway':openrouter.GATEWAY,'underlying_provider':openrouter.PROVIDER,'routing':openrouter.routing()}
        commitment = design.binding(fixtures)
        calls = []

        def dispatch(request,timeout):
            wire = json.loads(request.data)
            slot,role_index = divmod(len(calls),4)
            role,visit = benchmark.ROLES[role_index],visits[slot]
            self.assertEqual(wire['provider'],openrouter.routing())
            self.assertNotIn('models',wire)
            self.assertEqual(wire['messages'][0]['content'],protocols[visit['arm']][role])
            self.assertEqual(wire['max_tokens'],4096)
            body = json.loads(wire['messages'][1]['content'])
            if role=='coordinator':
                self.assertEqual(set(body),{'context','reports'})
                facts = [row for report in body['reports'].values() for row in report['facts']]
                pairs = sorted(benchmark.conflict_pairs(facts)) if visit['arm']=='candidate' else []
                value = {'facts':facts,'conflicts':[{'first':a,'second':b} for a,b in pairs]}
            else:
                self.assertEqual(set(body),{'context','observations'})
                value = {'facts':[row for row in body['observations'] if row['subject']==body['context']['target']]}
            calls.append(wire)
            envelope = {'id':f'gen-conflict-followup-fixture-{len(calls)}','model':openrouter.MODEL,'provider':'CoreWeave',
                        'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}],
                        'usage':{'prompt_tokens':800,'completion_tokens':200,'total_tokens':1000,'cost':0.00071}}
            response = io.BytesIO(json.dumps(envelope).encode())
            response.status = 200
            return response

        def publish(path,destination,max_calls,max_conversations,seals):
            groups,excluded,omitted = runner.trace.project(path)
            self.assertEqual((len(groups),excluded,omitted,max_calls,max_conversations),(32,[],[],128,32))
            for _,payload in groups:
                check_payload(payload)
                self.assertEqual(len(payload['records']),4)
            self.assertTrue(all(shared.sha(path/name)==digest for name,digest in seals.items()))
            return {'states':{'mocked_verified':32}}

        with (TemporaryDirectory(dir=shared.ROOT_RUNS,prefix='conflict-followup-fixture-') as temporary,
              patch.object(design,'held_cases',return_value=(fixtures,commitment)),
              patch.object(design,'preservation',return_value={'count':1}),
              patch.object(design,'test_receipt',return_value='fixture'),
              patch.object(design,'selected_versions',return_value=None),
              patch.object(cases,'generate',return_value=fixtures),
              patch.object(runner.runner.catalog,'fetch',return_value={'tag':openrouter.ROUTE,'model':openrouter.MODEL,
                           'catalog_status':-2,'max_completion_tokens':115200,'context_length':128000}),
              patch.object(runner.trace.delivery,'verify_route',return_value='forge-fixture'),
              patch.object(runner.trace.delivery,'deliver',side_effect=publish),
              patch.object(runner.runner.lens_export,'query_spans',return_value=[]),
              patch.object(openrouter.request,'build_opener',return_value=SimpleNamespace(open=dispatch)),
              patch.dict(os.environ,{'OPENROUTER_API_KEY':'followup-fixture-only-key'})):
            path = Path(temporary)
            path.rmdir()
            frozen = {'version':'fixture','experiment':path.name,'simulated':False,'model':openrouter.MODEL,
                      'study_label':'fixture','origin':{arm:shared.fingerprint(value) for arm,value in protocols.items()},
                      'protocols':protocols,'settings':settings,'startup_policy':{'route':openrouter.ROUTE,
                      'accepted_catalog_statuses':[0,-2]},'schedule':visits,'case_commitments':commitment,
                      'quality':benchmark.QUALITY,'regressions':list(benchmark.REGRESSIONS),
                      'policy':{'max_agent_attempts':128,'max_coach_attempts':0,'max_evaluator_attempts':0,
                                'max_request_bytes':24000,'max_output_tokens':4096,'max_spend_usd':'0.50',
                                'max_reserved_tokens':128*(24000+4096+1024),'seconds':3600},
                      'scope':{'retries':0,'fallbacks':0},'telemetry':{'destination':design.DESTINATION,
                                'max_calls':128,'max_conversations':32,'max_spans':256}}
            with patch.object(design,'EXPERIMENT',path),patch.object(design,'configuration',return_value=frozen):
                ready = design.prepare()
                result = runner.execute(ready['fingerprint'])
                with self.assertRaisesRegex(ValueError,'already run'):
                    runner.execute(ready['fingerprint'])
        self.assertEqual(result['counts'],{'agent':128,'coach':0,'evaluator':0})
        self.assertEqual(result['spend']['reported_usd'],'0.09088')
        self.assertTrue(result['complete'])
        self.assertTrue(result['passed_every_holdout_gate'])
        self.assertGreater(result['arms']['parent']['missed_conflicts'],0)
        self.assertEqual(result['arms']['candidate']['missed_conflicts'],0)
        self.assertEqual(result['arms']['candidate']['false_conflicts'],0)
        self.assertEqual(result['telemetry']['states'],{'mocked_verified':32})


if __name__=='__main__':
    unittest.main()
