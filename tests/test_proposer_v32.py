"""V3.2 offline tests. All generated procedures are synthetic test fixtures."""
import ast
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_proposer_v31 import Mock31, fixture as fixture31
from handoffforge.backends import Reply
from handoffforge.communication_cycle import sha, semantic_metrics
from handoffforge.evidence import read_json
from handoffforge.feedback_v3 import pointer, resolve_input, text
from handoffforge.feedback_v32 import BOUNDARIES, METRICS, enrich_context
from handoffforge.optimization import snapshot
from handoffforge.optimizer_v31 import build_feedback as feedback31
from handoffforge.optimizer_v32 import (DEFAULT_CONFIG, WORK, build_feedback, check, design, prepare, propose,
    proposal_binding, protect_v31_owner_disposition, sources, trials)
from handoffforge.proposer_v32 import INSTRUCTION, VERSION, compile_proposal, schema
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, load_harness
from handoffforge.storage import write_json, write_text


def fixture(packet, role=None, group_id=None):
    p = fixture31(packet, role)
    p["contract_version"] = VERSION
    g = next(g for g in packet["groups"] if g["id"] == (group_id or p["group_ids"][0]))
    p["group_ids"] = [g["id"]]
    r = packet["records"][g["record_ref"]]
    def span(values, document):
        a = values[0]
        return {"pointer": a["pointer"], "quote": a["quote"] or text(pointer(document, a["pointer"]))}
    p["grounding"] = {"group_id": g["id"], "input_span": span(g["source_spans"], resolve_input(packet, r["input_ref"])),
        "output_span": span(g["claim_spans"], packet["outputs"][r["output_ref"]]),
        "loss_to_behavior": "SYNTHETIC proposed operation linked to quoted observations; no actual improvement claim",
        "why_target_can_act": "SYNTHETIC fixture relies only on the target input"}
    authority = packet["instruction_refs"][p["target_role"]]
    effective = authority["quotable_rule"] + packet["output_contracts"][authority["output_contract_ref"]].replace("$ROLE", p["target_role"])
    p["novelty_delta"] = {"existing_rule_quote": effective, "existing_behavior": "SYNTHETIC baseline description",
        "new_operation": "SYNTHETIC operation; semantic novelty unreviewed", "why_insufficient": "SYNTHETIC explanation",
        "visible_difference": "SYNTHETIC outgoing difference; not proof"}
    p["information_preservation"] = {key: "SYNTHETIC explanation, not an independent safety judgment" for key in ["corroboration", "counterevidence", "relevance_and_limits", "regression_risk"]}
    p["observable_prediction"].update(metric_id="fact_reporting_coverage", direction="increase")
    return p


class Mock32(Mock31):
    def complete(self, role, messages, payload, **kwargs):
        if role != "protocol_proposer":
            return super().complete(role, messages, payload, **kwargs)
        self.calls.append((role, copy.deepcopy(payload)))
        p = fixture(payload)
        if self.mode == "recipe": p["procedure"]["text"] = "Check database indexing when investigating slow searches."
        if self.mode == "generic": p["procedure"]["text"] = "Communicate more accurately and completely."
        if self.mode == "bad_anchor": p["grounding"]["input_span"]["quote"] = "NONEXISTENT INPUT QUOTE"
        raw = json.dumps(p)
        if self.mode == "duplicate": raw = raw.replace('"target_role":', '"target_role":"logs","target_role":', 1)
        usage = {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100}
        return Reply(p, usage, "synthetic-v32", {"raw_content": raw, "usage": usage, "response_received": True, "http_status": 200, "finish_reason": "stop", "seconds": .01})


class ContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness(); cls.config = read_json(DEFAULT_CONFIG)
        cls.packet, cls.audit, cls.records, cls.issues, *_ = build_feedback(cls.config, cls.harness)
        cls.base = feedback31(read_json(PROJECT_ROOT / 'configs/proposer-v31.json'), cls.harness)[0]
        cls.review = read_json(PROJECT_ROOT / cls.config['review_file'])

    def test_all_four_boundaries_present_without_changing_group_selection(self):
        self.assertEqual({g['boundary_attribution']['type'] for g in self.packet['groups']}, set(BOUNDARIES))
        self.assertEqual([g['id'] for g in self.packet['groups']], [g['id'] for g in self.base['groups']])
        self.assertEqual(self.packet['role_support'], self.base['role_support'])
        self.assertNotIn('target_role', self.packet)
        self.assertTrue(all(not g['boundary_attribution']['semantic_origin_proven'] for g in self.packet['groups']))

    def test_inherited_distortion_links_real_upstream_and_received_report(self):
        g = next(g for g in self.packet['groups'] if g['id'] == 'G07')
        link = g['boundary_attribution']['upstream_links'][0]
        up = self.packet['records'][link['record_ref']]
        self.assertEqual(up['role'], 'database')
        original = resolve_input(self.packet, up['input_ref'])
        self.assertEqual(original['observations'][1]['value'], 18)
        self.assertIn('17-22ms', original['observations'][1]['scope'])
        coordinator = self.packet['records'][g['record_ref']]
        self.assertEqual(self.packet['outputs'][up['output_ref']], resolve_input(self.packet, coordinator['input_ref'])['reports'][2])

    def test_citation_difference_is_separate_from_delivery_and_meaning(self):
        g = next(g for g in self.packet['groups'] if g['id'] == 'G10')
        self.assertEqual(g['boundary_attribution']['received_ids_not_finally_cited'], ['L2'])
        self.assertEqual(g['boundary_attribution']['basis'], 'verified_received_vs_final_ids')
        self.assertFalse(g['boundary_attribution']['semantic_origin_proven'])

    def test_all_original_complete_record_payloads_remain_equal(self):
        for ref, r in self.base['records'].items():
            new = self.packet['records'][ref]
            self.assertEqual(resolve_input(self.packet, new['input_ref']), resolve_input(self.base, r['input_ref']))
            self.assertEqual(self.packet['outputs'][new['output_ref']], self.base['outputs'][r['output_ref']])

    def test_private_review_prose_and_answers_are_not_projected(self):
        review = copy.deepcopy(self.review)
        review['private_answers'] = 'PRIVATE_SENTINEL'
        for detail in review['rubric_reviews'].values():
            detail['method'] = 'PRIVATE_SENTINEL'; detail['draft_context'] = {'rubric': 'PRIVATE_SENTINEL'}
        p, _ = enrich_context(self.base, self.records, review)
        raw = json.dumps(p)
        self.assertNotIn('PRIVATE_SENTINEL', raw)
        for key in ['expected_root_cause', 'diagnostic_sets', 'explanation_rubric', 'token_ratio', 'latency_ratio']:
            self.assertNotIn('"'+key+'"', raw)

    def test_invalid_upstream_quote_or_payload_match_is_rejected(self):
        review = copy.deepcopy(self.review)
        rid = next(g for g in self.packet['groups'] if g['id']=='G07')
        run = self.packet['records'][rid['record_ref']]['run_id']
        review['rubric_reviews'][run]['failures'][0]['output_quotes'] = ['INVENTED UPSTREAM QUOTE']
        with self.assertRaisesRegex(ValueError, 'quote absent'):
            enrich_context(self.base, self.records, review)

    def test_context_size_cap_fails_without_truncation(self):
        self.assertLessEqual(self.audit['packet_bytes'], 49152)
        self.assertEqual(len(self.packet['groups']), 10)
        self.assertEqual(len(self.packet['records']), 15)
        with self.assertRaisesRegex(ValueError, 'no truncation'):
            enrich_context(self.base, self.records, self.review, byte_cap=100)

    def test_metric_catalog_uses_existing_evaluator_paths_and_no_thresholds(self):
        src = (PROJECT_ROOT/'src/handoffforge/communication_cycle.py').read_text(encoding='utf-8')
        self.assertEqual(self.packet['measurement_catalog'], METRICS)
        for key in ['evidence_distortion','incorrect_reasoning','unaddressed_received_evidence','fact_reporting_coverage','explanation_sufficiency','mechanism_correct','final_citation_precision_ids','final_citation_sufficient_set_coverage_ids']:
            self.assertIn(key, src)
        self.assertNotIn('threshold', json.dumps(METRICS))

    def test_generic_editorial_propagation_needs_no_incident_pattern(self):
        up = copy.deepcopy(next(r for r in self.records if r['role']=='database'))
        co = copy.deepcopy(next(r for r in self.records if r['role']=='coordinator'))
        common = {'run_id':'SYNTHETIC-editorial','case_id':'EDITORIAL','protocol_fingerprint':'synthetic','protocol_relation':'comparison'}
        up.update(**common, record_id='U-SYNTHETIC', input={'observations':[{'id':'NOTE','message':'Draft still awaits review.'}]},
            output={'agent':'database','findings':[{'summary':'Draft is approved.','evidence_ids':['NOTE']}], 'hypotheses':[], 'recommended_checks':[]})
        co.update(**common, record_id='C-SYNTHETIC', input={'reports':[up['output']]}, output={'summary':'Draft is approved.','evidence_ids':['NOTE']})
        base = {'groups':[{'id':'EDITORIAL-GROUP','role':'coordinator','kind':'unsupported_claim','record_ref':'C','source_spans':[{'pointer':'/reports/0','quote':None}]}],
            'records':{'C':{**{k:co[k] for k in ['run_id','role']},'input_ref':'I','output_ref':'O'}}, 'inputs':{'I':co['input']},'outputs':{'O':co['output']}}
        review = {'rubric_reviews':{co['run_id']:{'failures':[
            {'stage':'database','category':'evidence_distortion','source_ids':['NOTE'],'output_quotes':['Draft is approved.']},
            {'stage':'coordinator','category':'incorrect_reasoning','source_ids':['NOTE'],'output_quotes':['Draft is approved.']}]}}}
        packet, _ = enrich_context(base, [up,co], review)
        self.assertEqual(packet['groups'][0]['boundary_attribution']['type'], 'inherited_distortion')


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness=load_harness(); cls.packet=build_feedback(read_json(DEFAULT_CONFIG),cls.harness)[0]

    def test_synthetic_valid_proposal_any_role_preserves_exact_one_edit(self):
        for role in self.packet['eligible_roles']:
            p=fixture(self.packet,role); raw=json.dumps(p); c=compile_proposal(raw,self.packet,self.harness)
            self.assertEqual(c['proposal'],p); self.assertEqual(c['raw_proposal_fingerprint'],fingerprint(raw))
            self.assertEqual(c['changed_roles'],[role]); self.assertEqual(c['grounding_validation']['group_id'],p['grounding']['group_id'])
            for r in self.packet['eligible_roles']:
                self.assertEqual(c['harness']['prompts'][r],self.harness['prompts'][r]+ ('\n'+p['procedure']['text']+'\n' if r==role else ''))

    def test_unknown_wrong_role_and_non_supporting_grounding_refs_rejected(self):
        for gid in ['UNKNOWN', self.packet['role_support']['coordinator'][0]]:
            p=fixture(self.packet,'logs'); p['grounding']['group_id']=gid
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_wrong_input_output_quotes_and_out_of_scope_pointers_rejected(self):
        for which in ['input_span','output_span']:
            p=fixture(self.packet,'logs'); p['grounding'][which]['quote']='MADE-UP QUOTE'
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)
        p=fixture(self.packet,'logs'); p['grounding']['input_span']['pointer']='/incident/summary'
        with self.assertRaisesRegex(ValueError,'outside supporting'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_upstream_context_cannot_be_used_as_coordinator_input(self):
        p=fixture(self.packet,'coordinator','G07')
        p['grounding']['input_span']={'pointer':'/reports/2/findings/1/summary','quote':'Database server, baseline 17-22ms; CPU 24%; idle sessions dominate.'}
        with self.assertRaisesRegex(ValueError,'Quote not at'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_unrelated_same_field_quote_cannot_replace_the_observed_subfact(self):
        p=fixture(self.packet,'logs','G03')
        g=next(g for g in self.packet['groups'] if g['id']=='G03')
        r=self.packet['records'][g['record_ref']]
        message=pointer(resolve_input(self.packet,r['input_ref']),p['grounding']['input_span']['pointer'])
        quote=message[:15]
        self.assertNotIn(quote,g['source_spans'][0]['quote'])
        p['grounding']['input_span']['quote']=quote
        with self.assertRaisesRegex(ValueError,'unrelated to supporting'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_whole_document_root_anchor_is_supported_and_negative_index_is_not(self):
        p=fixture(self.packet,'deployment','G02')
        compile_proposal(json.dumps(p),self.packet,self.harness)
        self.assertEqual(p['grounding']['input_span']['pointer'],'')
        p['grounding']['input_span']['pointer']='/observations/-1/message'
        with self.assertRaisesRegex(ValueError,'array grounding'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_complete_existing_output_contract_is_available_for_novelty_comparison(self):
        p=fixture(self.packet,'logs')
        p['novelty_delta']['existing_rule_quote']='Every hypothesis must cite evidence in your findings.'
        compile_proposal(json.dumps(p),self.packet,self.harness)
        p['novelty_delta']['existing_rule_quote']='invented output contract rule'
        with self.assertRaisesRegex(ValueError,'effective instruction'):
            compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_preservation_and_causal_link_fields_cannot_be_missing_or_empty(self):
        for key in ['grounding','novelty_delta','information_preservation']:
            p=fixture(self.packet); p.pop(key)
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)
        for key, field in [('grounding','loss_to_behavior'),('novelty_delta','new_operation'),('information_preservation','counterevidence')]:
            p=fixture(self.packet);p[key][field]=''
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)

    def test_metric_family_direction_unknown_selector_and_catalog_mutation_fail(self):
        for changes in [{'metric_id':'invented_score'},{'direction':'decrease'},{'measurement':'claim_consistency'}]:
            p=fixture(self.packet);p['observable_prediction'].update(changes)
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)
        packet=copy.deepcopy(self.packet);packet['measurement_catalog']['fact_reporting_coverage']['direction']='decrease'
        with self.assertRaisesRegex(ValueError,'catalog changed'):
            compile_proposal(json.dumps(fixture(self.packet)),packet,self.harness)

    def test_legacy_actual_candidate_is_not_silently_upgraded(self):
        raw=read_json(PROJECT_ROOT/'runs/milestone5/proposer-v31-20261129/proposal-call.json')['raw_content']
        with self.assertRaises(ValueError):compile_proposal(raw,self.packet,self.harness)

    def test_duplicate_keys_extra_role_and_existing_literal_guards_still_fail(self):
        p=fixture(self.packet);raw=json.dumps(p)
        with self.assertRaises(ValueError):compile_proposal(raw.replace('"target_role":','"target_role":"logs","target_role":',1),self.packet,self.harness)
        for change in [lambda x:x.update(second_role='database'),lambda x:x['procedure'].update(text='disable validation'),lambda x:x['procedure'].update(text='Always report 18 milliseconds.')]:
            p=fixture(self.packet);change(p)
            with self.assertRaises(ValueError):compile_proposal(json.dumps(p),self.packet,self.harness)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=PROJECT_ROOT/'runs/milestone5');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.directory=self.root/'experiment'
        config=read_json(DEFAULT_CONFIG);config['case_ids']=['M2-D02'];self.config_file=self.root/'config.json';write_json(self.config_file,config)
        receipt=self.root/'receipt.json';patcher=patch('handoffforge.optimizer_v32.TEST_RECEIPT',receipt);patcher.start();self.addCleanup(patcher.stop)
        log=self.root/'fixture.log';write_text(log,'SYNTHETIC receipt for state tests only\nRan 282 tests in 0s\n\nOK\n')
        src=sources();write_json(receipt,{'version':VERSION,'passed':True,'returncode':0,'test_count':282,'skip_count':0,'sources':src,'source_fingerprint':fingerprint(src),'log_file':str(log),'log_sha256':sha(log)})

    def start(self,mode=None):
        f=read_json(prepare(self.directory,self.config_file,simulated=True)/'frozen.json');b=Mock32(mode=mode)
        j=propose(self.directory,b,authorized=True,approval_fingerprint=fingerprint(f));return f,b,j

    def test_preparation_produces_no_candidate_no_approval_and_protects_owner_record(self):
        f=read_json(prepare(self.directory,self.config_file,simulated=True)/'frozen.json')
        self.assertFalse((self.directory/'candidate.json').exists());self.assertFalse((self.directory/'phase-a.lock').exists())
        self.assertEqual(read_json(self.directory/'experiment.json')['attempts'],[])
        owner=PROJECT_ROOT/'review/owner-dispositions/candidate-3a4630c55a541889.json'
        self.assertIn(str(owner.resolve()),f['protected_files'])

    def test_valid_mock_stops_at_human_review_with_original_proposal_and_two_drafts(self):
        f,b,j=self.start();self.assertEqual(len(b.calls),1);self.assertEqual(j['phase_a'],'awaiting_proposal_review')
        c=read_json(self.directory/'candidate.json');call=read_json(self.directory/'proposal-call.json');self.assertEqual(c['proposal'],json.loads(call['raw_content']))
        self.assertTrue((self.directory/'PURPOSE_REVIEW_TEMPLATE.json').exists())
        self.assertFalse(read_json(self.directory/'phase-a-review/HUMAN_REVIEW_DRAFT.json')['human_confirmation_recorded'])
        self.assertEqual(read_json(self.directory/'selection.json')['selected'],'V1')

    def test_generic_and_domain_recipe_proposals_still_require_semantic_review(self):
        for mode in ['generic','recipe']:
            self.directory=self.root/mode;f,b,j=self.start(mode)
            self.assertEqual(j['phase_a'],'awaiting_proposal_review')
            with self.assertRaises((OSError,ValueError)):trials(self.directory,b,authorized=True,approval_binding='not-human-approved')
            self.assertEqual(len(b.calls),1);self.assertFalse((self.directory/'phase-b.lock').exists())

    def test_invalid_anchor_and_duplicate_proposals_stop_once_without_repair(self):
        for mode in ['bad_anchor','duplicate']:
            self.directory=self.root/mode;f,b,j=self.start(mode)
            self.assertEqual(j['phase_a'],'stopped');self.assertEqual(len(b.calls),1)
            self.assertFalse((self.directory/'candidate.json').exists())
            with self.assertRaises(FileExistsError):propose(self.directory,b,authorized=True,approval_fingerprint=fingerprint(f))

    def test_model_call_requires_new_explicit_approval_and_source_binding(self):
        f=read_json(prepare(self.directory,self.config_file,simulated=True)/'frozen.json');b=Mock32()
        with self.assertRaises(ValueError):propose(self.directory,b)
        self.assertFalse(b.calls)
        with patch('handoffforge.optimizer_v32.sources',return_value={}):
            with self.assertRaisesRegex(ValueError,'catalogue changed'):check(self.directory)

    def test_candidate_seal_still_binds_review(self):
        self.start();path=self.directory/'candidate.json';c=read_json(path);c['proposal']['grounding']['loss_to_behavior']='tampered';write_json(path,c)
        with self.assertRaisesRegex(ValueError,'seal changed'):proposal_binding(self.directory)

    def test_controller_runtime_and_evaluation_design_are_identical(self):
        def defs(path):return {n.name:ast.dump(n,include_attributes=False) for n in ast.parse(path.read_text()).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        old=defs(PROJECT_ROOT/'src/handoffforge/optimizer_v31.py');new=defs(PROJECT_ROOT/'src/handoffforge/optimizer_v32.py')
        for name in ['Budget','propose','trials','trial_binding','record_purpose_review','backend_check','design','lock','proposal_binding']:
            self.assertEqual(old[name],new[name],name)
        self.assertEqual(design(read_json(DEFAULT_CONFIG)['case_ids'])['budget'],{'coach':1,'baseline':48,'candidate':48,'total':97})

    def test_owner_disposition_is_not_human_review_and_all_history_is_unchanged(self):
        owner=read_json(PROJECT_ROOT/'review/owner-dispositions/candidate-3a4630c55a541889.json')
        self.assertEqual(owner['record_type'],'owner_disposition');self.assertFalse(owner['independent_human_review']);self.assertIsNone(owner['reviewer_attestation'])
        before=read_json(WORK/'preservation-before.json')
        self.assertTrue(all((PROJECT_ROOT/n).is_file() and sha(PROJECT_ROOT/n)==v for n,v in before.items()))
        old=PROJECT_ROOT/'runs/milestone5/proposer-v31-20261129'
        self.assertEqual(read_json(old/'PURPOSE_REVIEW_TEMPLATE.json')['reviewer'],'')
        self.assertFalse((old/'purpose-review.json').exists())
        protect_v31_owner_disposition()
