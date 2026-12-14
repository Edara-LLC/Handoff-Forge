"""Bind qualification and reference hooks to an isolated resilient controller."""
from contextvars import ContextVar
from pathlib import Path

from prototype import experiment as shared
from prototype.incident import coach as inherited_coach, engine as inherited
from prototype.resilient import experiment as resilient
from . import coach, experience, interface, investigation, persistence

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/incident-reference-20261210'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
SUITES = (*inherited.SUITES,'reference')
CYCLE_FOLDER = ContextVar('reference_cycle_folder')


def sources():
    paths = [*PACKAGE.rglob('*.py'),*PACKAGE.glob('*.json')]
    return {**inherited.sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p) for p in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['result']=='passed' and receipt['passed']>0 and
                   receipt['errors']==receipt['failures']==0 and
                   receipt['source_fingerprint']==shared.fingerprint(sources()) and
                   set(receipt['logs'])=={name+'-tests.log' for name in SUITES},'Reference pilot test receipt changed')
    for name,checksum in receipt['logs'].items():
        shared.require(shared.sha(REVIEW/name)==checksum,'Offline test log changed')
    return shared.sha(RECEIPT)


adapter = inherited.isolated(resilient,'prototype.resilient._incident_reference')
adapter.b,adapter.coach,adapter.memory = interface,coach,experience
adapter.SEED,adapter.POLICY = PACKAGE/'seed.json',PACKAGE/'policy.json'
adapter.sources,adapter.test_receipt = sources,test_receipt
interface.COACH_SCHEMA = coach.SCHEMA
runtime = adapter.runtime


class QualifyingHooks(adapter.CoachHooks):
    COACH = coach.COACH

    def curate(self,observations,instructions):
        folder = CYCLE_FOLDER.get()
        rows = [shared.read_json(path) for path in sorted((folder/'development').glob('*.json'))]
        result = interface.qualify(rows)
        frozen = adapter.CONTEXT.get()[2]
        shared.require(result['thresholds']==frozen['quality']['development_qualification'],
                       'Baseline qualification rules differ from the freeze')
        shared.write(folder/'qualification.json',result)
        if not result['passed']:
            return {'examples':[],'qualification':'failed'}
        return super().curate(observations,instructions)


def run_cycle(transport,frozen,number,parent,folder):
    history,_ = adapter.prior_experience(transport)
    token = CYCLE_FOLDER.set(folder)
    try:
        record,failure = adapter.run_cycle(transport,frozen,number,parent,folder)
    finally:
        CYCLE_FOLDER.reset(token)
    path = folder/'coach-experience.json'
    row = shared.read_json(path)
    row['lexical_similarity_advisory'] = inherited_coach.similarity(
        coach.aliases(history),record['parent'],row['role'],row['append'])
    qualification = folder/'qualification.json'
    if failure is None and qualification.is_file():
        receipt = shared.read_json(qualification)
        if not receipt['passed']:
            row['selection'] = 'qualification_failed'
            record.update(decision='qualification_failed',reasons=receipt['reasons'])
    if failure is None and record['reasons']==['Proposal rejected: '+coach.ABSTAIN]:
        row['selection'] = 'abstained'
        record.update(decision='abstained',reasons=[coach.ABSTAIN])
    shared.write(path,row)
    record['artifact_hashes'][path.name] = shared.sha(path)
    shared.write(folder/'cycle.json',record)
    return record,failure


def preflight(path):
    report = adapter.preflight(path)
    shared.require(not (runtime.folder(path)/persistence.PROGRESS).exists(),'Unexpected progress on an unused experiment')
    return {**report,'qualification':interface.QUALIFICATION,'research_interface':coach.POLICY}


runtime.VERSION = experience.POLICY
runtime.POLICY = adapter.POLICY
runtime.b = QualifyingHooks()
runtime.sources = sources
runtime.Transport = persistence.Transport
runtime.investigate = investigation.investigate
runtime.run_cycle = run_cycle
runtime.preflight = preflight
