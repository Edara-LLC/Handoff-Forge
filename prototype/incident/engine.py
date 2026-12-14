"""Bind task hooks to an isolated instance of the existing resilient controller."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from prototype import experiment as shared
from prototype.resilient import execution, experiment as resilient
from . import coach, experience, task

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/incident-exploration-20261209'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
SUITES = ('base','autonomy','prototype','experience','resilient','telemetry','incident')


def isolated(module, name):
    spec = spec_from_file_location(name,module.__file__)
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter


def sources():
    files = [*PACKAGE.rglob('*.py'), *PACKAGE.glob('*.json'), *task.DEVELOPMENT.glob('*.json'),
             *shared.ROOT.glob('prompts/*.txt'), shared.ROOT/'configs/baseline.json',
             *(shared.ROOT/'prototype/telemetry').rglob('*.py')]
    return {**resilient.sources(), **{p.relative_to(shared.ROOT).as_posix():shared.sha(p) for p in sorted(files)}}


def test_receipt():
    report = shared.read_json(RECEIPT)
    shared.require(report['result']=='passed' and report['passed']>0
                   and report['failures']==report['errors']==0
                   and report['source_fingerprint']==shared.fingerprint(sources())
                   and set(report['logs'])=={name+'-tests.log' for name in SUITES},'Offline receipt changed')
    for name,digest in report['logs'].items():
        shared.require(shared.sha(REVIEW/name)==digest,'Offline test log changed')
    return shared.sha(RECEIPT)


adapter = isolated(resilient,'prototype.resilient._incident_runtime')
investigator = isolated(execution,'prototype.resilient._incident_execution')
investigator.b = task
# Catch the same recoverable error type in the controller and the task loop.
investigator.OutputFailure = execution.OutputFailure
adapter.b = task
adapter.coach = coach
adapter.memory = experience
adapter.SEED = PACKAGE/'seed.json'
adapter.POLICY = PACKAGE/'policy.json'
adapter.sources = sources
adapter.test_receipt = test_receipt
task.COACH_SCHEMA = coach.SCHEMA
runtime = adapter.runtime
runtime.VERSION = experience.POLICY
runtime.POLICY = adapter.POLICY
runtime.b.COACH = coach.COACH
runtime.sources = sources
runtime.investigate = investigator.investigate


def run_cycle(transport,frozen,number,parent,folder):
    history,_ = adapter.prior_experience(transport)
    record, failure = adapter.run_cycle(transport,frozen,number,parent,folder)
    path = folder/'coach-experience.json'
    row = shared.read_json(path)
    row['lexical_similarity_advisory'] = coach.similarity(history,record['parent'],row['role'],row['append'])
    if failure is None and record['reasons']==['Proposal rejected: '+coach.ABSTAIN]:
        row['selection'] = 'abstained'
        record.update(decision='abstained',reasons=[coach.ABSTAIN])
    shared.write(path,row)
    record['artifact_hashes'][path.name] = shared.sha(path)
    shared.write(folder/'cycle.json',record)
    return record,failure


runtime.run_cycle = run_cycle
