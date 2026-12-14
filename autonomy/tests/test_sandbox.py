"""Synthetic offline state-transition tests; no live transports or real judgments."""
import copy
import itertools
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from autonomy import controller as c
from autonomy import evaluation as ev
from autonomy.demo import MockBackend, calibration_fixture, judgment_fixture, proposal_fixture
from handoffforge.evidence import read_json
from handoffforge.protocol import fingerprint


class SandboxTests(unittest.TestCase):
    def setUp(self):
        c.ROOT_RUNS.mkdir(exist_ok=True, parents=True)
        self.temp=tempfile.TemporaryDirectory(dir=c.ROOT_RUNS)
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.directory=self.root/'experiment'
        self.policy=read_json(c.CONFIG)
        self.policy_path=self.root/'policy.json'
        self.gold=self.root/'synthetic-gold.json'
        c.write(self.gold,calibration_fixture())
        receipt_path=self.root/'test-receipt.json'
        patcher=patch.object(c,'RECEIPT',receipt_path);patcher.start();self.addCleanup(patcher.stop)
        results=[]
        for label in ('baseline','sandbox'):
            log=self.root/(label+'.log');log.write_text('SYNTHETIC receipt fixture only\nRan 1 test\nOK\n',encoding='utf-8')
            results.append({'returncode':0,'count':1,'skips':0,'log':str(log),'log_sha256':c.sha(log)})
        c.write(receipt_path,{'version':c.VERSION,'passed':True,'sources':c.sources(),'results':results})

    def prepare(self, *, gold=True):
        c.write(self.policy_path,self.policy)
        c.prepare(self.directory,self.policy_path,simulated=True,calibration_path=self.gold if gold else None)
        return read_json(self.directory/'frozen-private.json')

    def execute(self, mode=None):
        frozen=self.prepare()
        backend=MockBackend(mode)
        ticks=itertools.count(0,.01)
        with (patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No network')),
              patch('handoffforge.runner.time.perf_counter',side_effect=lambda:next(ticks))):
            state=c.run(self.directory,backend,authorized=True,binding=fingerprint(frozen))
        return frozen,backend,state

    def test_real_v34_freeze_and_operational_review_apis_are_untouched(self):
        before=c.operational.check(c.ROOT/'runs/milestone5/proposer-v34-20261203')
        self.prepare()
        self.assertEqual(before,c.operational.check(c.ROOT/'runs/milestone5/proposer-v34-20261203'))
        self.assertEqual(c.operational.PURPOSE_CHECKS[-1],'measurement_fit')

    def test_preflight_is_readonly_and_missing_calibration_blocks_before_lock_or_call(self):
        frozen=self.prepare(gold=False)
        before={p.name:p.read_bytes() for p in self.directory.iterdir() if p.is_file()}
        result=c.preflight(self.directory)
        self.assertFalse(result['live_eligible'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.directory.iterdir() if p.is_file()})
        backend=MockBackend()
        with self.assertRaisesRegex(ValueError,'calibration'):
            c.run(self.directory,backend,authorized=True,binding=fingerprint(frozen))
        self.assertFalse(backend.calls);self.assertFalse((self.directory/'run.lock').exists())

    def test_no_owner_authorization_wrong_fingerprint_and_mode_mismatch_make_no_call(self):
        frozen=self.prepare();backend=MockBackend()
        for options in ({},{'authorized':True,'binding':'wrong'}):
            with self.assertRaises(ValueError):c.run(self.directory,backend,**options)
        backend.is_model=True
        with self.assertRaises(ValueError):c.run(self.directory,backend,authorized=True,binding=fingerprint(frozen))
        self.assertFalse(backend.calls)

    def test_two_cycles_select_then_retain_from_actual_selected_parent_and_rollback(self):
        _,backend,state=self.execute()
        self.assertEqual(state['status'],'completed')
        self.assertEqual(len(state['cycles']),2)
        first,second=state['cycles']
        self.assertEqual(first['decision'],'selected',first['reasons'])
        self.assertEqual(second['parent'],first['selected'])
        self.assertEqual(second['decision'],'rejected',second['reasons'])
        self.assertEqual(state['current'],first['selected'])
        self.assertEqual(state['counts'],{'coach':2,'agent':192,'evaluator':116,'calibration':16,'trials':48})
        self.assertEqual(len(backend.calls),310)
        self.assertTrue(all(x['simulated'] for x in state['cycles']))
        self.assertTrue((self.directory/'cycles/02/HUMAN_REVIEW_SIMPLE.md').exists())
        rows=read_json(self.directory/'cycles/01/evaluation-private.json')['rows']
        schedule=read_json(self.directory/'cycles/01/schedule.json')
        for problem in ('contradictions','unsupported_claims','fact_loss','unknown_usage','disagreement','wrong_prediction','mechanism'):
            with self.subTest(problem=problem):
                changed=copy.deepcopy(rows)
                row=next(r for r in changed if r['arm']=='candidate')
                metric='explanation_sufficiency'
                if problem in ('contradictions','unsupported_claims'):row['sweeps'][problem]['verdict']='fail'
                elif problem=='fact_loss':row['analysis']['metrics']['fact_reporting_coverage']=.5
                elif problem=='unknown_usage':row['calls'][0]['token_usage']['total_tokens']=None
                elif problem=='disagreement':row['judge_agreement']=False
                elif problem=='mechanism':row['analysis']['metrics']['mechanism_correct']=False
                else:metric='citation_precision'
                self.assertFalse(ev.gates(changed,schedule,c.GATES,metric)['passed'])
        result=c.rollback(self.directory,state['lineage'][0],'SYNTHETIC rollback test')
        self.assertEqual(result['sandbox_selected'],first['parent'])
        self.assertEqual(result['operational_selected'],'V1')
        self.assertEqual(len(read_json(self.directory/'state.json')['cycles']),2)

    def test_valid_json_and_correct_label_without_semantic_gain_are_rejected(self):
        _,_,state=self.execute('no_improvement')
        self.assertTrue(all(row['decision']=='rejected' for row in state['cycles']))
        self.assertEqual(len(state['lineage']),1)

    def test_invalid_proposal_is_preserved_and_one_new_proposal_per_cycle_only(self):
        _,backend,state=self.execute('invalid')
        self.assertEqual(state['counts']['coach'],2)
        self.assertEqual(state['counts']['agent'],0)
        self.assertEqual(len(state['lineage']),1)
        self.assertTrue(all(row['decision']=='rejected' for row in state['cycles']))
        original=read_json(self.directory/'cycles/01/proposal-call.json')
        self.assertEqual(original['value']['source_anchor_ids'],['invented'])
        self.assertEqual(json.loads(original['raw_content']),original['value'])
        with self.assertRaises(FileExistsError):
            c.run(self.directory,backend,authorized=True,binding=fingerprint(read_json(self.directory/'frozen-private.json')))

    def test_disagreement_rejects_without_agent_trials_or_human_approval(self):
        _,_,state=self.execute('disagree')
        self.assertEqual(state['counts']['agent'],0)
        self.assertTrue(all('disagree' in ' '.join(x['reasons']) for x in state['cycles']))
        draft=read_json(self.directory/'cycles/01/HUMAN_REVIEW_DRAFT.json')
        self.assertFalse(draft['human_confirmation_recorded'])

    def test_failed_calibration_stops_before_any_proposal(self):
        _,_,state=self.execute('calibration_fail')
        self.assertEqual(state['status'],'stopped')
        self.assertEqual(state['counts']['coach'],0)
        self.assertFalse(state['cycles'])

    def test_missing_usage_is_unknown_and_stops_without_refund_or_retry(self):
        _,backend,state=self.execute('missing_usage')
        self.assertEqual(len(backend.calls),1)
        self.assertEqual(state['unknown_usage_attempts'],1)
        self.assertGreater(state['reserved_tokens'],0)
        self.assertEqual(state['reported_tokens'],0)
        self.assertEqual(state['status'],'stopped')

    def test_evaluator_budget_exhaustion_stops_before_coach(self):
        self.policy['max_evaluator_attempts']=1
        _,backend,state=self.execute()
        self.assertEqual(len(backend.calls),1)
        self.assertEqual(state['status'],'stopped')

    def test_coach_budget_prevents_an_additional_cycle_proposal(self):
        self.policy['max_coach_attempts']=1
        _,backend,state=self.execute('invalid')
        self.assertEqual(backend.proposals,1)
        self.assertEqual(state['counts']['coach'],1)
        self.assertEqual(state['status'],'stopped')

    def test_agent_budget_exhaustion_preserves_partial_run_and_planned_denominator(self):
        self.policy['max_agent_attempts']=1
        _,_,state=self.execute()
        self.assertEqual(state['counts']['agent'],1)
        cycle=state['cycles'][0]
        self.assertEqual(cycle['decision'],'rejected')
        self.assertEqual(cycle['planned_trials'],24)
        self.assertEqual(len(cycle['trials']),1)
        self.assertEqual(cycle['trials'][0]['status'],'failed')
        self.assertTrue(cycle['assessment']['objective']['unknown'])
        self.assertEqual(len(state['lineage']),1)

    def test_emergency_stop_prevents_calibration_transport(self):
        frozen=self.prepare();(self.directory/'STOP').write_text('SYNTHETIC stop')
        backend=MockBackend();state=c.run(self.directory,backend,authorized=True,binding=fingerprint(frozen))
        self.assertFalse(backend.calls);self.assertEqual(state['status'],'stopped')

    def test_time_limit_checked_before_transport(self):
        frozen=self.prepare();state=read_json(self.directory/'state.json');backend=MockBackend()
        transport=c.Transport(backend,self.directory,frozen,state);transport.deadline=0
        with self.assertRaises(c.Stop):transport.call('coach','protocol_proposer',[],{},None)
        self.assertFalse(backend.calls)

    def test_request_and_token_limits_stop_before_transport(self):
        original=self.prepare()
        for key in ('max_request_bytes','max_reserved_tokens'):
            frozen=copy.deepcopy(original);frozen['policy'][key]=1
            state=read_json(self.directory/'state.json');backend=MockBackend()
            transport=c.Transport(backend,self.directory,frozen,state)
            with self.assertRaises(c.Stop):transport.call('coach','protocol_proposer',[],{},None)
            self.assertFalse(backend.calls)

    def test_reservation_and_attempt_exist_before_dispatch(self):
        frozen=self.prepare();state=read_json(self.directory/'state.json');backend=MockBackend()
        transport=c.Transport(backend,self.directory,frozen,state)
        def fail(*args,**kwargs):
            persisted=read_json(self.directory/'state.json')
            self.assertEqual(persisted['counts']['coach'],1)
            attempt=read_json(self.directory/persisted['attempts'][0]['file'])
            self.assertEqual(attempt['status'],'reserved')
            raise TimeoutError('SYNTHETIC timeout')
        backend.complete=fail
        with self.assertRaises(TimeoutError):transport.call('coach','protocol_proposer',[],{},None)
        self.assertIsNotNone(transport.halted)
        self.assertEqual(read_json(self.directory/'attempts/0001.json')['status'],'failed')
        c.check(self.directory)
        attempt=read_json(self.directory/'attempts/0001.json');attempt['error']='tampered'
        c.write(self.directory/'attempts/0001.json',attempt)
        with self.assertRaisesRegex(ValueError,'record changed'):c.check(self.directory)

    def test_mock_calibration_cannot_be_relabelled_live(self):
        gold=read_json(self.gold)
        with self.assertRaises(ValueError):c.validate_gold(gold,simulated=False)

    def test_source_or_freeze_tampering_blocks(self):
        self.prepare();frozen=read_json(self.directory/'frozen-private.json');frozen['model']='tampered'
        c.write(self.directory/'frozen-private.json',frozen)
        with self.assertRaisesRegex(ValueError,'freeze changed'):c.check(self.directory)

    def test_failed_report_contracts_remain_in_denominator_and_prevent_selection(self):
        self.policy['max_cycles']=1;self.policy['max_coach_attempts']=1;self.policy['max_trials']=24;self.policy['max_agent_attempts']=96
        _,_,state=self.execute('contract_fail')
        cycle=state['cycles'][0]
        self.assertEqual(len(cycle['trials']),24)
        self.assertEqual(cycle['decision'],'rejected')
        self.assertEqual(cycle['assessment']['objective']['totals']['candidate']['completed'],0)
        self.assertEqual(len(state['lineage']),1)

    def test_trial_budget_exhaustion_stops_before_second_investigation(self):
        self.policy['max_trials']=1;self.policy['max_agent_attempts']=4
        _,_,state=self.execute()
        self.assertEqual(state['counts']['trials'],1)
        self.assertEqual(state['status'],'stopped')
        self.assertEqual(len(state['lineage']),1)

    def test_tampered_budget_journal_is_detected(self):
        self.prepare();state=read_json(self.directory/'state.json');state['counts']['coach']=-1
        c.write(self.directory/'state.json',state)
        with self.assertRaisesRegex(ValueError,'state integrity'):c.check(self.directory)

    def test_audit_write_failure_rolls_back_uncommitted_sandbox_selection(self):
        frozen=self.prepare();backend=MockBackend();ticks=itertools.count(0,.01)
        with (patch('handoffforge.runner.time.perf_counter',side_effect=lambda:next(ticks)),
              patch.object(c,'drafts',side_effect=OSError('SYNTHETIC disk failure'))):
            state=c.run(self.directory,backend,authorized=True,binding=fingerprint(frozen))
        self.assertEqual(state['status'],'stopped')
        self.assertEqual(state['current'],state['lineage'][0])
        self.assertEqual(state['cycles'][0]['decision'],'rolled_back_incomplete_audit')

    def test_outputs_never_contain_ground_truth_in_agent_or_coach_inputs(self):
        # The real initial coach packet is independently inspected; evaluator-only answers/rubrics never forwarded.
        frozen=self.prepare()
        rendered=json.dumps(frozen['seed_packet'])
        for key in ('expected_root_cause','explanation_rubric','private_criteria','frozen_criteria','answers'):
            self.assertNotIn('"'+key+'"',rendered)


class EvaluationTests(unittest.TestCase):
    def test_gold_payload_and_decision_must_match_protected_reviewed_files(self):
        with tempfile.TemporaryDirectory(dir=c.ROOT_RUNS) as folder:
            root=Path(folder);p=root/'payload.json';g=root/'gold.json'
            sample=calibration_fixture()['samples'][0]
            c.write(p,sample['payload']);c.write(g,sample['gold'])
            sample.update(payload_file=str(p.resolve()),gold_file=str(g.resolve()))
            paths={str(p.resolve()):c.sha(p),str(g.resolve()):c.sha(g)}
            c.bind_gold_sample(sample,paths)
            sample['gold']['checks']['task_transfer']['verdict']='fail'
            with self.assertRaisesRegex(ValueError,'reviewed file'):c.bind_gold_sample(sample,paths)

    def test_failed_semantic_sweep_without_curatable_evidence_is_rejected(self):
        payload=next(s['payload'] for s in calibration_fixture()['samples'] if s['payload']['task']=='investigation')
        value=judgment_fixture(payload);value['failures']=[];value['sweeps']['unsupported_claims']['verdict']='fail'
        with self.assertRaisesRegex(ValueError,'failure trail'):ev.validate(value,payload)

    def test_missing_fact_review_unknown_criteria_and_fabricated_quotes_reject(self):
        bundle=calibration_fixture()
        payload=next(x['payload'] for x in bundle['samples'] if x['payload']['task']=='investigation')
        for mutate in (lambda v:v['facts'].pop(next(iter(v['facts']))),
                       lambda v:v['criteria'].update(invented=v['criteria']['mechanism']),
                       lambda v:v['criteria']['mechanism'].update(output_quotes=['fabricated quotation'])):
            value=judgment_fixture(payload);mutate(value)
            with self.assertRaises(ValueError):ev.validate(value,payload)

    def test_uncertainty_and_evaluator_disagreement_fail_closed(self):
        bundle=calibration_fixture();payload=bundle['samples'][0]['payload']
        value=judgment_fixture(payload,'uncertain')
        self.assertFalse(ev.purpose_pass(value))
        with self.assertRaisesRegex(ValueError,'disagree'):
            ev.agreed([value,judgment_fixture(payload,'pass')],payload)

    def test_domain_recipe_not_automatically_accepted_from_coach_claim(self):
        payload=calibration_fixture()['samples'][0]['payload']
        value=judgment_fixture(payload,'fail')
        self.assertFalse(ev.purpose_pass(value))
        self.assertNotIn('coach_approval',value)


if __name__=='__main__':unittest.main()
