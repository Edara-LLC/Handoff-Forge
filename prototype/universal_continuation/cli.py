"""Bind the next freeze to an existing sealed parent and carry forward measured feedback."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))

from prototype import experiment as shared
from prototype.incident import engine as helpers
from prototype.incident_reference import cli as progress_cli, persistence, telemetry as reference_telemetry
from prototype.telemetry import cli as combined
from prototype.universal import engine as original, evaluation, experience

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/universal-coach-live-20261211'
RECEIPT = REVIEW/'CONTINUATION_OFFLINE_RECEIPT.json'
PILOT = shared.ROOT/'runs/prototype/incident-universal-coach-pilot-20261211'
PILOT_FINGERPRINT = 'ad17f413c9777193dc9e4da01e5f105a2d64aab338f99fc3e48b515a53bcf49e'


def origin():
    directory,frozen,state = original.runtime.load(PILOT)
    shared.require(shared.fingerprint(frozen)==PILOT_FINGERPRINT and not frozen['simulated']
                   and state['status'] in ('completed','stopped'),'Continuation requires the sealed genuine pilot')
    shared.require(not (directory/'holdout.lock').exists(),'The original holdout must remain untouched')
    histories = []
    for entry in state['cycles']:
        file = directory/'cycles'/f"{entry['cycle']:02d}"/'coach-experience.json'
        row = shared.read_json(file)
        if row['attempt_id']:
            shared.require(row['evidence_origin']=='genuine_execution' and row['policy']==experience.POLICY
                           and row['experiment_fingerprint']==PILOT_FINGERPRINT,'Unexpected seed proposal')
            histories.append(row)
    protocol = original.runtime.protocol_at(directory,frozen,state,state['selected'])
    source = {'experiment':directory.name,'fingerprint':PILOT_FINGERPRINT,
              'state_sha256':shared.sha(directory/'state.json'),'seal_sha256':shared.sha(directory/'state-seal.json'),
              'selected':state['selected'],'lineage':state['lineage'],'status':state['status'],
              'holdout_commitment':frozen['holdout_fingerprint'],'seed_fingerprint':shared.fingerprint(histories)}
    return source,protocol,histories


def checked_origin():
    source,protocol,rows = origin()
    shared.require(shared.read_json(PACKAGE/'origin.json')==source,'Continuation origin differs from the bound pilot')
    return source,protocol,rows


def historical():
    return checked_origin()[2]


def initial_protocol():
    return checked_origin()[1]


def sources():
    return {**original.sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p)
               for p in sorted(PACKAGE.iterdir()) if p.is_file() and p.suffix in {'.py','.json'}}}


def test_receipt():
    proof = shared.read_json(RECEIPT)
    shared.require(proof['result']=='passed' and proof['source_fingerprint']==shared.fingerprint(sources())
        and proof['prior_test_receipt_sha256']==original.test_receipt()
        and proof['smoke_log_sha256']==shared.sha(REVIEW/'CONTINUATION_SMOKE.log'),
        'Continuation offline receipt or upstream sources changed')
    return shared.sha(RECEIPT)


engine = helpers.isolated(original,'prototype.universal._continuation_engine')
engine.adapter.b.initial_protocol = initial_protocol
engine.adapter.memory = SimpleNamespace(POLICY=experience.POLICY,historical=historical,record=experience.record)
engine.adapter.SEED,engine.adapter.POLICY = PACKAGE/'seed.json',PACKAGE/'policy.json'
engine.adapter.sources,engine.adapter.test_receipt = sources,test_receipt
engine.runtime.POLICY,engine.runtime.sources = engine.adapter.POLICY,sources


def preflight(path):
    report = engine.adapter.preflight(path)
    directory,frozen,_ = engine.runtime.load(path)
    source,protocol,rows = checked_origin()
    shared.require(not (directory/persistence.PROGRESS).exists() and frozen['baseline']==protocol
                   and frozen['baseline_fingerprint']==source['selected'] and frozen['quality']==evaluation.QUALITY
                   and frozen['holdout_fingerprint']==source['holdout_commitment']
                   and report['seed_records']==len(rows),'Continuation parent, rules or seed changed')
    return {**report,'continuation_origin':source,'dual_awareness_policy':evaluation.NEW_POLICY}


engine.runtime.preflight = preflight
telemetry = helpers.isolated(reference_telemetry,'prototype.incident_reference._universal_continuation_telemetry')
telemetry.engine,telemetry.experience = engine,experience
commands = helpers.isolated(combined,'prototype.telemetry._universal_continuation_cli')
commands.experiment,commands.outbox = engine,telemetry.outbox
commands.sources,commands.TEST_RECEIPT = sources,RECEIPT


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0]=='progress':
        return progress_cli.main(args)
    return commands.main(args)


if __name__=='__main__':
    raise SystemExit(main())
