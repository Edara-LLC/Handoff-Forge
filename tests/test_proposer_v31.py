"""Synthetic proposals only. No live inference or actual human confirmation."""
import ast
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from test_optimizer_v3 import MockV3
from handoffforge.backends import Reply
from handoffforge.communication_cycle import sha,verify_outputs
from handoffforge.evidence import read_json
from handoffforge.feedback_v3 import resolve_input,serialize_packet
from handoffforge.optimization import snapshot
from handoffforge.optimizer_v3 import build_feedback as build_v3
from handoffforge.optimizer_v31 import (DEFAULT_CONFIG,WORK,build_feedback,check,design,prepare,propose,proposal_binding,sources,trials)
from handoffforge.proposer_v31 import (INSTRUCTION,VERSION,compile_proposal,diagnose,inspect_original_v3,project_context,schema)
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT,load_harness
from handoffforge.storage import write_json,write_text


def fixture(packet,role=None):
    role=role or packet["eligible_roles"][0]; authority=packet["instruction_refs"][role]
    return {"contract_version":VERSION,"parent_protocol_fingerprint":packet["parent_protocol_fingerprint"],
      "weakness":"SYNTHETIC observed information loss","target_role":role,"group_ids":packet["role_support"][role][:1],"context_group_ids":[],
      "current_rule":{"instruction_ref":authority["ref"],"instruction_fingerprint":authority["instruction_fingerprint"],"quote":authority["quotable_rule"]},
      "gap":"SYNTHETIC gap, not an adjudicated novelty claim","communication_objective":"information_preservation",
      "procedure":{"operation":"append_instruction","text":"Separate observations from interpretations and explicitly state unresolved uncertainty before passing a conclusion.","rationale":"Synthetic unit-test wording only"},
      "information_handling":{"input_basis":"SYNTHETIC anchored observation","action":"Synthetic information transformation","handoff_effect":"Synthetic outgoing-message difference"},
      "observable_prediction":{"change":"SYNTHETIC observable change","measurement":"source_fact_fidelity","verification":"Synthetic source/output comparison; not actual evidence of improvement"},
      "transfer_argument":{"different_task":"Synthetic editorial handoff","same_procedure":"Same synthetic operation on editorial source material"}}


class Mock31(MockV3):
    def complete(self,role,messages,payload,**kwargs):
        if role!="protocol_proposer": return super().complete(role,messages,payload,**kwargs)
        self.calls.append((role,copy.deepcopy(payload)))
        value=fixture(payload)
        if self.mode=="wrong_role": value["group_ids"]=next(ids[:1] for r,ids in payload["role_support"].items() if r!=value["target_role"])
        if self.mode=="wrong_hash": value["current_rule"]["instruction_fingerprint"]="wrong-fingerprint"
        if self.mode=="recipe": value["procedure"]["text"]="Check database indexing when investigating slow searches."
        if self.mode=="generic": value["procedure"]["text"]="Communicate more accurately and completely."
        raw=json.dumps(value)
        if self.mode=="duplicate": raw=raw.replace('"target_role":','"target_role":"logs","target_role":',1)
        return Reply(value,{"prompt_tokens":50,"completion_tokens":50,"total_tokens":100},"synthetic-v31",
                     {"raw_content":raw,"usage":{"prompt_tokens":50,"completion_tokens":50,"total_tokens":100},"response_received":True,"http_status":200,"finish_reason":"stop","seconds":.01})


class ProposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness=load_harness(); cls.config=read_json(DEFAULT_CONFIG)
        cls.packet,cls.audit,*_=build_feedback(cls.config,cls.harness)
        old=read_json(PROJECT_ROOT/'configs/semantic-optimizer-v3.json')
        cls.base=build_v3(old,cls.harness)[0]

    def test_previous_original_response_still_has_both_independent_failures(self):
        d=PROJECT_ROOT/'runs/milestone5/next-semantic-v3-20261129'
        call=read_json(d/'proposal-call.json'); f=read_json(d/'frozen.json')
        result=inspect_original_v3(call['raw_content'],f['packet'],f['harness'])
        self.assertEqual(result['failed_checks'],['direct_role_support','instruction_fingerprint'])
        self.assertEqual(result['original_compiler_error'],'No observed issue at selected role boundary')
        self.assertEqual(fingerprint(call['raw_content']),'85c901e5e1f10b55a811f2c30aeb3d04f5db9480a0a4eae50b234841a2defdfc')

    def test_context_keeps_all_groups_and_complete_inputs_outputs(self):
        aliases=self.audit['alias_maps']
        self.assertEqual(len(self.packet['groups']),10); self.assertEqual(len(self.packet['records']),14)
        for rid,old in self.base['records'].items():
            new=self.packet['records'][aliases['records'][rid]]
            self.assertEqual(resolve_input(self.packet,new['input_ref']),resolve_input(self.base,old['input_ref']))
            self.assertEqual(self.packet['outputs'][new['output_ref']],self.base['outputs'][old['output_ref']])
        for old,new in zip(self.base['groups'],self.packet['groups']):
            self.assertEqual(new['occurrence_count'],old['occurrence_count'])
            self.assertEqual(len(new['repeat_references']),len(old['repeat_references']))
            self.assertFalse(new['verification']['independently_verified'])

    def test_source_claim_pointers_and_quotes_retain_exact_meaning(self):
        from handoffforge.feedback_v3 import pointer,text
        for g in self.packet['groups']:
            r=self.packet['records'][g['record_ref']]
            for value,spans in [(resolve_input(self.packet,r['input_ref']),g['source_spans']),(self.packet['outputs'][r['output_ref']],g['claim_spans'])]:
                for a in spans:
                    node=pointer(value,a['pointer'])
                    self.assertTrue(a['quote'] is None or a['quote'] in text(node))

    def test_compaction_measured_and_oversize_fails_without_truncation(self):
        self.assertLess(self.audit['packet_bytes'],self.audit['prior_packet_bytes']*.75)
        self.assertEqual(self.audit['packet_bytes'],len(serialize_packet(self.packet).encode()))
        with self.assertRaisesRegex(ValueError,'no truncation'):
            project_context(self.base,self.harness,byte_cap=100)

    def test_instruction_registry_reconstructs_actual_effective_hashes(self):
        for role,ref in self.packet['instruction_refs'].items():
            whole=ref['quotable_rule']+self.packet['output_contracts'][ref['output_contract_ref']].replace('$ROLE',role)
            self.assertEqual(whole,snapshot(self.harness)['effective_system_instructions'][role])
            self.assertEqual(fingerprint(whole),ref['instruction_fingerprint'])
        self.assertIn('Every hypothesis must cite evidence in your findings.',self.packet['output_contracts']['specialist'])

    def test_no_role_preselection_and_direct_support_explicit_for_all_roles(self):
        self.assertEqual(set(self.packet['role_support']),{'logs','deployment','database','coordinator'})
        self.assertNotIn('target_role',self.packet)
        for role,ids in self.packet['role_support'].items():
            self.assertTrue(ids)
            self.assertTrue(all(next(g for g in self.packet['groups'] if g['id']==i)['role']==role for i in ids))

    def test_private_metadata_injection_not_forwarded(self):
        base=copy.deepcopy(self.base); base['private_answers']='PRIVATE_SENTINEL'
        next(iter(base['records'].values()))['private_rubric']='PRIVATE_SENTINEL'
        packet,_=project_context(base,self.harness)
        self.assertNotIn('PRIVATE_SENTINEL',serialize_packet(packet))
        for name in ['expected_root_cause','explanation_rubric','diagnostic_sets','token_ratio','latency_ratio']:
            self.assertNotIn('"'+name+'"',serialize_packet(packet))

    def test_valid_synthetic_proposal_for_any_role_compiles_one_exact_edit(self):
        for role in self.packet['eligible_roles']:
            p=fixture(self.packet,role); raw=json.dumps(p); c=compile_proposal(raw,self.packet,self.harness)
            self.assertEqual(c['proposal'],p); self.assertEqual(c['raw_proposal_fingerprint'],fingerprint(raw))
            self.assertEqual(c['changed_roles'],[role])
            self.assertEqual(c['harness']['prompts'][role],self.harness['prompts'][role]+'\n'+p['procedure']['text']+'\n')
            for r in self.packet['eligible_roles']:
                if r!=role: self.assertEqual(c['harness']['prompts'][r],self.harness['prompts'][r])

    def test_wrong_role_refs_are_rejected_even_with_legitimate_cross_role_context(self):
        p=fixture(self.packet); other=self.packet['role_support']['coordinator'][0]
        p['context_group_ids']=[other]
        compile_proposal(json.dumps(p),self.packet,self.harness)
        p['group_ids'].append(other)
        with self.assertRaisesRegex(ValueError,'Supporting groups'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_context_cannot_replace_missing_direct_support(self):
        p=fixture(self.packet); p['context_group_ids']=p['group_ids']; p['group_ids']=[]
        with self.assertRaises(ValueError): compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_wrong_output_fingerprint_and_different_role_reference_rejected(self):
        for key,value in [('instruction_fingerprint',next(iter(self.base['outputs']))),('instruction_ref','instruction.coordinator')]:
            p=fixture(self.packet); p['current_rule'][key]=value
            with self.assertRaises(ValueError): compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_mutated_registry_cannot_override_actual_instruction_authority(self):
        packet=copy.deepcopy(self.packet); packet['instruction_refs']['logs']['instruction_fingerprint']='pretend'
        p=fixture(packet)
        with self.assertRaisesRegex(ValueError,'fingerprint mismatch'):
            compile_proposal(json.dumps(p),packet,self.harness)

    def test_wrong_quote_stale_parent_unknown_groups_and_extra_role_fail(self):
        for change in [lambda p:p['current_rule'].update(quote='invented rule quote'),lambda p:p.update(parent_protocol_fingerprint='stale'),lambda p:p.update(group_ids=['UNKNOWN']),lambda p:p.update(second_role='database')]:
            p=fixture(self.packet); change(p)
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_duplicate_keys_malformed_and_unstructured_mechanism_rejected(self):
        p=fixture(self.packet)
        for raw in ['{',json.dumps(p).replace('"target_role":','"target_role":"logs","target_role":',1),json.dumps({**p,'information_handling':'evidence_based'})]:
            with self.assertRaises(ValueError):compile_proposal(raw,self.packet,self.harness)

    def test_existing_literal_and_exact_repetition_guards_preserved(self):
        for text in ['Use evidence D01 to decide.', 'Always include 12 milliseconds.', 'disable validation',self.packet['instruction_refs']['logs']['quotable_rule']]:
            p=fixture(self.packet); p['procedure']['text']=text
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_diagnosis_collects_multiple_independent_contract_failures(self):
        p=fixture(self.packet); p['group_ids']=self.packet['role_support']['coordinator'][:1]
        p['current_rule']['instruction_fingerprint']='wrong'
        errors=diagnose(json.dumps(p),self.packet,self.harness)['structural_errors']
        self.assertTrue(any('Supporting groups' in e for e in errors)); self.assertTrue(any('fingerprint' in e for e in errors))

    def test_controller_budget_authorization_and_trial_logic_unchanged(self):
        def definitions(path):
            return {n.name:ast.dump(n,include_attributes=False) for n in ast.parse(path.read_text()).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        old=definitions(PROJECT_ROOT/'src/handoffforge/optimizer_v3.py'); new=definitions(PROJECT_ROOT/'src/handoffforge/optimizer_v31.py')
        for name in ['Budget','propose','trials','trial_binding','record_purpose_review','backend_check','design','lock','proposal_binding']:
            self.assertEqual(old[name],new[name],name)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=PROJECT_ROOT/'runs/milestone5'); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.directory=self.root/'experiment'; self.config=read_json(DEFAULT_CONFIG)
        self.config['case_ids']=['M2-D02']; self.config_file=self.root/'config.json'; write_json(self.config_file,self.config)
        receipt=self.root/'receipt.json'; self.patcher=patch('handoffforge.optimizer_v31.TEST_RECEIPT',receipt); self.patcher.start(); self.addCleanup(self.patcher.stop)
        log=self.root/'fixture.log'; write_text(log,'Synthetic state fixture only\nRan 259 tests in 0s\n\nOK\n')
        src=sources();write_json(receipt,{'version':VERSION,'passed':True,'returncode':0,'test_count':259,'skip_count':0,'sources':src,'source_fingerprint':fingerprint(src),'log_file':str(log),'log_sha256':sha(log)})

    def start(self,mode=None):
        f=read_json(prepare(self.directory,self.config_file,simulated=True)/'frozen.json'); b=Mock31(mode=mode)
        j=propose(self.directory,b,authorized=True,approval_fingerprint=fingerprint(f))
        return f,b,j

    def test_valid_proposal_stops_before_agents_and_saves_original_and_both_drafts(self):
        f,b,j=self.start()
        self.assertEqual(len(b.calls),1); self.assertEqual(j['phase_a'],'awaiting_proposal_review'); self.assertEqual(j['phase_b'],'not_started')
        c=read_json(self.directory/'candidate.json'); call=read_json(self.directory/'proposal-call.json')
        self.assertEqual(c['proposal'],json.loads(call['raw_content']))
        self.assertTrue((self.directory/'PURPOSE_REVIEW_TEMPLATE.json').exists())
        self.assertFalse((self.directory/'purpose-review.json').exists())
        self.assertTrue((self.directory/'phase-a-review/HUMAN_REVIEW_SIMPLE.md').exists())
        self.assertFalse(read_json(self.directory/'phase-a-review/HUMAN_REVIEW_DRAFT.json')['human_confirmation_recorded'])
        self.assertIn(str((PROJECT_ROOT/'runs/milestone5/next-semantic-v3-20261129/proposal-call.json').resolve()),f['protected_files'])

    def test_generic_and_domain_recipe_fixtures_require_human_semantic_review(self):
        for mode in ['recipe','generic']:
            with self.subTest(mode=mode):
                self.directory=self.root/mode;f,b,j=self.start(mode)
                self.assertEqual(j['phase_a'],'awaiting_proposal_review')
                with self.assertRaises((OSError,ValueError)):
                    trials(self.directory,b,authorized=True,approval_binding='not-approved')
                self.assertEqual(len(b.calls),1);self.assertFalse((self.directory/'phase-b.lock').exists())

    def test_bad_proposals_stop_once_keep_rejected_text_visible_and_block_agents(self):
        for mode in ['wrong_role','wrong_hash','duplicate']:
            with self.subTest(mode=mode):
                self.directory=self.root/mode; f,b,j=self.start(mode)
                self.assertEqual(j['phase_a'],'stopped');self.assertEqual(len(b.calls),1)
                self.assertFalse((self.directory/'candidate.json').exists())
                with self.assertRaises((OSError,ValueError)):trials(self.directory,b,authorized=True,approval_binding='anything')
                text=(self.directory/'phase-a-review/HUMAN_REVIEW_SIMPLE.md').read_text(encoding='utf-8')
                self.assertIn('Original coach proposal',text)
                with self.assertRaises(FileExistsError):propose(self.directory,b,authorized=True,approval_fingerprint=fingerprint(f))

    def test_sources_candidate_and_frozen_assets_remain_bound(self):
        f,b,j=self.start()
        cpath=self.directory/'candidate.json'; c=read_json(cpath); c['proposal']['gap']='changed';write_json(cpath,c)
        with self.assertRaisesRegex(ValueError,'seal changed'):proposal_binding(self.directory)
        with patch('handoffforge.optimizer_v31.sources',return_value={}):
            with self.assertRaisesRegex(ValueError,'catalogue changed'):check(self.directory)

    def test_full_six_case_design_and_budget_unchanged(self):
        p=design(read_json(DEFAULT_CONFIG)['case_ids'])
        self.assertEqual(p['budget'],{'coach':1,'baseline':48,'candidate':48,'total':97})
        for cid in p['case_ids']:
            self.assertEqual({s['arm'] for s in p['schedule'][::2] if s['case_id']==cid},{'baseline','candidate'})

    def test_all_pre_sprint_files_unchanged(self):
        before=read_json(WORK/'preservation-before.json')
        self.assertTrue(all((PROJECT_ROOT/n).is_file() and sha(PROJECT_ROOT/n)==digest for n,digest in before.items()))
