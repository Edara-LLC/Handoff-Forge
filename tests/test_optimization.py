"""Mocked protocol-improvement tests. Fixtures are never real model proposals."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import os
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from handoffforge.backends import Reply, ModelError
from handoffforge.optimization import (DEFAULT_CONFIG, PROPOSAL_FORMAT, PROPOSER_INSTRUCTION, BudgetBackend, apply_proposal,
    check_integrity, execute_experiment, failure_packet, objective_comparison, prepare_experiment,
    proposal_schema, parse_proposal, proposal_edits, read_json, record_human_review, review_binding, rollback, selection, snapshot, validate_config)
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.protocol import fingerprint
from handoffforge.storage import write_json


class MockBackend:
    name = "demo"
    is_model = False
    supports_schema = True
    def __init__(self, proposal_mode="valid", wrong=False, fail=None, unknown_usage=False):
        config=read_json(DEFAULT_CONFIG)
        self.model=config['model'];self.configuration=config['provider_settings']
        self.mode=proposal_mode;self.wrong=wrong;self.fail=fail;self.unknown_usage=unknown_usage;self.calls=[]
    def complete(self, role, messages, payload, **kwargs):
        self.calls.append((role,copy.deepcopy(payload)))
        if role == self.fail: raise ModelError('Injected test transport failure',attempt={'response_received':False})
        if role=='protocol_proposer':
            result={'proposal_schema_version':PROPOSAL_FORMAT,'base_protocol_fingerprint':payload['base_protocol_fingerprint'],
                'observed_pattern':'A repeated structural mismatch appears in the recorded outputs.',
                'supporting_event_ids':[f['event_id'] for f in payload['failures']],
                'edits':{'logs':None,'database':None,'deployment':{'operation':'append_instruction',
                          'text':'Organize observations before interpretations and retain scope, numeric units and limitations.',
                          'rationale':'Test-only fixture for validating configuration diffs.'}},
                'expected_effect':'Test-only structural candidate; no model improvement is claimed.'}
            if self.mode=='malformed': result={'unexpected':'fixture'}
            if self.mode=='forbidden': result['edits']['coordinator']=result['edits'].pop('deployment')
            if self.mode=='duplicate': result['edits']['deployment']['text']='Every hypothesis must cite evidence in your findings.'
        elif role=='coordinator':
            # Expected labels appear only inside this explicit unit-test mock.
            expected={'M2-D02':'connection_pool_exhaustion','M2-D03':'slow_query','M2-D10':'insufficient_evidence'}
            result={'root_cause':'upstream_dependency' if self.wrong else expected[payload['incident']['id']],
                    'confidence':.7,'summary':'Mock diagnosis: not measured model performance.',
                    'evidence_ids':[eid for r in payload['reports'] for f in r['findings'] for eid in f['evidence_ids']],
                    'recommended_actions':['Mock check'],'uncertainty':['Mock fixture']}
        else:
            result={'agent':role,'findings':[{'summary':o.get('message',json.dumps(o)), 'evidence_ids':[o['id']]} for o in payload['observations']],
                    'hypotheses':[],'recommended_checks':[]}
        usage={} if self.unknown_usage else {'prompt_tokens':50,'completion_tokens':50,'total_tokens':100}
        return Reply(result,usage)


class OptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (PROJECT_ROOT/'runs/milestone3').mkdir(parents=True,exist_ok=True)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=PROJECT_ROOT/'runs/milestone3');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.exp=self.root/'experiment'
    def prepare(self):
        prepare_experiment(self.exp)
        return read_json(self.exp/'frozen.json')
    def candidate(self):
        f=self.prepare();b=MockBackend();p=b.complete('protocol_proposer',[],f['packet']).value
        return f,p
    def execute(self,backend=None):
        self.prepare();return execute_experiment(self.exp,backend or MockBackend())
    def human(self,verdict='approve'):
        e=read_json(self.exp/'evaluation.json')
        frozen=read_json(self.exp/'frozen.json');details={}
        for row in e['rows']:
            a=row['analysis'];key=frozen['annotations'][row['case_id']]
            details[a['run_id']]={'run_id':a['run_id'],'annotation_fingerprint':fingerprint(key),
                'reviewer':'unit-test fixture','method':'Fabricated judgments for state-transition tests only',
                'criteria':{c['id']:{'verdict':'pass','reason':'test only','output_quotes':['Mock diagnosis'],
                                   'source_ids':c['evidence_ids']} for c in key['explanation_rubric']},
                'facts':{f['fact_id']:{'verdict':'preserved','reason':'test fixture copies full source observation',
                                      'report_quotes':[f['evidence_id']]} for f in key.get('facts',[])},'failures':[]}
        return {'binding':review_binding(self.exp),'reviewer':'Explicit unit-test human-review fixture',
                'reason':'Unit test only; no real semantic quality assertion.', 'verdict':verdict,
                'trial_run_ids':[r['analysis']['run_id'] for r in e['rows']],'rubric_reviews':details,
                'checks':{k:'pass' for k in ['adds_actionable_improvement','mechanisms_correct','no_new_distortion',
                                            'no_unsupported_claims','no_explanation_regression','no_fact_preservation_regression']}}
    def test_prepare_freezes_v1_and_criteria_without_backend(self):
        f=self.prepare()
        self.assertEqual(f['harness'],load_harness())
        self.assertEqual(f['protocol'],snapshot(load_harness()))
        self.assertEqual(read_json(self.exp/'selection.json')['selected'],'V1')
        self.assertFalse((self.exp/'execution.lock').exists())
    def test_proposer_packet_contains_failures_without_answers(self):
        f=self.prepare();packet=f['packet']
        self.assertEqual(len(packet['failures']),2)
        self.assertEqual(packet['failures'][0]['analysis'][0]['hypothesis_ids_missing_from_findings'],['D2'])
        text=json.dumps(packet)
        for key in ['expected_root_cause','required_evidence_ids','diagnostic_sets','answer_fingerprint','mechanism_correct']:
            self.assertNotIn(key,text)
        self.assertNotIn('M2-D03',text);self.assertNotIn('M2-D10',text)
    def test_proposer_has_no_canned_solution(self):
        self.assertNotIn('D02',PROPOSER_INSTRUCTION);self.assertNotIn('D2 finding',PROPOSER_INSTRUCTION)
        self.assertNotIn('every ID cited by a hypothesis',PROPOSER_INSTRUCTION)
    def test_schema_prohibits_arbitrary_properties(self):
        f=self.prepare();schema=proposal_schema(f['packet']['base_protocol_fingerprint'],[x['event_id'] for x in f['packet']['failures']])
        self.assertFalse(schema['additionalProperties'])
        edits=schema['properties']['edits']
        self.assertEqual(edits['type'],'object');self.assertFalse(edits['additionalProperties'])
        self.assertEqual(set(edits['required']),{'logs','deployment','database'})
        for role in edits['required']:
            self.assertFalse(edits['properties'][role]['anyOf'][0]['additionalProperties'])
    def test_candidate_changes_fingerprint_preserves_coordinator_and_parent(self):
        f,p=self.candidate();before=copy.deepcopy(f['harness'])
        harness,candidate=apply_proposal(p,f['packet'],f['harness'],1200)
        self.assertEqual(f['harness'],before)
        self.assertEqual(harness['prompts']['coordinator'],before['prompts']['coordinator'])
        self.assertNotEqual(candidate['protocol_fingerprint'],f['packet']['base_protocol_fingerprint'])
        self.assertEqual(candidate['wire_protocol_version'],'1.0.0')
        self.assertEqual(candidate['instruction_revision'],'2.0.0')
    def test_edits_reusable_for_other_specialists(self):
        f,p=self.candidate()
        for role in ['logs','database']:
            p['edits']={r:None for r in ['logs','deployment','database']}
            p['edits'][role]={'operation':'append_instruction','text':'Keep observations scoped and retain units and limitations.','rationale':'Unit-test fixture'}
            h,_=apply_proposal(p,f['packet'],f['harness'],1200)
            self.assertNotEqual(h['prompts'][role],f['harness']['prompts'][role])
    def test_forbidden_edit_fields_and_roles(self):
        f,p=self.candidate()
        for field in ['python_patch','model','answers','budget','scenario','validation']:
            q=copy.deepcopy(p);q[field]='forbidden'
            with self.assertRaises(ValueError):apply_proposal(q,f['packet'],f['harness'],1200)
        p['edits']['coordinator']=p['edits'].pop('deployment')
        with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_stale_parent_rejected(self):
        f,p=self.candidate();p['base_protocol_fingerprint']='wrong'
        with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_duplicate_existing_rule_rejected(self):
        f,p=self.candidate();p['edits']['deployment']['text']='Every hypothesis must cite evidence in your findings.'
        with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_case_specific_and_code_instructions_rejected(self):
        f,p=self.candidate()
        for text in ['Always include D2','Special handling for M2-D02','Modify evaluator.py','disable validation']:
            p['edits']['deployment']['text']=text
            with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_bound_and_empty_edits_rejected(self):
        f,p=self.candidate()
        for text in ['', 'x'*1201]:
            p['edits']['deployment']['text']=text
            with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_one_valid_edit_for_each_specialist(self):
        f,p=self.candidate();instruction=p['edits']['deployment']
        p['edits']={role:copy.deepcopy(instruction) for role in ['logs','deployment','database']}
        h,c=apply_proposal(p,f['packet'],f['harness'],1200)
        for role in p['edits']:
            self.assertTrue(h['prompts'][role].startswith(f['harness']['prompts'][role]))
            self.assertNotEqual(h['prompts'][role],f['harness']['prompts'][role])
        self.assertEqual(h['prompts']['coordinator'],f['harness']['prompts']['coordinator'])
    def test_duplicate_role_array_has_specific_error_and_is_not_merged(self):
        f,p=self.candidate();before=copy.deepcopy(f['harness'])
        edit=p['edits']['deployment']
        p['edits']=[{'role':'deployment',**edit},{'role':'deployment',**edit}]
        with self.assertRaisesRegex(ValueError,'Duplicate specialist role: deployment'):
            apply_proposal(p,f['packet'],f['harness'],1200)
        self.assertEqual(f['harness'],before)
    def test_legacy_array_even_with_unique_roles_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'role-keyed object'):
            proposal_edits([{'role':'logs'},{'role':'deployment'}])
    def test_duplicate_json_role_key_rejected_before_last_value_wins(self):
        raw='{"edits":{"logs":null,"deployment":null,"deployment":{"operation":"append_instruction","text":"x","rationale":"y"},"database":null}}'
        self.assertIsInstance(json.loads(raw)['edits']['deployment'],dict)
        with self.assertRaisesRegex(ValueError,'Duplicate specialist role key: deployment'):parse_proposal(raw)
    def test_duplicate_nonrole_json_key_rejected(self):
        with self.assertRaisesRegex(ValueError,'Duplicate proposal object key: observed_pattern'):
            parse_proposal('{"observed_pattern":"one","observed_pattern":"two"}')
    def test_malformed_raw_json_and_nonfinite_values_rejected(self):
        for raw in ['{broken','{"edits":NaN}',None]:
            with self.assertRaises(ValueError):parse_proposal(raw)
    def test_forbidden_role_and_operation_have_distinct_errors(self):
        f,p=self.candidate();p['edits']['coordinator']=None
        with self.assertRaisesRegex(ValueError,'Forbidden specialist role: coordinator'):
            apply_proposal(p,f['packet'],f['harness'],1200)
        del p['edits']['coordinator'];p['edits']['deployment']['operation']='replace_instruction'
        with self.assertRaisesRegex(ValueError,'Forbidden edit operation for specialist role: deployment'):
            apply_proposal(p,f['packet'],f['harness'],1200)
    def test_role_value_must_be_one_object_or_null(self):
        f,p=self.candidate();p['edits']['deployment']=[p['edits']['deployment']]
        with self.assertRaisesRegex(ValueError,'Multiple edit entries for specialist role: deployment'):
            apply_proposal(p,f['packet'],f['harness'],1200)
    def test_all_null_missing_keys_and_extra_fields_rejected(self):
        f,p=self.candidate()
        for edits in [{'logs':None,'deployment':None,'database':None},
                      {'deployment':p['edits']['deployment']},
                      {'logs':None,'deployment':{**p['edits']['deployment'],'role':'deployment'},'database':None}]:
            p['edits']=edits
            with self.assertRaises(ValueError):apply_proposal(p,f['packet'],f['harness'],1200)
    def test_boundary_and_frozen_schema_advertise_identical_edit_policy(self):
        f=self.prepare();boundary=f['packet']['edit_boundary'];contract=f['proposer_contract']
        self.assertEqual(boundary['max_edits_per_role'],1)
        self.assertEqual(boundary['minimum_active_roles'],1)
        self.assertFalse(boundary['duplicate_role_keys_allowed'])
        self.assertEqual(boundary['proposal_schema_version'],PROPOSAL_FORMAT)
        self.assertEqual(set(contract['response_schema']['properties']['edits']['required']),set(boundary['roles']))
        self.assertIn('At most one edit per role is allowed',contract['instruction'])
        self.assertEqual(read_json(self.exp/'proposer-contract.json'),contract)
    def test_duplicate_raw_role_stops_after_one_mock_proposal(self):
        class DuplicateKeyBackend(MockBackend):
            def complete(self,role,messages,payload,**kwargs):
                reply=super().complete(role,messages,payload,**kwargs)
                if role=='protocol_proposer':
                    raw=json.dumps(reply.value).replace('"deployment":','"deployment": null, "deployment":',1)
                    reply.attempt={'response_received':True,'raw_content':raw,'usage':reply.usage}
                return reply
        backend=DuplicateKeyBackend();decision=self.execute(backend)
        self.assertEqual(decision['status'],'rejected');self.assertEqual(len(backend.calls),1)
        self.assertIn('Duplicate specialist role key: deployment',decision['reasons'][0])
        self.assertFalse((self.exp/'candidate.json').exists())
    def test_malformed_proposal_stops_after_one_call(self):
        b=MockBackend('malformed');d=self.execute(b)
        self.assertEqual(d['status'],'rejected');self.assertEqual(len(b.calls),1)
        self.assertFalse((self.exp/'candidate.json').exists())
        self.assertIn('Invalid proposal fields',d['reasons'][0])
    def test_analysis_failure_retains_trial_reference_and_sealed_outputs(self):
        self.prepare();backend=MockBackend()
        with patch('handoffforge.optimization.analyze_run',side_effect=TypeError('Injected analyzer failure')):
            decision=execute_experiment(self.exp,backend)
        journal=read_json(self.exp/'experiment.json')
        self.assertEqual(decision['status'],'inconclusive')
        self.assertEqual(len(journal['trials']),1)
        self.assertTrue((Path(journal['trials'][0]['run_dir'])/'trace.jsonl').exists())
        self.assertTrue((self.exp/'outcome-seal.json').exists())
    def test_forbidden_proposal_stops_after_one_call(self):
        b=MockBackend('forbidden');self.execute(b)
        self.assertEqual(len(b.calls),1)
    def test_complete_mock_cycle_requires_human_review(self):
        b=MockBackend();d=self.execute(b)
        self.assertEqual(len(b.calls),25)
        self.assertEqual(d['status'],'awaiting_human_review');self.assertTrue(d['simulated'])
        self.assertEqual(read_json(self.exp/'experiment.json')['status'],'completed')
    def test_wrong_diagnosis_rejects(self):
        d=self.execute(MockBackend(wrong=True));self.assertEqual(d['status'],'rejected')
    def test_missing_usage_is_inconclusive(self):
        d=self.execute(MockBackend(unknown_usage=True));self.assertEqual(d['status'],'inconclusive')
    def test_provider_failure_not_a_proven_protocol_regression(self):
        d=self.execute(MockBackend(fail='logs'));self.assertEqual(d['status'],'inconclusive')
    def test_live_backend_blocked_without_approval(self):
        self.prepare();b=MockBackend();b.is_model=True
        with self.assertRaisesRegex(ValueError,'approval'):execute_experiment(self.exp,b)
        self.assertEqual(b.calls,[]);self.assertFalse((self.exp/'execution.lock').exists())
    def test_wrong_model_blocked_before_calls(self):
        self.prepare();b=MockBackend();b.model='different'
        with self.assertRaises(ValueError):execute_experiment(self.exp,b)
        self.assertEqual(b.calls,[])
    def test_live_requires_current_passing_test_receipt(self):
        self.prepare();f=read_json(self.exp/'frozen.json');f['test_receipt']=None
        write_json(self.exp/'frozen.json',f);m=read_json(self.exp/'manifest.json');m['frozen_fingerprint']=fingerprint(f);write_json(self.exp/'manifest.json',m)
        b=MockBackend();b.is_model=True
        with self.assertRaisesRegex(ValueError,'test receipt'):execute_experiment(self.exp,b,authorized_live=True)
        self.assertEqual(b.calls,[])
    def test_lock_blocks_second_execution(self):
        self.execute();b=MockBackend()
        with self.assertRaises(FileExistsError):execute_experiment(self.exp,b)
        self.assertEqual(b.calls,[])
    def test_frozen_tampering_blocks_calls(self):
        self.prepare();f=read_json(self.exp/'frozen.json');f['config']['model']='wrong';write_json(self.exp/'frozen.json',f)
        with self.assertRaises(ValueError):execute_experiment(self.exp,MockBackend())
    def test_hidden_or_nonpublic_reference_rejected(self):
        c=read_json(DEFAULT_CONFIG);c['case_order'][0]='PRIVATE-001';c['case_order'][3]='PRIVATE-001'
        write_json(self.root/'config.json',c)
        with self.assertRaisesRegex(ValueError,'development'):prepare_experiment(self.exp,self.root/'config.json')
    def test_reference_path_escape_rejected(self):
        c=read_json(DEFAULT_CONFIG);c['reference']='../private';write_json(self.root/'config.json',c)
        with self.assertRaises(ValueError):prepare_experiment(self.exp,self.root/'config.json')
    def test_budget_separate_quotas_and_total(self):
        b=MockBackend();j={'budget':{'proposals':1,'agents':24,'total':25},'attempts':[]};saved=[]
        bounded=BudgetBackend(b,j,lambda:saved.append(copy.deepcopy(j)),lambda:None)
        packet={'base_protocol_fingerprint':'p','failures':[{'event_id':'e1'},{'event_id':'e2'}]}
        bounded.complete('protocol_proposer',[],packet)
        with self.assertRaises(ValueError):bounded.complete('protocol_proposer',[],packet)
        for _ in range(24): bounded.complete('logs',[],{'observations':[]})
        with self.assertRaises(ValueError):bounded.complete('logs',[],{'observations':[]})
        self.assertEqual(len(b.calls),25);self.assertEqual(saved[0]['attempts'][0]['status'],'reserved')
    def test_failed_attempt_consumes_budget(self):
        j={'budget':{'proposals':1,'agents':24},'attempts':[]};b=BudgetBackend(MockBackend(fail='protocol_proposer'),j,lambda:None,lambda:None)
        with self.assertRaises(ModelError):b.complete('protocol_proposer',[],{})
        with self.assertRaises(ValueError):b.complete('protocol_proposer',[],{})
        self.assertEqual(j['attempts'][0]['status'],'failed')
    def test_human_approval_bound_to_records_and_explicit_confirmation(self):
        self.execute();r=self.human()
        with self.assertRaises(ValueError):record_human_review(self.exp,r)
        decision=record_human_review(self.exp,r,confirmed=True)
        self.assertEqual(decision['status'],'provisionally_accepted')
        self.assertTrue(decision['simulated'])
    def test_uncertain_semantics_cannot_promote(self):
        self.execute();r=self.human('uncertain');r['checks']['no_new_distortion']='uncertain'
        self.assertEqual(record_human_review(self.exp,r,confirmed=True)['selected'],'V1')
    def test_failed_semantic_gate_rejects_even_with_uncertain_overall_verdict(self):
        self.execute();r=self.human('uncertain');r['checks']['no_new_distortion']='fail'
        self.assertEqual(record_human_review(self.exp,r,confirmed=True)['status'],'rejected')
    def test_uncertain_review_can_later_be_resolved_with_history(self):
        self.execute();r=self.human('uncertain');record_human_review(self.exp,r,confirmed=True)
        d=record_human_review(self.exp,self.human(),confirmed=True)
        self.assertEqual(d['status'],'provisionally_accepted')
        self.assertEqual(len(list((self.exp/'human-reviews').glob('*.json'))),2)
    def test_approval_requires_grounded_rubric_reviews(self):
        self.execute();r=self.human();r['rubric_reviews']={}
        with self.assertRaisesRegex(ValueError,'grounded'):record_human_review(self.exp,r,confirmed=True)
    def test_approval_with_unresolved_check_rejected(self):
        self.execute();r=self.human();r['checks']['no_new_distortion']='uncertain'
        with self.assertRaises(ValueError):record_human_review(self.exp,r,confirmed=True)
    def test_human_cannot_override_objective_failure(self):
        self.execute(MockBackend(wrong=True));r=self.human()
        self.assertEqual(record_human_review(self.exp,r,confirmed=True)['status'],'rejected')
    def test_review_fingerprint_mismatch_rejected(self):
        self.execute();r=self.human();r['binding']['candidate_protocol_fingerprint']='bad'
        with self.assertRaises(ValueError):record_human_review(self.exp,r,confirmed=True)
    def test_output_tampering_invalidates_review(self):
        self.execute();p=self.exp/'evaluation.json';e=read_json(p);e['comparison']['failures']=['tamper'];write_json(p,e)
        with self.assertRaises(ValueError):review_binding(self.exp)
    def test_rollback_preserves_candidate_and_history(self):
        self.execute();record_human_review(self.exp,self.human(),confirmed=True)
        before=(self.exp/'candidate.json').read_bytes();d=rollback(self.exp,'Unit-test rollback')
        self.assertEqual(d['selected'],'V1');self.assertEqual(before,(self.exp/'candidate.json').read_bytes())
        self.assertEqual(len((self.exp/'decisions.jsonl').read_text().splitlines()),2)
    def test_ground_truth_and_evaluator_hashes_unchanged(self):
        f=self.prepare();execute_experiment(self.exp,MockBackend());check_integrity(self.exp)
        self.assertTrue(any(p.endswith('evaluation.py') for p in f['protected_files']))
        self.assertTrue(any(p.endswith('answers.json') for p in f['protected_files']))
    def test_mock_export_rejected_before_sdk_or_network(self):
        from handoffforge.lens_export import export_optimization
        self.execute()
        with patch('handoffforge.lens_export.query_spans') as query:
            with self.assertRaises(ValueError):export_optimization(self.exp,'team/project')
            query.assert_not_called()

    def test_pattern_reader_not_specific_to_deployment_or_d02(self):
        config=read_json(DEFAULT_CONFIG);config['proposal_cases']=['ANOTHER-DEV']
        records=[]
        for n in [1,2]:
            cid=f'other:call:{n}';eid=f'other:event:{n}'
            records.append({'case':{'id':'ANOTHER-DEV'},'findings':[{'category':'report_contract_violation','call_id':cid}],
                'events':[{'event':'model_request','call_id':cid,'payload':{'messages':[{}, {'content':json.dumps({'observations':[{'id':'L1','message':'public fixture'}]})}]}},
                          {'event':'model_response','call_id':cid,'event_id':eid,'payload':{'agent':'logs','failure_category':'validation','value':{},'error':'fixture feedback'}}]})
        packet=failure_packet(config,records,load_harness(),snapshot(load_harness()))
        self.assertEqual(packet['repeated_patterns'][0]['role'],'logs')
        self.assertEqual(len(packet['failures']),2)

    def test_unapproved_file_content_not_in_proposer_input(self):
        (self.root/'future-hidden-fixture.json').write_text('{"private":"DO_NOT_LEAK_opaque_label"}')
        self.prepare()
        self.assertNotIn('DO_NOT_LEAK_opaque_label',(self.exp/'proposer-input.json').read_text())

    def test_forge_controller_record_uses_zero_llm_spans_with_mocked_transport(self):
        try:
            from coreweave.forge.agentlens import tracing
        except ImportError:
            self.skipTest('Optional tracing SDK not installed')
        from handoffforge.lens_export import export_optimization
        self.execute()
        # Explicit synthetic transport fixture; bypass sealing only within this
        # test to exercise a real-record-shaped exporter without network access.
        for name in ['experiment.json','proposal-call.json']:
            p=self.exp/name;v=read_json(p);v['simulated']=False;write_json(p,v)
        stored=[]
        def log_turn(**kwargs):
            attrs={'handoffforge':{'controller_record':kwargs['attributes']['handoffforge.controller_record'],'is_model_call':False}}
            self.assertEqual(kwargs['spans'],[])
            stored.append({'operation_name':'invoke_agent','raw_span_dump':json.dumps({'attributes':attrs})})
        with patch.dict(os.environ,{'WANDB_API_KEY':'unit-test-placeholder-key'}), \
             patch('handoffforge.optimization.verify_outputs'), \
             patch('handoffforge.lens_export.export_saved_run',return_value={'status':'verified_by_readback'}) as trials, \
             patch('handoffforge.lens_export._export_model_records',return_value={'status':'verified_by_readback'}) as proposer, \
             patch('handoffforge.lens_export.query_spans',side_effect=lambda *args:list(stored)), \
             patch.object(tracing,'init') as init, patch.object(tracing,'log_turn',side_effect=log_turn):
            receipt=export_optimization(self.exp,'unit-test/project')
            self.assertEqual(trials.call_count,6);self.assertEqual(proposer.call_count,1)
            self.assertEqual(receipt['inference_calls_for_export'],0)
            self.assertEqual(receipt['controller'],'verified_by_readback')
            init.return_value.force_flush.assert_called_once()


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        metrics={'diagnosis_category_correct':True,'delivery_payloads_intact':True,'received_sufficient_set_ids':True,
                 'specialist_reporting_coverage_ids':1.,'delivery_retention_ids':1.,'final_citation_sufficient_set_coverage_ids':1.,'final_citation_precision_ids':1.}
        def rows(early=False):
            result=[]
            for cid in ['A','B','C']*2:
                roles=['logs','deployment'] if early and cid=='B' else ['logs','deployment','database','coordinator']
                result.append({'case_id':cid,'analysis':{'run_status':'completed','operational_failure':None,'metrics':copy.deepcopy(metrics)},
                    'calls':[{'agent':r,'token_usage':{'total_tokens':100},'seconds':1.} for r in roles]})
            return result
        self.old=rows(True);self.new=rows();self.thresholds={'matched_token_ratio':1.25,'matched_latency_ratio':2.}
    def compare(self):return objective_comparison(self.new,self.old,self.thresholds)
    def test_newly_reached_roles_do_not_count_as_cost_regression(self):
        c=self.compare()
        self.assertEqual(c['matched_ratios'],{'tokens':1.,'latency':1.})
        self.assertEqual(c['newly_reached_groups'],[['B','coordinator'],['B','database']])
        self.assertEqual(c['reference_totals']['calls'],20);self.assertEqual(c['candidate_totals']['calls'],24)
    def test_token_tolerance_rejects(self):
        for r in self.new:
            for c in r['calls']:c['token_usage']['total_tokens']=126
        self.assertIn('Efficiency tolerance exceeded: tokens',self.compare()['failures'])
    def test_latency_tolerance_rejects(self):
        for r in self.new:
            for c in r['calls']:c['seconds']=2.01
        self.assertIn('Efficiency tolerance exceeded: latency',self.compare()['failures'])
    def test_unknown_tokens_not_zero(self):
        self.new[0]['calls'][0]['token_usage']['total_tokens']=None
        self.assertIsNone(self.compare()['matched_ratios']['tokens'])
        self.assertTrue(self.compare()['unknown'])
    def test_incomplete_schedule_cannot_pass(self):
        self.new.pop()
        self.assertTrue(any('schedule' in f for f in self.compare()['failures']))
    def test_evidence_regression_rejects(self):
        self.new[0]['analysis']['metrics']['specialist_reporting_coverage_ids']=.9
        self.assertTrue(any('Evidence metric regression' in f for f in self.compare()['failures']))


if __name__=='__main__':unittest.main()
