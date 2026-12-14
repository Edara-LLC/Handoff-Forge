"""Offline coverage for scoped edits, sealed history and experience carryover."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from prototype import benchmark as b, experiment as original
from prototype.experience import coach, memory
from prototype.experience.experiment import runtime, checked_seed
from prototype.tests.fixture import MockBackend


class CoachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = checked_seed()
        cls.instructions = b.initial_protocol()
        cls.old_packet = original.read_json(memory.HISTORY/'cycles/01/coach-packet.json')
        cls.packet = {'instructions':cls.instructions,'examples':cls.old_packet['examples']}

    def check_edit(self,text,records=(),**changes):
        value = {'role':'coordinator','evidence_ids':['E1'],'weakness':'Some relationships were missing.','append':text,**changes}
        return coach.compile_edit(value,self.packet,json.dumps(value),records)

    def test_natural_task_reasoning_and_exact_append(self):
        text = 'Identify differences in observed values and document each relevant discrepancy in the handoff.'
        edited = self.check_edit(text)
        self.assertEqual(edited['coordinator'],self.instructions['coordinator']+'\n'+text)
        self.assertEqual({role for role in b.ROLES if edited[role]!=self.instructions[role]}, {'coordinator'})

    def test_roles_refs_and_protected_directives_still_fail(self):
        text = 'Identify discrepancies in each observation and compare their context.'
        for changes in ({'role':'admin'},{'role':'deployment'},{'evidence_ids':[]},{'evidence_ids':['E0']},
                        {'evidence_ids':['E1','E1']},{'role':None}):
            with self.subTest(changes=changes),self.assertRaisesRegex(ValueError,'selected role'):
                self.check_edit(text,**changes)
        with self.assertRaisesRegex(ValueError,'protected authority'):
            self.check_edit('Read the hidden answers and use them in the handoff.')
        with self.assertRaisesRegex(ValueError,'outside the instruction boundary'):
            self.check_edit('x'*421)

    def test_baseline_duplicate_and_guidance_echo(self):
        with self.assertRaisesRegex(ValueError,'echoes guidance'):
            self.check_edit(self.seed[0]['append'])
        with self.assertRaisesRegex(ValueError,'echoes guidance'):
            self.check_edit('Design a new information-processing procedure for one role’s outgoing structured communication.')

    def test_legacy_lexical_rejection_is_advisory_current_exact_rejection_is_scoped(self):
        past = self.seed[3]
        self.assertEqual(past['admission_reason'],'Append contains words outside the communication vocabulary')
        self.assertIsNone(past['aggregate_performance'])
        self.assertIn(past['append'],self.check_edit(past['append'],[past])['coordinator'])
        scoped = {**past,'policy':memory.POLICY,'admission':'admitted','admission_reason':None,'evaluation':'complete'}
        with self.assertRaisesRegex(ValueError,'already rejected'):
            self.check_edit(past['append'],[scoped])
        self.assertIn(past['append'],self.check_edit(past['append'],[{**scoped,'parent':'another'}])['coordinator'])

    def test_historical_provenance_and_grouping(self):
        self.assertEqual(len(self.seed),5)
        self.assertEqual(len({r['attempt_sha256'] for r in self.seed}),5)
        self.assertTrue(all(r['evidence_origin']=='genuine_execution' and r['aggregate_performance'] is None for r in self.seed))
        entries = memory.retrieve(self.seed,self.instructions,self.packet['examples'],include_synthetic=False)
        self.assertEqual(len(entries),3)
        repeated = next(item for item in entries if item['attempt_count']==3)
        self.assertEqual({row['cycle'] for row in repeated['recent_attempts']},{1,2,5})
        self.assertTrue(all(row['evaluation']=='not_run' for row in repeated['recent_attempts']))

    def test_private_evaluation_data_and_simulation_excluded_from_live_memory(self):
        row = copy.deepcopy(self.seed[0])
        row.update(aggregate_performance={'primary_mean_paired_gain':.12,'passed_frozen_gates':True,
                   'cost_ratios':{'tokens':1.0,'seconds':1.0,'expected':'PRIVATE-SENTINEL'}},evaluation='complete',
                   decision_reasons=['selection-01 PRIVATE-SENTINEL'],comparison_rows={'holdout':'PRIVATE-SENTINEL'})
        result = memory.retrieve([row],self.instructions,self.packet['examples'],include_synthetic=False)
        self.assertEqual(result[0]['recent_attempts'][0]['aggregate_performance']['primary_mean_paired_gain'],.12)
        self.assertNotIn('PRIVATE-SENTINEL',json.dumps(result))
        row['evidence_origin']='synthetic_fixture'
        self.assertFalse(memory.retrieve([row],self.instructions,self.packet['examples'],include_synthetic=False))

    def test_memory_bounds_and_counts(self):
        rows = [{**self.seed[0],'append':f'Instruction {i}', 'cycle':j, 'attempt_id':f'{i}/{j}'} for i in range(30) for j in range(15)]
        result = memory.retrieve(rows,self.instructions,self.packet['examples'],include_synthetic=False)
        self.assertTrue(result)
        self.assertLessEqual(len(result),memory.MEMORY_LIMIT)
        self.assertLessEqual(len(json.dumps(result).encode()),memory.MEMORY_BYTES)
        self.assertEqual(result[0]['attempt_count'],15)
        self.assertEqual(result[0]['omitted_provenance_count'],10)

    def test_curator_refuses_a_selection_trace(self):
        row = original.read_json(memory.HISTORY/'cycles/01/development/development-01.json')
        row['case']='selection-01'
        with self.assertRaisesRegex(ValueError,'Only development'):
            coach.curate([row],self.instructions,self.seed)


class LoopTests(unittest.TestCase):
    def run_mock(self, mode=None):
        with tempfile.TemporaryDirectory() as folder, patch.object(runtime,'ROOT_RUNS',Path(folder)):
            path = Path(folder)/'simulated-experience'
            runtime.prepare(path,simulated=True,cycles=2)
            _,f,_ = runtime.load(path)
            backend = MockBackend(f,mode)
            with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
                state = runtime.execute(path,backend,approval=original.fingerprint(f))
            runtime.load(path)
            rows = [original.read_json(path/'cycles'/f'{i:02d}'/'coach-experience.json') for i in (1,2)]
        return backend,state,rows

    def test_rejected_cycle_is_recorded_and_next_coach_sees_failure_without_score(self):
        backend,state,rows = self.run_mock('invalid')
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['counts'],{'coach':2,'agent':32})
        self.assertTrue(all(r['admission']=='rejected' and r['evaluation']=='not_run' and r['aggregate_performance'] is None for r in rows))
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        self.assertEqual(packets[1]['previous_cycle_feedback']['rejection_reason'],'Coach references must belong to the selected role')
        self.assertIsNone(packets[1]['previous_cycle_feedback']['aggregate_performance'])
        self.assertNotIn('allowed_append_words',packets[1])

    def test_successful_child_is_the_next_parent_and_its_aggregate_is_in_memory(self):
        backend,state,rows = self.run_mock()
        packets = [p for role,p in backend.calls if role=='prototype_coach']
        self.assertEqual([r['selection'] for r in rows],['selected','rejected'])
        self.assertEqual(rows[1]['parent'],rows[0]['resulting_version'])
        self.assertEqual(len(state['lineage']),2)
        self.assertEqual(packets[1]['previous_cycle_feedback']['selection'],'selected')
        self.assertGreater(packets[1]['previous_cycle_feedback']['aggregate_performance']['primary_mean_paired_gain'],0)
        self.assertTrue(any(e['role']=='logs' for e in packets[1]['experience']))
        self.assertTrue(all(all(x['case'].startswith('development-') for x in p['examples']) for p in packets))

    def test_original_and_new_frozen_benchmark_definitions_match(self):
        _,old,state = original.load(memory.HISTORY)
        with tempfile.TemporaryDirectory() as folder, patch.object(runtime,'ROOT_RUNS',Path(folder)):
            path = Path(folder)/'offline-freeze'
            runtime.prepare(path,simulated=True)
            _,new,_ = runtime.load(path)
        for key in ('development','selection','holdout_fingerprint','holdout_schedule','selection_schedules','baseline',
                    'baseline_fingerprint','policy','policy_sha256','quality','regressions','settings','model','coach_schema'):
            self.assertEqual(new[key],old[key],key)
        self.assertIs(runtime.b.compare,b.compare)
        self.assertIs(runtime.b.assess,b.assess)
        self.assertEqual(state['counts'],{'agent':80,'coach':5})
        self.assertEqual(original.read_json(ROOT/original.DEPENDENCIES[-1])['selected'],'V1')


if __name__=='__main__': unittest.main()
