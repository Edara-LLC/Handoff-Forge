"""Use the universal coach on a new incident freeze without changing the older engines."""
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

from prototype import experiment as shared
from prototype.incident import coach as previous_coach, engine as helpers
from prototype.incident_reference import engine as previous, interface, investigation, persistence
from prototype.resilient import experiment as resilient
from . import adapters, coach, evaluation, experience

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/universal-coach-20261211'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
SUITES = (*previous.SUITES,'universal')
FOLDER = ContextVar('universal_cycle_folder')
TASK = adapters.Incident


def sources():
    paths = [*PACKAGE.rglob('*.py'),*PACKAGE.glob('*.json')]
    return {**previous.sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p) for p in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['result']=='passed' and receipt['passed']>0 and
                   receipt['failures']==receipt['errors']==0 and
                   receipt['source_fingerprint']==shared.fingerprint(sources()) and
                   set(receipt['logs'])=={name+'-tests.log' for name in SUITES},'Bound offline test receipt changed')
    for name,value in receipt['logs'].items():
        shared.require(shared.sha(REVIEW/name)==value,'Bound offline test log changed')
    return shared.sha(RECEIPT)


adapter = helpers.isolated(resilient,'prototype.resilient._universal')
adapter.b = SimpleNamespace(generate=interface.generate,schedule=interface.schedule,SEEDS=interface.SEEDS,
                            initial_protocol=interface.initial_protocol,compare=evaluation.compare,
                            QUALITY=evaluation.QUALITY,REGRESSIONS=evaluation.REGRESSIONS,
                            COACH_SCHEMA=coach.schema(TASK))
adapter.coach, adapter.memory = coach, experience
adapter.SEED,adapter.POLICY = PACKAGE/'seed.json',PACKAGE/'policy.json'
adapter.sources,adapter.test_receipt = sources,test_receipt
runtime = adapter.runtime


class DualCoachHooks(adapter.CoachHooks):
    COACH = coach.COACH

    def curate(self,observations,instructions):
        folder = FOLDER.get()
        records,_,frozen = adapter.CONTEXT.get()
        rows = experience.rows_at(folder,'development')
        shared.require(frozen['quality']==evaluation.QUALITY,'Structural or paired policy differs from freeze')
        readiness = evaluation.structural(rows,frozen['development'])
        shared.write(folder/'qualification.json',readiness)
        shared.write(folder/'performance-readiness.json',interface.qualify(rows))
        if not readiness['passed']:
            return {'examples':[],'structural_readiness':'failed'}
        return coach.packet(TASK,observations,instructions,records,frozen)

    def compile_edit(self,value,packet,raw):
        records,_,_ = adapter.CONTEXT.get()
        return coach.compile_edit(TASK,value,packet,raw,records)


def run_cycle(transport,frozen,number,parent,folder):
    prior,_ = adapter.prior_experience(transport)
    token = FOLDER.set(folder)
    try:
        record,failure = adapter.run_cycle(transport,frozen,number,parent,folder)
    finally:
        FOLDER.reset(token)
    path = folder/'coach-experience.json'
    row = shared.read_json(path)
    row['lexical_similarity_advisory'] = previous_coach.similarity(prior,record['parent'],row['role'],row['append'])
    readiness_file = folder/'qualification.json'
    if failure is None and readiness_file.is_file():
        readiness = shared.read_json(readiness_file)
        if not readiness['passed']:
            record.update(decision='structural_readiness_failed',reasons=readiness['reasons'])
            row['selection'] = record['decision']
    if failure is None and record['reasons']==['Proposal rejected: '+coach.ABSTAIN]:
        record.update(decision='abstained',reasons=[coach.ABSTAIN])
        row['selection'] = 'abstained'
    shared.write(path,row)
    record['artifact_hashes'][path.name] = shared.sha(path)
    shared.write(folder/'cycle.json',record)
    return record,failure


def preflight(path):
    report = adapter.preflight(path)
    shared.require(not (runtime.folder(path)/persistence.PROGRESS).exists(),'Unexpected progress for an unused experiment')
    _,frozen,_ = runtime.load(path)
    shared.require(frozen['quality']==evaluation.QUALITY and frozen['baseline']==interface.initial_protocol(),
                   'Frozen policy or reference baseline changed')
    return {**report,'dual_awareness_policy':evaluation.NEW_POLICY}


runtime.VERSION = experience.POLICY
runtime.POLICY = adapter.POLICY
runtime.b = DualCoachHooks()
runtime.sources = sources
runtime.Transport = persistence.Transport
runtime.investigate = investigation.investigate
runtime.run_cycle = run_cycle
runtime.preflight = preflight
