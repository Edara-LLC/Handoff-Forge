"""Offline tests for factual scoring, isolated data flow and bounded recursion."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from autonomy.controller import Transport, Stop
from handoffforge.evidence import read_json
from handoffforge.protocol import fingerprint
from prototype import benchmark as b, experiment as e, forge
from prototype.tests.fixture import MockBackend, FIRST


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.case=b.generate('selection')[0];target=self.case['context']['target']
        self.reports=copy.deepcopy({role:{'facts':[f for f in rows if f['subject']==target]} for role,rows in self.case['channels'].items()})
        self.final={'facts':copy.deepcopy(self.case['expected']['facts']),
                    'conflicts':[dict(zip(('first','second'),p)) for p in self.case['expected']['conflicts']]}

    def score(self): return b.assess(self.case,self.reports,self.final)

    def test_correct_communication(self):
        a=self.score();self.assertEqual(a['primary'][0],a['primary'][1]);self.assertFalse(a['errors'])

    def test_source_omission_is_upstream_and_no_false_coordinator_blame(self):
        row=self.reports['logs']['facts'].pop();eid=row['id']
        self.final['facts']=[f for f in self.final['facts'] if f['id']!=eid]
        self.final['conflicts']=[p for p in self.final['conflicts'] if eid not in p.values()]
        a=self.score()
        self.assertEqual(a['distorted_or_missing_required_upstream'],1)
        self.assertFalse(a['boundaries']['coordinator']['issues'])
        self.assertNotEqual(a['primary'][0],a['primary'][1])

    def test_numerical_and_qualifier_distortions(self):
        row=next(f for f in self.final['facts'] if f['value'] is not None)
        row.update(value=row['value']+1,unit='kg',condition='different window')
        errors=self.score()['errors']
        self.assertTrue(all(errors['changed_'+field]==1 for field in ('value','unit','condition')))

    def test_unknown_is_preserved_only_as_unknown_null(self):
        row=next(f for f in self.final['facts'] if f['status']=='unknown')
        self.assertFalse(self.score()['errors'])
        row.update(value=0,status='observed')
        errors=self.score()['errors'];self.assertEqual(errors['changed_value'],1);self.assertEqual(errors['changed_status'],1)

    def test_unsupported_claim_and_false_conflict_lose_credit(self):
        self.final['facts'].append({**self.final['facts'][0],'id':'GHOST'})
        self.final['conflicts'].append({'first':'GHOST','second':self.final['facts'][0]['id']})
        errors=self.score()['errors'];self.assertEqual(errors['unsupported'],1);self.assertEqual(errors['inconsistent_conflict'],1)

    def test_coordinator_cannot_rescue_inherited_distortion_by_guessing_source(self):
        row=next(f for f in self.reports['logs']['facts'] if f['value'] is not None)
        row['value']+=1;a=self.score()
        self.assertEqual(a['errors']['changed_value'],2)
        self.assertLess(*a['end_to_end_exact'])

    def test_duplicate_required_fact_does_not_count(self):
        self.final['facts'].append(self.final['facts'][0]);a=self.score()
        self.assertEqual(a['errors']['duplicate'],2);self.assertLess(*a['end_to_end_exact'])

    def test_candidate_regression_blocks_even_with_primary_gain(self):
        cases=b.generate('selection');plan=b.schedule(cases,10)
        rows=[{**s,'status':'completed','metrics':{'primary':[10 if s['arm']=='parent' else 12,14],
              'upstream_exact':[6,6],'end_to_end_exact':[6,6],'end_to_end_conflicts':[2,2],
              'errors':{}},'tokens':100,'seconds':1} for s in plan]
        self.assertTrue(b.compare(rows,plan)['passed'])
        next(r for r in rows if r['arm']=='candidate')['metrics']['errors']['changed_condition']=1
        self.assertFalse(b.compare(rows,plan)['passed'])
        self.assertFalse(b.compare(rows[:-1],plan)['passed'])

    def test_echo_and_cross_role_and_domain_append_are_rejected(self):
        packet={'instructions':b.initial_protocol(),'examples':[{'id':'E1','role':'logs'}],'edit_boundary':'One role'}
        proposal={'role':'logs','evidence_ids':['E1'],'weakness':'missing fields','append':FIRST}
        self.assertTrue(b.compile_edit(proposal,packet,json.dumps(proposal))['logs'].endswith(FIRST))
        for change in ({'role':'database'},{'append':'Preserve each source ID, subject, measurement, value, unit, condition and status as supplied.'},
                       {'append':'Investigate SQL before making a report.'}):
            attempt={**proposal,**change}
            with self.assertRaises(ValueError):b.compile_edit(attempt,packet,json.dumps(attempt))

    def test_disjoint_split_reproducibility_and_counterbalance(self):
        cases=[c for split in b.SEEDS for c in b.generate(split)]
        self.assertEqual(len({c['context']['target'] for c in cases}),12)
        self.assertEqual({c['context']['domain'] for c in cases},{'Freight','Facilities'})
        for case in cases:
            ids=[fact['id'] for rows in case['channels'].values() for fact in rows]
            self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(b.generate('selection'),b.generate('selection'))
        for a,z in zip(*[iter(b.schedule(b.generate('selection'),39))]*2):
            self.assertEqual((a['case'],a['repetition']),(z['case'],z['repetition']));self.assertNotEqual(a['arm'],z['arm'])
        self.assertEqual(e.limits(5,4,4)['total'],405)

    def test_forge_requires_controller_event_readback(self):
        event={'type':'prototype_cycle_decision','decision':'rejected'}
        record={'call':{'call_id':'fixture'},'communication_events':[event]}
        custom={'call_id':'fixture','communication_events':json.dumps([event])}
        span={'operation_name':'chat','raw_span_dump':json.dumps({'attributes':{'handoffforge':custom}})}
        forge.verify_events([span],[record])
        with self.assertRaises(ValueError):forge.verify_events([span],[{**record,'communication_events':[]}])


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        guard=patch.object(e,'ROOT_RUNS',Path(self.tmp.name));guard.start();self.addCleanup(guard.stop)
        self.folder=Path(self.tmp.name)/'offline'
        self.v1=e.sha(ROOT/e.DEPENDENCIES[-1]);self.addCleanup(lambda:self.assertEqual(self.v1,e.sha(ROOT/e.DEPENDENCIES[-1])))

    def execute(self,mode=None,cycles=1):
        e.prepare(self.folder,simulated=True,cycles=cycles)
        _,f,_=e.load(self.folder);backend=MockBackend(f,mode)
        with patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('Unexpected network')):
            state=e.execute(self.folder,backend,approval=fingerprint(f))
        e.load(self.folder)
        return f,backend,state

    def test_select_continue_then_reject_and_rollback(self):
        f,backend,state=self.execute(cycles=2)
        first,second=state['cycles']
        self.assertEqual((first['decision'],second['decision']),('selected','rejected'))
        self.assertEqual(first['selected'],second['parent']);self.assertEqual(second['parent'],second['selected'])
        self.assertEqual(state['counts'],{'agent':160,'coach':2})
        for role,payload in backend.calls:
            if role=='prototype_coach':
                self.assertTrue(all(x['case'].startswith('development-') for x in payload['examples']))
                self.assertNotIn('expected',payload);self.assertNotIn('selection',payload)
            elif role=='coordinator':
                self.assertEqual(set(payload),{'context','reports'});self.assertEqual(set(payload['reports']),set(b.SPECIALISTS))
            else:self.assertEqual(set(payload),{'context','observations'})
        self.assertEqual(e.rollback(self.folder,f['baseline_fingerprint'])['selected'],f['baseline_fingerprint'])
        with self.assertRaises(ValueError):forge.projection(self.folder,'01/coach')

    def test_invalid_proposal_consumes_one_attempt_without_repair_or_trials(self):
        f,backend,state=self.execute('invalid')
        self.assertEqual(state['counts'],{'coach':1,'agent':16});self.assertEqual(state['selected'],f['baseline_fingerprint'])
        self.assertEqual(state['cycles'][0]['decision'],'rejected')
        self.assertIn('fake',read_json(self.folder/'attempts/0017.json')['raw_content'])
        with self.assertRaises(ValueError):e.execute(self.folder,backend,approval=fingerprint(f))

    def test_stop_before_dispatch_and_exhaustion(self):
        e.prepare(self.folder,simulated=True,cycles=1);_,f,state=e.load(self.folder);backend=MockBackend(f)
        with self.assertRaises(ValueError):e.execute(self.folder,backend,approval='wrong')
        t=Transport(backend,self.folder,f,state);state['counts']['agent']=f['policy']['max_agent_attempts']
        with self.assertRaisesRegex(Stop,'budget exhausted'):t.call('agent','logs',[],{},None)
        e.exclusive(self.folder/'STOP');result=e.execute(self.folder,backend,approval=fingerprint(f))
        self.assertEqual(result['status'],'stopped');self.assertEqual(len(backend.calls),0)

    def test_missing_usage_records_interruption_without_next_call(self):
        _,backend,state=self.execute('missing_usage')
        self.assertEqual(len(backend.calls),1);self.assertEqual(state['unknown_usage_attempts'],1)
        self.assertEqual(state['cycles'][0]['decision'],'stopped')

    def test_holdout_binding_once_and_never_changes_selection(self):
        f,backend,state=self.execute()
        with self.assertRaises(ValueError):e.evaluate_holdout(self.folder,backend,approval='wrong')
        binding=e.holdout_binding(f,state)
        summary=e.evaluate_holdout(self.folder,backend,approval=binding)
        self.assertEqual(summary['planned'],16)
        self.assertEqual(e.load(self.folder)[2]['selected'],state['selected'])
        with self.assertRaises(FileExistsError):e.evaluate_holdout(self.folder,backend,approval=binding)

    def test_attempt_seal_detects_output_tampering(self):
        self.execute('invalid')
        attempt=self.folder/'attempts/0017.json';value=read_json(attempt);value['raw_content']='altered';e.write(attempt,value)
        with self.assertRaisesRegex(ValueError,'Attempt hash'):e.load(self.folder)


if __name__=='__main__': unittest.main()
