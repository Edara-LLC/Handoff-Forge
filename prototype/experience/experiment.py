"""Reuse the frozen controller in an isolated module with coach-only hooks."""
from contextvars import ContextVar
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from prototype import benchmark as benchmark_v1, experiment as original
from . import coach, memory

REVISION = Path(__file__).resolve().parent
SEED = REVISION/'historical-experience.json'
CONTEXT = ContextVar('sealed_cycle_experience')

# The original module retains its original globals and source catalogue. The loader
# executes the same source in a separate namespace, so even comparisons share the
# precise implementation without editing the directory scanned by its old freeze.
spec = spec_from_file_location('prototype._experience_runtime', Path(original.__file__))
runtime = module_from_spec(spec)
spec.loader.exec_module(runtime)
original_cycle = runtime.run_cycle
original_load = runtime.load
original_prepare = runtime.prepare


class CoachHooks:
    COACH = coach.COACH

    def __getattr__(self,name):
        return getattr(benchmark_v1,name)

    def curate(self,observations,instructions):
        records, simulated = CONTEXT.get()
        return coach.curate(observations,instructions,records,include_synthetic=simulated)

    def compile_edit(self,value,packet,raw):
        records, _ = CONTEXT.get()
        return coach.compile_edit(value,packet,raw,records)


def sources():
    revisions = [p for p in REVISION.rglob('*.py') if '__pycache__' not in p.parts] + [SEED]
    return {**original.sources(), **{p.relative_to(original.ROOT).as_posix():original.sha(p) for p in sorted(revisions)}}


def checked_seed():
    saved = original.read_json(SEED)
    original.require(saved == memory.historical(), 'Frozen historical experiences no longer match their originals')
    return saved


def prepare(path, *, simulated=False, cycles=None):
    checked_seed()
    return original_prepare(path,simulated=simulated,cycles=cycles)


def load(path):
    data = original_load(path)
    original.require(data[1]['version'] == memory.POLICY, 'Use the experience-aware frozen experiment')
    checked_seed()
    return data


def prior_experience(transport):
    rows = original.read_json(SEED)
    for entry in transport.state['cycles']:
        cycle_dir = transport.directory/'cycles'/f"{entry['cycle']:02d}"
        record = original.read_json(cycle_dir/'cycle.json')
        original.require(original.sha(cycle_dir/'cycle.json') == entry['sha256'], 'Prior cycle seal changed')
        digest = record['artifact_hashes'].get('coach-experience.json')
        if digest:
            path = cycle_dir/'coach-experience.json'
            original.require(original.sha(path) == digest, 'Prior coach experience changed')
            rows.append(original.read_json(path))
    return rows


def run_cycle(transport,f,number,parent,cycle_dir):
    token = CONTEXT.set((prior_experience(transport),f['simulated']))
    try:
        record, error = original_cycle(transport,f,number,parent,cycle_dir)
    finally:
        CONTEXT.reset(token)
    attempt_index = record.get('coach_attempt')
    if attempt_index and attempt_index <= len(transport.state['attempts']):
        item = transport.state['attempts'][attempt_index-1]
        experience = memory.record(transport.directory,f,item,record,memory.POLICY)
        path = cycle_dir/'coach-experience.json'
        original.write(path,experience)
        record['artifact_hashes'][path.name] = original.sha(path)
        original.write(cycle_dir/'cycle.json',record)
    return record,error


runtime.VERSION = memory.POLICY
runtime.b = CoachHooks()
runtime.sources = sources
runtime.prepare = prepare
runtime.load = load
runtime.run_cycle = run_cycle
