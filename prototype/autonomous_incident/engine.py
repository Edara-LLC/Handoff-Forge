"""Freeze ten cycles and reuse the audited universal selection controller."""
from pathlib import Path
from types import SimpleNamespace

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coordinator_schema import assessment, design as assignment
from prototype.incident import engine as helpers
from prototype.incident_reference import interface, persistence
from prototype.openrouter_incident import engine as prior, spend
from prototype.universal import engine as original, evaluation, experience
from . import coach, investigation

PACKAGE = Path(__file__).resolve().parent
POLICY = PACKAGE/'policy.json'
REVIEW = shared.ROOT/'review/autonomous-incident-20261212'
EXPERIMENT = shared.ROOT_RUNS/'incident-autonomous-assessment-ten-cycle-ready-20261212'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
SEED = REVIEW/'SEED_PRIVATE.json'
PRIOR_FINGERPRINT = '7220bdfb20c64102398d0363892ea1fed3de5e4a4c87e865222d798410cd6bba'
MANUAL_FINGERPRINT = 'b6ea6067db386f011ee83dfed806b5b36c0ab3ed0d75e2bd196216f7bfddb222'
TASK = coach.Incident

engine = helpers.isolated(original,'prototype.universal._assessment_autonomous_engine')
adapter,runtime = engine.adapter,engine.runtime
budget = helpers.isolated(spend,'prototype.openrouter_incident._assessment_autonomous_spend')
quote_original = budget.quote


def quote(body,settings,ledger,cap):
    try:
        return quote_original(body,settings,ledger,cap)
    except ValueError as exc:
        raise ValueError(str(exc).replace('$1 budget',f'${cap} budget')) from None


budget.quote = quote
check_backend = prior.check_backend


def archived():
    directory = prior.EXPERIMENT
    previous = shared.read_json(directory/'frozen-private.json')
    manifest = shared.read_json(directory/'manifest.json')
    state = shared.state_at(directory)
    seed = shared.read_json(prior.SEED)
    shared.require(shared.fingerprint(previous)==manifest['fingerprint']==PRIOR_FINGERPRINT
                   and not previous['simulated'] and state['status']=='completed' and len(state['cycles'])==5
                   and shared.fingerprint(seed)==previous['history_sha256'], 'Prior incident run or seed changed')
    for row in state['cycles']:
        folder = directory/'cycles'/f"{row['cycle']:02d}"
        cycle_path, memory_path = folder/'cycle.json',folder/'coach-experience.json'
        cycle = shared.read_json(cycle_path)
        shared.require(shared.sha(cycle_path)==row['sha256']
                       and shared.sha(memory_path)==cycle['artifact_hashes'][memory_path.name], 'Previous cycle memory seal changed')
        memory = shared.read_json(memory_path)
        if memory['attempt_id']:
            ref = state['attempts'][cycle['coach_attempt']-1]
            shared.require(memory['attempt_id']==ref['attempt_id'] and memory['attempt_sha256']==ref['sha256']
                           and memory['evidence_origin']=='genuine_execution' and memory['policy']==TASK.POLICY,
                           'Previous coach memory did not originate in the sealed live attempt')
            seed.append(memory)
    return previous,manifest,state,seed


def historical():
    return archived()[3]


def manual_baseline(previous,state):
    directory,config,manifest = assignment.load(assignment.EXPERIMENT)
    manual_state = shared.state_at(directory)
    results = shared.read_json(directory/'results.json')
    shared.require(manifest['fingerprint']==MANUAL_FINGERPRINT and manual_state['status']=='completed'
                   and manual_state['results_sha256']==shared.sha(directory/'results.json')
                   and manual_state['counts']=={'agent':24,'coach':0}, 'The manual schema comparison is not a sealed source')
    for row in results['trials']:
        if row['arm']!='B':
            continue
        attempt = shared.read_json(directory/row['attempt_file'])
        wire,schema,_ = assignment.request_for(config,row)
        shared.require(attempt['provider']['wire_request']==wire and attempt['role']=='coordinator'
                       and assessment.FIELD in schema['properties'] and attempt['status']=='returned',
                       'The archived Phase 2 extended schema does not match the executed request')
    parent = shared.protocol_at(prior.EXPERIMENT,previous,state,state['selected'])
    baseline = {**parent,'coordinator':config['prompt']}
    return baseline,{'origin':'manual_research_baseline','phase2_fingerprint':MANUAL_FINGERPRINT,
                     'phase2_state_sha256':shared.sha(directory/'state.json'),'phase2_results_sha256':manual_state['results_sha256'],
                     'previous_research_parent':state['selected'],'coordinator_prompt_sha256':shared.fingerprint(config['prompt']),
                     'coordinator_schema_sha256':shared.fingerprint({k:assignment.case_schema(v['wire_request'],'B')
                                                                      for k,v in config['inputs'].items()})}


def sources():
    paths = [*PACKAGE.rglob('*.py'),POLICY]
    return {**prior.sources(),**assignment.sources(),
            **{path.relative_to(shared.ROOT).as_posix():shared.sha(path) for path in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['source_fingerprint']==shared.fingerprint(sources()) and receipt['passed']>0
                   and receipt['failures']==receipt['errors']==receipt['skips']==0,'Autonomous offline test receipt changed')
    for name,digest in receipt['logs'].items():
        path = (RECEIPT.parent/name).resolve()
        shared.require(path.parent==RECEIPT.parent and shared.sha(path)==digest,'Offline test log changed')
    return shared.sha(RECEIPT)


def record(directory,frozen,attempt,cycle,policy):
    result = experience.record(directory,frozen,attempt,cycle,policy)
    if not attempt:
        return result
    saved = shared.read_json(directory/attempt['file'])
    value = (saved.get('value') or {}).get('decision')
    if not isinstance(value,dict):
        return result
    if value.get('action')=='abstain':
        if result['admission']=='abstained':
            result['abstention_reason'] = value['reason']
        return result
    packet = saved['payload']
    ref = value.get('target_example_ref')
    target = packet['allowed_targets'].get(ref) if isinstance(ref,str) else None
    steps = value.get('amendment')
    text = steps.get('decision_step','')+' '+steps.get('report_step','') if isinstance(steps,dict) and all(
        isinstance(steps.get(key),str) for key in ('decision_step','report_step')) else None
    if target:
        role = target['role']
        result.update(role=role,append=text,target_example_ref=ref,
                      parent_role_instruction=shared.fingerprint(packet['instructions'][role]),
                      supporting_development_evidence=[x for x in packet['examples'] if x['id']==target['development_example_ref']])
    result.update(weakness=value.get('observed_failure'),**{key:value.get(key) for key in ('hypothesis','mechanism','risk',
                   'difference','prior_attempt_ref','communication_effect','task_effect')})
    return result


class Hooks(engine.DualCoachHooks):
    COACH = coach.COACH

    def curate(self,observations,instructions):
        folder = engine.FOLDER.get()
        history,_,frozen = adapter.CONTEXT.get()
        readiness = evaluation.structural(experience.rows_at(folder,'development'),frozen['development'])
        shared.write(folder/'qualification.json',readiness)
        shared.write(folder/'performance-readiness.json',interface.qualify(observations))
        if not readiness['passed']:
            return {'examples':[],'structural_readiness':'failed'}
        return coach.context.packet(TASK,observations,instructions,history,frozen)

    def compile_edit(self,value,packet,raw):
        history,_,_ = adapter.CONTEXT.get()
        return coach.compile_edit(TASK,value,packet,raw,history)


dispatch_original = runtime.transport_call
cycle_original = runtime.run_cycle


def dispatch(transport,kind,role,system,payload,schema):
    if kind!='coach':
        return dispatch_original(transport,kind,role,system,payload,schema)
    reply = transport.call(kind,role,coach.messages(system,payload),payload,coach.schema(TASK,payload))
    transport.checkpoint()
    return reply


def assessments(rows):
    selected = [(row,entry) for row in rows for entry in row['transfers'] if 'assessment_structure' in entry]
    checks = [entry['assessment_structure'] for _,entry in selected]
    return {'trials':len(checks),'complete_trials':sum(check['status']=='complete' for check in checks),
            'delivered_records':sum(check['expected_records'] for check in checks),
            'unique_valid_records':sum(len(check['exactly_once_valid_refs']) for check in checks),
            'semantics':'pending_human_review' if checks else 'unavailable',
            'trials_by_case':[{'case':row['case'],'run_id':row['run_id'],'attempt':entry['attempt'],
                              'structure':entry['assessment_structure']} for row,entry in selected]}


def cycle(transport,frozen,number,parent,folder):
    result,failure = cycle_original(transport,frozen,number,parent,folder)
    trials = experience.rows_at(folder,'comparison')
    quality = {'development':assessments(experience.rows_at(folder,'development')),
               **{arm:assessments([row for row in trials if row['arm']==arm]) for arm in ('parent','candidate')}}
    path = folder/'assessment-quality.json'
    shared.write(path,quality)
    result['artifact_hashes'][path.name] = shared.sha(path)
    shared.write(folder/'cycle.json',result)
    return result,failure


def frozen_for(directory):
    previous,manifest,state,seed = archived()
    baseline,manual = manual_baseline(previous,state)
    settings = shared.read_json(POLICY)
    shared.require(shared.read_json(SEED)==seed and len(seed)==12 and not settings['holdout_execution'],
                   'Autonomous seed or holdout boundary changed')
    dev,selection = previous['development'],previous['selection']
    limits = shared.limits(settings['cycles'],len(dev),len(selection))
    shared.require(limits=={'cycles':10,'investigations':220,'max_coach_attempts':10,'max_agent_attempts':880,'total':890}
                   and previous['quality']==evaluation.QUALITY and previous['regressions']==list(evaluation.REGRESSIONS),
                   'Frozen trial counts or selection criteria changed')
    policy = {**previous['policy'],**limits,'seconds':settings['deadline_seconds'],'max_spend_usd':settings['max_spend_usd'],
              'max_reserved_tokens':limits['total']*(previous['policy']['max_request_bytes']+previous['policy']['max_output_tokens']+1024)}
    schedule_seed = shared.read_json(shared.POLICY)['schedule_seed']
    schedules = [interface.schedule(selection,schedule_seed+n) for n in range(1,11)]
    shared.require(all(len(schedule)==16 and len({(r['case'],r['arm'],r['repetition']) for r in schedule})==16
                       for schedule in schedules),'Each candidate needs sixteen matched comparison trials')
    return {**previous,'experiment':directory.name,'settings':{**previous['settings'],'max_cost_usd':settings['max_spend_usd']},
            'policy':policy,'policy_sha256':shared.sha(POLICY),'sources':sources(),'test_receipt_sha256':test_receipt(),
            'baseline':baseline,'baseline_fingerprint':shared.fingerprint(baseline),'manual_baseline':manual,
            'selection_schedules':schedules,'coach_instruction':coach.COACH,'coach_schema':coach.schema(TASK,{'allowed_targets':{}}),
            'dynamic_coach_schema':'disjoint proposal and abstention decision objects with a live, role-bound target enum',
            'history_sha256':shared.fingerprint(seed),'protected_holdout_commitment':manifest['holdout_commitment'],
            'holdout_schedule':[],'holdout_investigations':0,'holdout_fingerprint':shared.fingerprint([])}


def prepare(path):
    directory = shared.folder(path)
    shared.require(directory.name.startswith('incident-autonomous-assessment-ten-cycle-'),'Use a new autonomous incident directory')
    frozen = frozen_for(directory)
    directory.mkdir(parents=True,exist_ok=False)
    # The unchanged loader expects this local seal. This placeholder contains no holdout cases.
    placeholder = directory/'holdout-private.json'
    shared.write(placeholder,[])
    shared.write(directory/'frozen-private.json',frozen)
    shared.write(directory/'manifest.json',{'fingerprint':shared.fingerprint(frozen),'created_at':utc_now(),
                 'holdout_commitment':frozen['holdout_fingerprint'],'holdout_file_sha256':shared.sha(placeholder),
                 'protected_holdout_commitment':frozen['protected_holdout_commitment']})
    shared.save_state(directory,{**shared.new_state(frozen),'openrouter_spend':spend.initial()})
    return directory


def preflight(path):
    report = adapter.preflight(path)
    directory,frozen,state = runtime.load(path)
    shared.require(frozen==frozen_for(directory) and state['openrouter_spend']==spend.initial()
                   and not (directory/persistence.PROGRESS).exists() and frozen['holdout_schedule']==[],
                   'Autonomous freeze, unused budget, or holdout scope changed')
    return {**report,'development_cases_per_cycle':6,'comparison_investigations_per_cycle':16,
            'holdout_execution':False,'protected_holdout_commitment':frozen['protected_holdout_commitment'],
            'manual_baseline':frozen['manual_baseline'],'history_sha256':frozen['history_sha256'],
            'spend_cap_usd':frozen['policy']['max_spend_usd'],'routing':frozen['settings']['routing']}


def no_holdout(*args,**kwargs):
    raise ValueError('Holdout execution is outside this experiment')


adapter.sources,adapter.test_receipt,adapter.POLICY,adapter.SEED = sources,test_receipt,POLICY,SEED
adapter.memory = SimpleNamespace(POLICY=TASK.POLICY,historical=historical,record=record,measurements=experience.measurements)
runtime.sources,runtime.POLICY,runtime.b = sources,POLICY,Hooks()
runtime.Transport,runtime.transport_call,runtime.investigate,runtime.run_cycle = budget.Transport,dispatch,investigation.investigate,cycle
runtime.prepare,runtime.preflight,runtime.check_backend,runtime.evaluate_holdout = prepare,preflight,check_backend,no_holdout
