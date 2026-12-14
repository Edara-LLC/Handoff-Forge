"""Bounded recursive experiment over deterministic communication metrics."""
import copy
import json
import time
from pathlib import Path

from autonomy.controller import Transport, Stop, save_state, write, sha
from handoffforge.backends import CoreWeaveBackend
from handoffforge.evidence import read_json
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT as ROOT
from handoffforge.tracing import utc_now, json_safe
from . import benchmark as b

VERSION = 'structured-handoff-1'
ROOT_RUNS = ROOT/'runs/prototype'
POLICY = ROOT/'prototype/policy.json'
DEPENDENCIES = ('autonomy/controller.py','autonomy/evaluation.py','semantic_optimizer_v34.py',
                'runs/milestone5/proposer-v34-20261203/selection.json')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def folder(path):
    path=Path(path).resolve(); base=ROOT_RUNS.resolve()
    require(path.parent==base, 'Use a direct child of the isolated runs/prototype directory')
    return path


def sources():
    paths=list((ROOT/'prototype').glob('*.py'))+list((ROOT/'prototype/tests').glob('*.py'))
    paths += list((ROOT/'src/handoffforge').glob('*.py'))+[ROOT/name for name in DEPENDENCIES]
    return {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(paths)}


def limits(cycles, dev_count, selection_count):
    investigations=cycles*(dev_count+4*selection_count)
    return {'cycles':cycles,'investigations':investigations,'max_coach_attempts':cycles,'max_agent_attempts':4*investigations,
            'total':cycles+4*investigations}


def prepare(path, *, simulated=False, cycles=None):
    directory=folder(path)
    config=read_json(POLICY)
    require(simulated or cycles is None,'Live cycle count is frozen in policy.json')
    cycles=config['cycles'] if cycles is None else cycles
    require(type(cycles) is int and 1<=cycles<=5, 'Cycle limit out of range')
    dev=b.generate('development'); selection=b.generate('selection'); holdout=b.generate('holdout')
    policy={**config['bounds'], **limits(cycles,len(dev),len(selection))}
    policy['max_reserved_tokens']=policy['total']*(policy['max_request_bytes']+policy['max_output_tokens']+1024)
    holdout_plan=b.schedule(holdout,config['schedule_seed']+999)
    parent=b.initial_protocol()
    f={'version':VERSION,'experiment':directory.name,'simulated':simulated,'model':config['model'],'settings':config['settings'],
       'policy':policy,'policy_sha256':sha(POLICY),'sources':sources(),'generator_seeds':b.SEEDS,
       'development':dev,'selection':selection,'holdout_fingerprint':fingerprint(holdout),'holdout_investigations':len(holdout_plan),
       'selection_schedules':[b.schedule(selection,config['schedule_seed']+cycle) for cycle in range(1,cycles+1)],
       'holdout_schedule':holdout_plan,'baseline':parent,'baseline_fingerprint':fingerprint(parent),
       'quality':b.QUALITY,'regressions':list(b.REGRESSIONS),'coach_instruction':b.COACH,'coach_schema':b.COACH_SCHEMA}
    require(config['settings']['max_tokens']==policy['max_output_tokens'],'Provider output limit mismatch')
    directory.mkdir(parents=True, exist_ok=False)
    write(directory/'holdout-private.json',holdout)
    write(directory/'frozen-private.json',f)
    write(directory/'manifest.json',{'fingerprint':fingerprint(f),'created_at':utc_now(),'holdout_commitment':f['holdout_fingerprint'],
                                     'holdout_file_sha256':sha(directory/'holdout-private.json')})
    save_state(directory,new_state(f))
    return directory


def new_state(f):
    return {'status':'prepared','simulated':f['simulated'],'lineage':[f['baseline_fingerprint']],
            'selected':f['baseline_fingerprint'],'cycles':[],'rollbacks':[],
            'counts':{'agent':0,'coach':0},'attempts':[],'reserved_tokens':0,'reported_tokens':0,'unknown_usage_attempts':0}


def state_at(directory):
    state=read_json(directory/'state.json')
    require(fingerprint(state)==read_json(directory/'state-seal.json')['fingerprint'],'State seal mismatch')
    for index, record in enumerate(state['attempts'],1):
        path=directory/'attempts'/f'{index:04d}.json'
        require(record['file']==f'attempts/{index:04d}.json' and sha(path)==record['sha256'],'Attempt hash mismatch')
    return state


def load(path):
    directory=folder(path); manifest=read_json(directory/'manifest.json'); f=read_json(directory/'frozen-private.json')
    require(fingerprint(f)==manifest['fingerprint'] and f['experiment']==directory.name,'Frozen experiment mismatch')
    require(sha(directory/'holdout-private.json')==manifest['holdout_file_sha256'],'Holdout file mismatch')
    require(f['sources']==sources() and f['policy_sha256']==sha(POLICY),'Frozen source or policy changed')
    require(read_json(ROOT/DEPENDENCIES[-1])['selected']=='V1','Operational selection is not V1')
    state=state_at(directory)
    for cycle in state['cycles']:
        path=directory/'cycles'/f"{cycle['cycle']:02d}"/'cycle.json'
        require(sha(path)==cycle['sha256'],'Cycle history changed')
        recorded=read_json(path)
        for name,digest in recorded['artifact_hashes'].items():
            artifact=(path.parent/name).resolve()
            require(artifact.is_relative_to(path.parent.resolve()) and sha(artifact)==digest,'Cycle artifact changed')
    require(state['lineage'][0]==f['baseline_fingerprint'] and state['selected'] in state['lineage'],'Lineage mismatch')
    return directory,f,state


def preflight(path):
    directory,f,state=load(path)
    return {'fingerprint':fingerprint(f),'status':state['status'],'unstarted':not (directory/'run.lock').exists(),
            'simulated':f['simulated'],'counts':state['counts'],'policy':f['policy'],'model':f['model'],
            'endpoint':f['settings']['base_url']+'/chat/completions','holdout_opened':(directory/'holdout.lock').exists()}


def protocol_at(directory, f, state, selected):
    if selected==f['baseline_fingerprint']:
        return f['baseline']
    for cycle in state['cycles']:
        record=read_json(directory/'cycles'/f"{cycle['cycle']:02d}"/'cycle.json')
        if record['decision']=='selected' and record['candidate']==selected:
            protocol=read_json(directory/'cycles'/f"{cycle['cycle']:02d}"/'candidate.json')['instructions']
            require(fingerprint(protocol)==selected,'Selected protocol hash mismatch')
            return protocol
    raise ValueError('Missing selected protocol')


def exclusive(path):
    with path.open('x',encoding='utf-8') as stream:
        stream.write(utc_now()+'\n')


def transport_call(transport, kind, role, system, payload, schema):
    messages=[{'role':'system','content':system},{'role':'user','content':json.dumps(payload,ensure_ascii=False)}]
    reply=transport.call(kind,role,messages,payload,schema)
    transport.checkpoint()
    return reply


def investigate(transport, case, protocol, path, slot):
    path.parent.mkdir(parents=True, exist_ok=True)
    run={'run_id':path.parent.parent.name+'-'+path.stem,'case':case['id'],**slot,'protocol':fingerprint(protocol),
         'status':'running','transfers':[],'attempt_start':len(transport.state['attempts'])+1,'started_at':utc_now()}
    write(path,run)
    reports={}; started=time.monotonic()
    try:
        for role in b.ROLES:
            payload={'context':case['context'],**({'reports':reports} if role=='coordinator' else {'observations':case['channels'][role]})}
            entry={'role':role,'attempt':len(transport.state['attempts'])+1,'payload':copy.deepcopy(payload),
                   'dispatched_at':utc_now(),'status':'started'}
            run['transfers'].append(entry);write(path,run)
            result=transport_call(transport,'agent',role,protocol[role],payload,b.response_schema(role)).value
            entry['output']=json_safe(result)
            b.validate_report(role,result)
            entry.update(status='completed',completed_at=utc_now());write(path,run)
            if role!='coordinator': reports[role]=result
        run['metrics']=b.assess(case,reports,result)
        run['status']='completed'
    except ValueError as error:
        run.update(status='failed',reason=str(error))
    except BaseException as error:
        run.update(status='interrupted',reason=type(error).__name__+': '+str(error))
        raise
    finally:
        attempts=transport.state['attempts'][run['attempt_start']-1:]
        saved=[read_json(transport.directory/a['file']) for a in attempts]
        totals=[a.get('token_usage',{}).get('total_tokens') for a in saved]
        latencies=[a.get('provider',{}).get('seconds') for a in saved]
        run.update(attempt_end=len(transport.state['attempts']),tokens=sum(totals) if totals and None not in totals else None,
                   seconds=sum(latencies) if latencies and None not in latencies else None,
                   wall_seconds=time.monotonic()-started,ended_at=utc_now())
        write(path,run)
    return run


def run_cycle(transport, f, number, parent, cycle_dir):
    cycle_dir.mkdir(parents=True,exist_ok=False)
    transport.cycle=number
    planned=f['selection_schedules'][number-1]; write(cycle_dir/'schedule.json',planned)
    record={'cycle':number,'parent':fingerprint(parent),'decision':'rejected','candidate':None,'selected':fingerprint(parent),
            'primary_selection_schedule_size':len(planned),'started_at':utc_now()}
    rows=[]; caught=None
    try:
        observations=[investigate(transport,case,parent,cycle_dir/'development'/f"{case['id']}.json",{'arm':'development'}) for case in f['development']]
        packet=b.curate([r for r in observations if r['status']=='completed'],parent)
        write(cycle_dir/'coach-packet.json',packet)
        if not packet['examples']:
            record.update(decision='skipped',reasons=['No completed development boundary failures to curate'])
        else:
            coach_index=len(transport.state['attempts'])+1
            record['coach_attempt']=coach_index
            reply=transport_call(transport,'coach','prototype_coach',f['coach_instruction'],packet,f['coach_schema'])
            try:
                candidate=b.compile_edit(reply.value,packet,reply.attempt.get('raw_content'))
            except (ValueError,TypeError) as error:
                record['reasons']=['Proposal rejected: '+str(error)]
            else:
                child=fingerprint(candidate)
                record['candidate']=child
                write(cycle_dir/'candidate.json',{'parent':record['parent'],'fingerprint':child,'instructions':candidate,
                      'proposal_attempt':coach_index})
                cases={case['id']:case for case in f['selection']}
                for index,slot in enumerate(planned,1):
                    rows.append(investigate(transport,cases[slot['case']],parent if slot['arm']=='parent' else candidate,
                                            cycle_dir/'comparison'/f'{index:02d}.json',slot))
                result=b.compare(rows,planned);write(cycle_dir/'comparison.json',result)
                transport.checkpoint()
                require(f['sources']==sources() and sha(POLICY)==f['policy_sha256'],'Source or policy changed during cycle')
                if result['passed']:
                    record.update(decision='selected',selected=child,reasons=['All frozen selection gates passed'])
                else:
                    record['reasons']=result['reasons']
    except BaseException as error:
        caught=error
        record.update(decision='stopped',reasons=[type(error).__name__+': '+str(error)])
        comparisons=cycle_dir/'comparison'
        rows=[read_json(p) for p in sorted(comparisons.glob('*.json'))]
        write(cycle_dir/'comparison.json',b.compare(rows,planned))
    record['ended_at']=utc_now()
    record['artifact_hashes']={p.relative_to(cycle_dir).as_posix():sha(p) for p in cycle_dir.rglob('*') if p.is_file()}
    write(cycle_dir/'cycle.json',record)
    return record,caught


def check_backend(backend, f):
    require((not backend.is_model)==f['simulated'] and backend.model==f['model'] and backend.configuration==f['settings'],
            'Backend differs from frozen execution mode or settings')
    require(f['simulated'] or isinstance(backend,CoreWeaveBackend),'Live mode requires configured CoreWeave backend')


def execute(path, backend, *, approval):
    directory,f,state=load(path)
    require(approval==fingerprint(f),'Whole-run approval must match the exact frozen fingerprint')
    require(state['status']=='prepared' and not state['attempts'],'Experiment is not unused')
    check_backend(backend,f)
    exclusive(directory/'run.lock')
    write(directory/'authorization.json',{'fingerprint':approval,'scope':'prototype development and selection','policy':f['policy'],
          'simulated':f['simulated'],'recorded_at':utc_now()})
    state.update(status='running',started_at=utc_now());save_state(directory,state)
    transport=Transport(backend,directory,f,state)
    try:
        for number in range(1,f['policy']['cycles']+1):
            transport.checkpoint()
            parent=protocol_at(directory,f,state,state['selected']); cycle_dir=directory/'cycles'/f'{number:02d}'
            record,caught=run_cycle(transport,f,number,parent,cycle_dir)
            state['cycles'].append({'cycle':number,'sha256':sha(cycle_dir/'cycle.json'),'decision':record['decision'],
                                    'parent':record['parent'],'selected':record['selected']})
            if record['decision']=='selected':
                state['selected']=record['selected'];state['lineage'].append(record['selected'])
            transport.persist()
            if caught: raise caught
        state['status']='completed'
    except BaseException as error:
        state.update(status='stopped',stop_reason=type(error).__name__+': '+str(error))
    state['ended_at']=utc_now();transport.persist()
    return state


def rollback(path, target):
    directory,f,state=load(path)
    require(state['status'] in {'completed','stopped'} and target in state['lineage'][:state['lineage'].index(state['selected'])],
           'Rollback requires a terminal run and a prior selected ancestor')
    exclusive(directory/'rollback.lock')
    state['rollbacks'].append({'from':state['selected'],'to':target,'recorded_at':utc_now()})
    state['selected']=target;save_state(directory,state)
    return state


def holdout_binding(f,state):
    return fingerprint({'experiment':fingerprint(f),'holdout':f['holdout_fingerprint'],'selected':state['selected'],'scope':'final comparison only'})


def evaluate_holdout(path, backend, *, approval):
    directory,f,main=load(path)
    require(main['status']=='completed' and main['selected']!=f['baseline_fingerprint'],'Holdout requires a completed run and a selected descendant')
    require(approval==holdout_binding(f,main),'Missing exact separate holdout authorization')
    check_backend(backend,f)
    exclusive(directory/'holdout.lock')
    holdout=read_json(directory/'holdout-private.json');require(fingerprint(holdout)==f['holdout_fingerprint'],'Holdout identity changed')
    out=directory/'final-holdout';out.mkdir(exist_ok=False)
    plan=f['holdout_schedule'];cases={case['id']:case for case in holdout}
    candidate=protocol_at(directory,f,main,main['selected'])
    policy={**f['policy'],'max_agent_attempts':4*len(plan),'max_coach_attempts':0}
    policy['max_reserved_tokens']=policy['max_agent_attempts']*(policy['max_request_bytes']+policy['max_output_tokens']+1024)
    state=new_state(f);state.update(status='running',selected=main['selected'],lineage=list(main['lineage']))
    write(out/'authorization.json',{'binding':approval,'selected':main['selected'],'policy':policy,'recorded_at':utc_now()})
    transport=Transport(backend,out,{**f,'policy':policy},state);transport.persist();rows=[]
    try:
        for index,slot in enumerate(plan,1):
            rows.append(investigate(transport,cases[slot['case']],f['baseline'] if slot['arm']=='parent' else candidate,out/'comparison'/f'{index:02d}.json',slot))
        transport.checkpoint();state['status']='completed'
    except BaseException as error:
        state.update(status='stopped',stop_reason=type(error).__name__+': '+str(error))
    result=b.compare(rows,plan);write(out/'result.json',result)
    state['ended_at']=utc_now();transport.persist()
    return result
