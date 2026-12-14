"""Run the original paired controller with recoverable output failures and sealed feedback."""
from contextvars import ContextVar
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from handoffforge.tracing import utc_now
from prototype import benchmark as b, experiment as original
from prototype.experience.experiment import sources as earlier_sources
from . import coach, memory
from .execution import OutputFailure, Transport, investigate

REVISION = Path(__file__).resolve().parent
SEED = REVISION/'historical-experience.json'
POLICY = REVISION/'policy.json'
RECEIPT = original.ROOT/'review/fault-tolerance-20261209/OFFLINE_TEST_RECEIPT.json'
CONTEXT = ContextVar('resilient_cycle_experience')
spec = spec_from_file_location('prototype._resilient_runtime', original.__file__)
runtime = module_from_spec(spec)
spec.loader.exec_module(runtime)
_load = runtime.load
_preflight = runtime.preflight
_execute = runtime.execute
_run_cycle = runtime.run_cycle


class CoachHooks:
    COACH = coach.COACH

    def __getattr__(self, name):
        return getattr(b,name)

    def curate(self, observations, instructions):
        records, previous, frozen = CONTEXT.get()
        return coach.curate(observations,instructions,records,previous,frozen)

    def compile_edit(self, value, packet, raw):
        records, _, _ = CONTEXT.get()
        return coach.compile_edit(value,packet,raw,records)


def sources():
    paths = [p for p in REVISION.rglob('*.py') if '__pycache__' not in p.parts] + [SEED,POLICY,original.POLICY]
    for test_dir in ('tests','autonomy/tests'):
        paths.extend((original.ROOT/test_dir).glob('*.py'))
    return {**earlier_sources(), **{p.relative_to(original.ROOT).as_posix():original.sha(p) for p in sorted(paths)}}


def checked_seed():
    saved = original.read_json(SEED)
    original.require(saved == memory.historical(), 'Genuine historical experience does not match the sealed runs')
    return saved


def test_receipt():
    report = original.read_json(RECEIPT)
    original.require(report['result']=='passed' and report['source_fingerprint']==original.fingerprint(sources())
                     and report['passed']>0 and report['failures']==report['errors']==0
                     and set(report['logs'])=={name+'-tests.log' for name in ('base','autonomy','prototype','experience','resilient')},
                     'Offline test receipt is missing, failing or from different source')
    for name,digest in report['logs'].items():
        path = (RECEIPT.parent/name).resolve()
        original.require(path.parent == RECEIPT.parent and original.sha(path)==digest, 'Offline test log hash changed')
    return original.sha(RECEIPT)


def prepare(path, *, simulated=False, cycles=None):
    checked_seed()
    directory = runtime.folder(path)
    config = original.read_json(original.POLICY)
    revision = original.read_json(POLICY)
    original.require(simulated or cycles is None,'Live cycle count is frozen')
    cycles = revision['cycles'] if cycles is None else cycles
    original.require(type(cycles) is int and 1<=cycles<=10,'Cycle limit out of range')
    dev, selection, holdout = [b.generate(split) for split in ('development','selection','holdout')]
    policy = {**config['bounds'], **original.limits(cycles,len(dev),len(selection)), 'seconds':revision['seconds']}
    policy['max_reserved_tokens'] = policy['total']*(policy['max_request_bytes']+policy['max_output_tokens']+1024)
    original.require(config['settings']['max_tokens']==policy['max_output_tokens'],'Provider output limit mismatch')
    holdout_plan = b.schedule(holdout,config['schedule_seed']+999)
    parent = b.initial_protocol()
    freeze = {'version':memory.POLICY, 'experiment':directory.name, 'simulated':simulated,
              'model':config['model'], 'settings':config['settings'], 'policy':policy, 'policy_sha256':original.sha(POLICY),
              'sources':sources(), 'test_receipt_sha256':None if simulated else test_receipt(),
              'generator_seeds':b.SEEDS, 'development':dev, 'selection':selection,
              'holdout_fingerprint':original.fingerprint(holdout), 'holdout_investigations':len(holdout_plan),
              'selection_schedules':[b.schedule(selection,config['schedule_seed']+cycle) for cycle in range(1,cycles+1)],
              'holdout_schedule':holdout_plan, 'baseline':parent, 'baseline_fingerprint':original.fingerprint(parent),
              'quality':b.QUALITY, 'regressions':list(b.REGRESSIONS), 'coach_instruction':coach.COACH, 'coach_schema':b.COACH_SCHEMA}
    directory.mkdir(parents=True,exist_ok=False)
    original.write(directory/'holdout-private.json',holdout)
    original.write(directory/'frozen-private.json',freeze)
    original.write(directory/'manifest.json',{'fingerprint':original.fingerprint(freeze),'created_at':utc_now(),
                   'holdout_commitment':freeze['holdout_fingerprint'],'holdout_file_sha256':original.sha(directory/'holdout-private.json')})
    original.save_state(directory,original.new_state(freeze))
    return directory


def load(path):
    directory,frozen,state = _load(path)
    original.require(frozen['version']==memory.POLICY,'Use the fault-tolerant frozen experiment')
    checked_seed()
    if not frozen['simulated']:
        original.require(frozen['test_receipt_sha256']==test_receipt(),'Frozen test receipt changed')
    return directory,frozen,state


def preflight(path):
    report = _preflight(path)
    directory = runtime.folder(path)
    state = original.state_at(directory)
    original.require(report['status']=='prepared' and report['unstarted'] and not report['holdout_opened']
                     and not state['attempts'] and not any(state['counts'].values()) and not state['cycles']
                     and not state['reserved_tokens'] and not state['reported_tokens'] and not state['unknown_usage_attempts']
                     and not any((directory/name).exists() for name in ('STOP','authorization.json','attempts','cycles','rollback.lock','final-holdout')),
                     'Prepared run is spent, stopped or has an unexpected execution artifact')
    manifest = original.read_json(directory/'manifest.json')
    frozen = original.read_json(directory/'frozen-private.json')
    original.require(state['lineage']==[frozen['baseline_fingerprint']] and state['selected']==frozen['baseline_fingerprint']
                     and manifest['holdout_commitment']==frozen['holdout_fingerprint']
                     and original.fingerprint(original.read_json(directory/'holdout-private.json'))==frozen['holdout_fingerprint'],
                     'Initial lineage or holdout commitment changed')
    policy = report['policy']
    return {**report,'source_fingerprint':original.fingerprint(frozen['sources']),
            'test_receipt_sha256':frozen['test_receipt_sha256'],'holdout_commitment':manifest['holdout_commitment'],
            'seed_records':len(original.read_json(SEED)),'operational_selection':'V1','prototype_parent':state['selected'],
            'max_requested_output_tokens':policy['total']*policy['max_output_tokens'],
            'max_serialized_request_bytes':policy['total']*policy['max_request_bytes'],
            'max_evaluator_attempts':0,'transport_retries':0}


def prior_experience(transport):
    rows = original.read_json(SEED)
    previous = None
    for entry in transport.state['cycles']:
        cycle_dir = transport.directory/'cycles'/f"{entry['cycle']:02d}"
        original.require(original.sha(cycle_dir/'cycle.json')==entry['sha256'],'Prior cycle seal changed')
        cycle = original.read_json(cycle_dir/'cycle.json')
        path = cycle_dir/'coach-experience.json'
        original.require(original.sha(path)==cycle['artifact_hashes'][path.name],'Prior experience seal changed')
        previous = original.read_json(path)
        rows.append(previous)
    return rows,previous


def run_cycle(transport, frozen, number, parent, cycle_dir):
    rows,previous = prior_experience(transport)
    token = CONTEXT.set((rows,previous,frozen))
    try:
        record,caught = _run_cycle(transport,frozen,number,parent,cycle_dir)
    finally:
        CONTEXT.reset(token)
    index = record.get('coach_attempt')
    attempt = transport.state['attempts'][index-1] if index and index<=len(transport.state['attempts']) else None
    if isinstance(caught,OutputFailure):
        original.require(attempt is not None and attempt['kind']=='coach' and record['candidate'] is None,
                         'Unexpected recoverable failure outside coach dispatch')
        record.update(decision='rejected',reasons=['Proposal rejected: '+caught.code])
        caught = None
    if caught is None:
        try:
            transport.checkpoint()
            original.require(frozen['sources']==sources() and original.sha(POLICY)==frozen['policy_sha256'],
                             'Source or policy changed during cycle')
            manifest = original.read_json(transport.directory/'manifest.json')
            original.require(manifest['fingerprint']==original.fingerprint(frozen)
                             and manifest['holdout_commitment']==frozen['holdout_fingerprint']
                             and original.sha(transport.directory/'holdout-private.json')==manifest['holdout_file_sha256'],
                             'Experiment or holdout commitment changed during cycle')
        except BaseException as error:
            caught = error
            record.update(decision='stopped',selected=record['parent'],reasons=[type(error).__name__+': '+str(error)])
    experience = memory.record(transport.directory,frozen,attempt,record,memory.POLICY)
    path = cycle_dir/'coach-experience.json'
    original.write(path,experience)
    record['artifact_hashes'][path.name] = original.sha(path)
    original.write(cycle_dir/'cycle.json',record)
    return record,caught


def execute(path, backend, *, approval):
    preflight(path)
    return _execute(path,backend,approval=approval)


runtime.VERSION = memory.POLICY
runtime.POLICY = POLICY
runtime.b = CoachHooks()
runtime.Transport = Transport
runtime.sources = sources
runtime.prepare = prepare
runtime.load = load
runtime.preflight = preflight
runtime.investigate = investigate
runtime.run_cycle = run_cycle
runtime.execute = execute
