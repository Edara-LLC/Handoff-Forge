"""Run the unmodified resilient controller with separately journaled post-run telemetry."""
import argparse
from contextlib import contextmanager
import importlib.metadata
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from handoffforge.environment import load_env
from handoffforge.live_cycle import make_backend
from handoffforge.tracing import utc_now
from prototype import experiment as original
from prototype.resilient import experiment
from . import outbox

PACKAGE = Path(__file__).resolve().parent
TEST_RECEIPT = ROOT/'review/forge-complete-20261209/OFFLINE_TEST_RECEIPT.json'
PLAN = 'telemetry-plan.json'
AUTH = 'telemetry/authorization.json'


def sources():
    files = sorted(p for p in PACKAGE.rglob('*.py') if '__pycache__' not in p.parts)
    return {p.relative_to(ROOT).as_posix():original.sha(p) for p in files}


def checked_test_receipt():
    receipt = original.read_json(TEST_RECEIPT)
    original.require(receipt['passed']>0 and receipt['failures']==receipt['errors']==0 and
                     receipt['source_fingerprint']==original.fingerprint(sources()),
                     'Automatic telemetry test receipt does not match current source')
    for name,digest in receipt['logs'].items():
        path = (TEST_RECEIPT.parent/name).resolve()
        original.require(path.parent==TEST_RECEIPT.parent and original.sha(path)==digest,'Offline test log changed')
    return original.sha(TEST_RECEIPT)


def combined_plan(directory,frozen,mode):
    original.require(mode in {'agent_lens','local_only'},'Invalid telemetry mode')
    policy = frozen['policy']
    body = {'schema':'resilient-automatic-agent-lens-1','experiment':directory.name,
            'inference_fingerprint':original.fingerprint(frozen),'inference_policy':policy,
            'model':frozen['model'],'inference_endpoint':frozen['settings']['base_url']+'/chat/completions',
            'initial_parent':frozen['baseline_fingerprint'],'source_hashes':sources(),
            'test_receipt_sha256':checked_test_receipt(),
            'telemetry':{'mode':mode,'schedule':'after_terminal_experiment_seal',
                         'destination':outbox.SCOPE if mode=='agent_lens' else None,
                         'sdk_version':importlib.metadata.version('coreweave') if mode=='agent_lens' else None,
                         'max_conversations':policy['investigations']+policy['max_coach_attempts'] if mode=='agent_lens' else 0,
                         'max_calls':policy['total'] if mode=='agent_lens' else 0,
                         'max_spans':2*policy['total'] if mode=='agent_lens' else 0,
                         'new_inference_calls_for_telemetry':0}}
    return {**body,'fingerprint':original.fingerprint(body)}


def prepare(path,mode):
    checked_test_receipt()
    if mode=='agent_lens':
        importlib.metadata.version('coreweave')
    directory = experiment.runtime.prepare(path)
    _,frozen,_ = experiment.runtime.load(directory)
    plan = combined_plan(directory,frozen,mode)
    original.write(directory/PLAN,plan)
    return plan


def load_plan(path):
    directory,frozen,state = experiment.runtime.load(path)
    plan = original.read_json(directory/PLAN)
    original.require(not frozen['simulated'] and plan==combined_plan(directory,frozen,plan['telemetry']['mode']),
                     'Combined inference and telemetry freeze changed')
    return directory,frozen,state,plan


@contextmanager
def execution_lock(directory):
    """One process owns inference or delivery. Closing the descriptor releases the lock."""
    file = directory/'telemetry/process.lock'
    file.parent.mkdir(parents=True,exist_ok=True)
    with file.open('a+b') as stream:
        if stream.tell()==0:
            stream.write(b'\0')
            stream.flush()
        stream.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def finish(directory,plan,state):
    scope = plan['telemetry']
    seals = {name:original.sha(directory/name) for name in ('state.json','state-seal.json')}
    try:
        if scope['mode']=='local_only':
            result = {'mode':'local_only','conversations':0,'states':{},'new_inference_calls_for_telemetry':0}
            original.write(directory/'telemetry/summary.json',result)
        else:
            result = outbox.deliver(directory,scope['destination'],scope['max_calls'],scope['max_conversations'],seals)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError) as error:
        key = os.getenv('WANDB_API_KEY')
        detail = (str(error).replace(key,'[REDACTED]') if key else str(error))[:300]
        result = {'mode':scope['mode'],'status':'failed','error':detail,'new_inference_calls_for_telemetry':0}
        original.write(directory/'telemetry/summary.json',result)
    return {'experiment_status':state['status'],'experiment_counts':state['counts'],'selected':state['selected'],
            'lineage':state['lineage'],'experiment_stop_reason':state.get('stop_reason'),'telemetry':result}


def run(path,approval,backend):
    directory,_,_,plan = load_plan(path)
    original.require(approval==plan['fingerprint'],'Exact combined experiment approval required')
    with execution_lock(directory):
        experiment.runtime.preflight(directory)
        auth = directory/AUTH
        original.require(not auth.exists(),'Combined experiment authorization was already used')
        original.write(auth,{'fingerprint':approval,'inference_fingerprint':plan['inference_fingerprint'],
                             'telemetry':plan['telemetry'],'authorized_at':utc_now()})
        state = experiment.runtime.execute(directory,backend,approval=plan['inference_fingerprint'])
        return finish(directory,plan,state)


def recover(path,fingerprint):
    directory,_,_,plan = load_plan(path)
    with execution_lock(directory):
        state = original.state_at(directory)
        auth = original.read_json(directory/AUTH)
        execution = original.read_json(directory/'authorization.json')
        original.require(auth['fingerprint']==plan['fingerprint']==fingerprint and auth['telemetry']==plan['telemetry'] and
                         auth['inference_fingerprint']==execution['fingerprint']==plan['inference_fingerprint'],
                         'Persisted telemetry authorization does not match this run')
        original.require(state['status'] in {'completed','stopped'},'Recovery requires a sealed terminal experiment')
        return finish(directory,plan,state)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command',required=True)
    for name in ('prepare','preflight','run','recover'):
        command = commands.add_parser(name)
        command.add_argument('--experiment',type=Path,required=True)
        if name=='prepare':
            command.add_argument('--mode',choices=('agent_lens','local_only'),default='agent_lens')
        if name in {'run','recover'}:
            command.add_argument('--fingerprint',required=True)
        if name=='run':
            command.add_argument('--approve',required=True,choices=('APPROVE-COMBINED-EXPERIMENT',))
    args = parser.parse_args(argv)
    try:
        if args.command=='prepare':
            result = prepare(args.experiment,args.mode)
        else:
            load_env(ROOT/'.env')
            if args.command=='recover':
                result = recover(args.experiment,args.fingerprint)
            else:
                directory,frozen,_,plan = load_plan(args.experiment)
                backend = make_backend(frozen)
                experiment.runtime.check_backend(backend,frozen)
                if args.command=='preflight':
                    original.require(not (directory/AUTH).exists(),'Combined experiment authorization was already used')
                    result = {'plan':plan,'inference':experiment.runtime.preflight(directory),
                              'new_inference_attempts':0,'telemetry_network_calls':0}
                    if plan['telemetry']['mode']=='agent_lens':
                        outbox.verify_route(plan['telemetry']['destination'])
                else:
                    result = run(directory,args.fingerprint,backend)
        print(json.dumps(result,indent=2))
        return 0
    except (OSError,ValueError,TypeError,RuntimeError,KeyError) as error:
        key = os.getenv('WANDB_API_KEY')
        print(str(error).replace(key,'[REDACTED]') if key else str(error),file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
