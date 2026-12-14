"""Offline checks for independent, restart-safe automatic telemetry."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from prototype import experiment as original
from prototype.telemetry import cli, outbox, projection

STAMP = '2026-12-09T04:00:00+00:00'
KEY = 'test-placeholder-agent-lens-key'


def sample():
    usage = {'input_tokens':20,'output_tokens':4,'total_tokens':24,'total_derived':False,'complete':True}
    call = {'agent':'logs','call_id':'fixture-call','requested_model':'fixture-model','response_model':'fixture-model',
            'response_id':'fixture-response','raw_content':'{"facts":[]}','started_at':STAMP,'ended_at':STAMP,
            'token_usage':usage,'finish_reason':'stop','outcome':'returned','failure_category':''}
    row = {'call':call,'messages':[{'role':'system','content':'fixture instruction'},
                                   {'role':'user','content':'{"observations":[]}' }],
           'request_event_id':'fixture-call:request','provider_settings':{'max_tokens':4096},
           'protocol_fingerprint':'fixture-parent','response_format':{'type':'json_object'},'message_ids':['handoff'],
           'communication_events':[{'type':'experiment_cycle_provenance','cycle':1,'selected_after_cycle':'fixture-parent'}]}
    return {'metadata':{'run_id':'automatic-fixture','case_id':'fixture','protocol_version':'fixture',
                        'protocol_fingerprint':'fixture-parent','provider_settings':{'max_tokens':4096}},
            'records':[row],'source_digest':'fixture-digest'}


def spans_for(payload):
    row = payload['records'][0]
    call = row['call']
    common = {'conversation_id':'handoffforge-'+payload['metadata']['run_id'],'trace_id':'fixture-trace'}
    attrs = {'handoffforge':{'call_id':call['call_id'],'protocol_fingerprint':row['protocol_fingerprint'],
                            'response_format':json.dumps(row['response_format']),
                            'message_ids':json.dumps(row['message_ids']),'original_usage':json.dumps(call['token_usage']),
                            'communication_events':json.dumps(row['communication_events'])},
             'gen_ai':{'request':row['provider_settings']}}
    return [{**common,'span_id':'invoke','operation_name':'invoke_agent','agent_name':call['agent'],
             'raw_span_dump':json.dumps({'attributes':attrs})},
            {**common,'span_id':'chat','operation_name':'chat','parent_span_id':'invoke',
             'input_messages':row['messages'],'output_messages':[{'role':'assistant','content':call['raw_content']}],
             'response_id':call['response_id'],'request_model':call['requested_model'],'response_model':call['response_model'],
             'request_max_tokens':4096,'started_at':STAMP,'ended_at':STAMP,'input_tokens':20,'output_tokens':4,
             'raw_span_dump':json.dumps({'attributes':attrs})}]


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.pending = self.directory/'telemetry/outbox'
        self.payload = sample()
        self.store = {}
        self.env = patch.dict('os.environ',{'WANDB_API_KEY':KEY,'WF_TRACE_SERVER_URL':'','WANDB_BASE_URL':'https://api.wandb.ai'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.net = patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network access'))
        self.net.start()
        self.addCleanup(self.net.stop)
        self.query = patch.object(outbox.lens_export,'query_spans',side_effect=self.read).start()
        self.writer = patch.object(outbox.lens_export,'_export_model_records',side_effect=self.write).start()
        self.addCleanup(patch.stopall)

    def read(self,project,conversation,key):
        self.assertEqual((project,key),(outbox.PROJECT,KEY))
        return self.store.get(conversation,[])

    def write(self,metadata,records,project,path,*,source_digest):
        self.assertEqual(project,outbox.PROJECT)
        stored = spans_for({'metadata':metadata,'records':records})
        self.store['handoffforge-'+metadata['run_id']] = stored
        receipt = {'status':'verified_by_readback','flush_returned':True}
        original.write(path,receipt)
        original.write(path.with_suffix('.remote.json'),{'spans':stored})
        return receipt

    def new_job(self):
        return outbox.enqueue(self.pending,'01/development/fixture',self.payload)

    def terminal(self):
        state = {'status':'completed','counts':{'agent':4,'coach':1},'selected':'selected-child',
                 'lineage':['parent','selected-child'],'test_score':0.9922,'attempts':[]}
        original.save_state(self.directory,state)
        return state,{name:original.sha(self.directory/name) for name in ('state.json','state-seal.json')}

    def test_automatic_run_publishes_after_terminal_state(self):
        plan = {'fingerprint':'combined','inference_fingerprint':'inference','telemetry':{
            'mode':'agent_lens','destination':outbox.SCOPE,'max_calls':8,'max_conversations':4}}

        def execute(path,backend,*,approval):
            self.assertEqual(approval,'inference')
            self.assertEqual(self.writer.call_count,0)
            return self.terminal()[0]

        with patch.object(cli,'load_plan',return_value=(self.directory,{},None,plan)), \
             patch.object(cli.experiment.runtime,'preflight'), \
             patch.object(cli.experiment.runtime,'execute',side_effect=execute), \
             patch.object(outbox,'sealed_groups',return_value=([('01/coach',self.payload)],[],[])):
            result = cli.run(self.directory,'combined',object())
        self.assertEqual(result['experiment_status'],'completed')
        self.assertEqual(result['selected'],'selected-child')
        self.assertEqual(result['telemetry']['states'],{'verified':1})
        self.assertEqual(original.state_at(self.directory)['test_score'],0.9922)
        self.assertEqual(self.writer.call_count,1)
        job = outbox.read_job(next(self.pending.glob('*.json')))
        self.assertIn('uploaded',[row['state'] for row in job['history']])

    def test_duplicate_local_and_already_uploaded_remote(self):
        job = self.new_job()
        self.assertEqual(self.new_job(),job)
        self.store['handoffforge-automatic-fixture'] = spans_for(self.payload)
        self.assertEqual(outbox.process(job,KEY),'verified')
        self.assertEqual(outbox.process(job,KEY),'verified')
        self.assertEqual(self.writer.call_count,0)
        self.assertEqual(self.query.call_count,1)

    def test_restart_after_upload_uses_readback_without_resend(self):
        job = self.new_job()

        def crash(*args,**kwargs):
            self.write(*args,**kwargs)
            raise KeyboardInterrupt()

        self.writer.side_effect = crash
        with self.assertRaises(KeyboardInterrupt):
            outbox.process(job,KEY)
        durable = outbox.read_job(job)
        self.assertEqual(durable['status'],'pending')
        self.assertTrue(durable['submission_possible'])
        self.writer.side_effect = AssertionError('No resend allowed')
        self.assertEqual(outbox.process(job,KEY),'verified')
        self.assertEqual(self.writer.call_count,1)

    def test_pre_upload_read_failure_retains_safe_retry(self):
        job = self.new_job()
        self.query.side_effect = RuntimeError('Readback service unavailable')
        self.assertEqual(outbox.process(job,KEY),'failed')
        self.assertFalse(outbox.read_job(job)['submission_possible'])
        self.assertEqual(self.writer.call_count,0)
        self.query.side_effect = self.read
        self.assertEqual(outbox.process(job,KEY),'verified')
        self.assertEqual(self.writer.call_count,1)

    def test_uncertain_upload_failure_never_resends(self):
        job = self.new_job()
        self.writer.side_effect = RuntimeError('Remote send failed')
        self.assertEqual(outbox.process(job,KEY),'failed')
        self.assertTrue(outbox.read_job(job)['submission_possible'])
        self.assertEqual(outbox.process(job,KEY),'failed')
        self.assertEqual(self.writer.call_count,1)

    def test_readback_mismatch_remains_failed_until_it_matches(self):
        job = self.new_job()

        def wrong_usage(*args,**kwargs):
            receipt = self.write(*args,**kwargs)
            rows = self.store['handoffforge-automatic-fixture']
            rows[1]['input_tokens'] += 5
            path = args[3]
            original.write(path.with_suffix('.remote.json'),{'spans':rows})
            return receipt

        self.writer.side_effect = wrong_usage
        self.assertEqual(outbox.process(job,KEY),'failed')
        self.assertIn('uploaded',[r['state'] for r in outbox.read_job(job)['history']])
        self.assertEqual(outbox.process(job,KEY),'failed')
        self.store['handoffforge-automatic-fixture'] = spans_for(self.payload)
        self.assertEqual(outbox.process(job,KEY),'verified')
        self.assertEqual(self.writer.call_count,1)

    def test_unauthorized_route_and_private_fields_rejected(self):
        with self.assertRaisesRegex(ValueError,'Unauthorized Agent Lens'):
            outbox.verify_route({**outbox.SCOPE,'project':'wrong/project'})
        with patch.dict('os.environ',{'WF_TRACE_SERVER_URL':'https://other.invalid'}), \
             self.assertRaisesRegex(ValueError,'SDK trace host'):
            outbox.verify_route(outbox.SCOPE)
        for data in ('{"nested":{"expected":"private"}}','{"value":"'+KEY+'"}'):
            with self.subTest(data=data):
                changed = deepcopy(self.payload)
                changed['records'][0]['messages'][1]['content'] = data
                with self.assertRaises(ValueError):
                    outbox.enqueue(self.pending,'01/coach',changed)
        self.assertEqual((self.writer.call_count,self.query.call_count),(0,0))

    def test_changed_job_seal_cannot_clear_submission_marker(self):
        path = self.new_job()
        job = original.read_json(path)
        job['submission_possible'] = True
        original.write(path,job)
        with self.assertRaisesRegex(ValueError,'state seal changed'):
            outbox.process(path,KEY)
        self.assertEqual((self.writer.call_count,self.query.call_count),(0,0))

    def test_failed_telemetry_preserves_stopped_state_and_local_only(self):
        state,seals = self.terminal()
        state.update(status='stopped',stop_reason='fixture stop after a selected cycle')
        original.save_state(self.directory,state)
        seals = {name:original.sha(self.directory/name) for name in seals}
        with patch.object(outbox,'deliver',side_effect=RuntimeError('Telemetry offline')):
            failed = cli.finish(self.directory,{'telemetry':{'mode':'agent_lens','destination':outbox.SCOPE,
                                                            'max_calls':8,'max_conversations':2}},state)
        result = cli.finish(self.directory,{'telemetry':{'mode':'local_only'}},state)
        self.assertEqual(failed['telemetry']['status'],'failed')
        self.assertEqual(failed['experiment_status'],result['experiment_status'])
        self.assertEqual(result['telemetry']['mode'],'local_only')
        self.assertEqual(failed['selected'],state['selected'])
        self.assertEqual(result['lineage'],state['lineage'])
        self.assertTrue(all(original.sha(self.directory/name)==digest for name,digest in seals.items()))
        self.assertEqual((self.writer.call_count,self.query.call_count),(0,0))

    def test_recover_reuses_saved_authorization_without_inference(self):
        state,_ = self.terminal()
        plan = {'fingerprint':'combined','inference_fingerprint':'inference','telemetry':{'mode':'local_only'}}
        original.write(self.directory/cli.AUTH,{'fingerprint':'combined','inference_fingerprint':'inference',
                                                 'telemetry':plan['telemetry']})
        original.write(self.directory/'authorization.json',{'fingerprint':'inference'})
        with patch.object(cli,'load_plan',return_value=(self.directory,{},state,plan)), \
             patch.object(cli.experiment.runtime,'execute',side_effect=AssertionError('Recovery cannot infer')):
            with self.assertRaisesRegex(ValueError,'Persisted telemetry authorization'):
                cli.recover(self.directory,'wrong')
            result = cli.recover(self.directory,'combined')
        self.assertEqual(result['selected'],'selected-child')
        self.assertEqual(result['telemetry']['mode'],'local_only')

    def test_projector_groups_all_sealed_calls_and_excludes_holdout(self):
        path = ROOT/'runs/prototype/communication-resilient-ten-cycle-20261209'
        groups,excluded,unprojected = projection.sealed_groups(path)
        self.assertEqual(len(groups),114)
        self.assertEqual(sum(len(p['records']) for _,p in groups),426)
        self.assertFalse(excluded or unprojected)
        self.assertFalse(any('holdout' in group for group,_ in groups))
        selected = dict(groups)['02/coach']['records'][0]['communication_events'][-1]
        followed = dict(groups)['03/development/development-03']['records'][0]['communication_events'][-1]
        self.assertEqual(selected['cycle_decision'],'selected')
        self.assertEqual(selected['aggregate_evaluation']['measurement_counts']['candidate']['correct_conflicts'],[21,22])
        self.assertEqual(selected['selected_after_cycle'],followed['parent'])
        stopped_trial = dict(groups)['09/comparison/10']['records'][-1]['communication_events'][-1]
        self.assertEqual(stopped_trial['output_failure'],'truncated_output')
        self.assertEqual((self.writer.call_count,self.query.call_count),(0,0))


if __name__=='__main__':
    unittest.main()
