"""Run one replay-bound coach attempt using the existing sealed controller and outbox."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))

from prototype import experiment as shared
from prototype.experience.memory import record as inherited_record
from prototype.incident import engine as helpers
from prototype.incident_reference import cli as progress_cli, interface, persistence, telemetry as reference_telemetry
from prototype.telemetry import cli as combined
from prototype.universal import adapters, engine as original, evaluation, experience
from prototype.universal_continuation import cli as prior
from . import context

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/coach-context-20261211'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
ORIGIN = shared.ROOT/'runs/prototype/incident-universal-coach-continuation-20261211'
ORIGIN_FINGERPRINT = 'c1184a86192e637a9d5f7e940800c8ff55b08c92e472a51f6c0d0ff701f463e6'
VERSION = 'universal-coach-scoped-replay-1'
TASK = adapters.Incident
PHASE_B = shared.limits(1,0,4)
PHASE_B = {**PHASE_B,'max_coach_attempts':0,'total':64}


def archive():
    directory,frozen,state,_ = prior.commands.load_plan(ORIGIN)
    shared.require(state['status']=='completed' and not frozen['simulated'] and
                   shared.fingerprint(frozen)==ORIGIN_FINGERPRINT and not (directory/'holdout.lock').exists(),
                   'Unexpected sealed development archive')
    protocol = prior.engine.runtime.protocol_at(directory,frozen,state,state['selected'])
    history = prior.historical()
    eligible = []
    for entry in state['cycles']:
        folder = directory/'cycles'/f"{entry['cycle']:02d}"
        row = shared.read_json(folder/'coach-experience.json')
        if row['attempt_id']:
            shared.require(row['evidence_origin']=='genuine_execution' and row['policy']==experience.POLICY
                           and row['experiment_fingerprint']==ORIGIN_FINGERPRINT,'History is outside the sealed proposal trail')
            history.append(row)
        development = experience.rows_at(folder,'development')
        if (evaluation.structural(development,frozen['development'])['passed'] and
                all(r['protocol']==state['selected'] for r in development)):
            eligible.append((entry['cycle'],development))
    shared.require(bool(eligible),'No structurally sound development replay under the selected parent')
    cycle,development = eligible[-1]
    for row in development:
        for transfer in row['transfers']:
            attempt = shared.read_json(directory/state['attempts'][transfer['attempt']-1]['file'])
            shared.require(attempt['status']=='returned' and not attempt['simulated'] and
                attempt['role']==transfer['role'] and attempt['cycle']==cycle and attempt['payload']==transfer['payload'] and
                attempt['value']==transfer['raw_output'] and
                attempt['request']['messages'][0]['content']==protocol[transfer['role']],
                'Recorded development transfer is not a sealed, genuine dispatch under this parent')
    packet = context.packet(TASK,development,protocol,history,frozen)
    proof = {'run':directory.name,'experiment_fingerprint':ORIGIN_FINGERPRINT,
             'state_sha256':shared.sha(directory/'state.json'),'state_seal_sha256':shared.sha(directory/'state-seal.json'),
             'development_cycle':cycle,'development_replays':len(development),
             'historical_records':len(history),'selected':state['selected'],
             'packet_sha256':shared.fingerprint(packet),'history_sha256':shared.fingerprint(history),
             'holdout_commitment':frozen['holdout_fingerprint'],'selection_commitment':shared.fingerprint(frozen['selection'])}
    return proof,protocol,history,packet,frozen


def checked_archive():
    loaded = archive()
    shared.require(shared.read_json(PACKAGE/'origin.json')==loaded[0],'Replay origin changed')
    return loaded


def historical():
    return checked_archive()[2]


def initial_protocol():
    return checked_archive()[1]


def sources():
    paths = [*PACKAGE.rglob('*.py'),*PACKAGE.glob('*.json')]
    return {**prior.sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p) for p in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['result']=='passed' and receipt['passed']>0 and receipt['errors']==receipt['failures']==0
        and receipt['source_fingerprint']==shared.fingerprint(sources())
        and receipt['prior_test_receipt_sha256']==prior.test_receipt(),'Replay pilot offline receipt changed')
    for name,value in receipt['logs'].items():
        shared.require(shared.sha(REVIEW/name)==value,'Replay offline test log changed')
    return shared.sha(RECEIPT)


def phase_a_comparison(rows,planned):
    shared.require(not rows and not planned,'Coach-only freeze cannot execute a comparison')
    return {'passed':False,'recorded':0,'planned':0,'reasons':['Coach-only stage. Paired comparison requires separate approval.']}


def measurements(directory,cycle,folder):
    return 'not_run',None,None


def record(directory,frozen,attempt,cycle,policy):
    if not attempt:
        return {'attempt_id':None,'admission':'not_attempted','selection':cycle['decision'],'evaluation':'not_run'}
    row = inherited_record(directory,frozen,attempt,cycle,policy)
    saved = shared.read_json(directory/attempt['file'])
    value = saved.get('value')
    if isinstance(value,dict):
        target = value.get('target_example_ref')
        target = saved['payload']['allowed_targets'].get(target) if isinstance(target,str) else None
        steps = value.get('amendment')
        row['role'] = target['role'] if target else None
        if isinstance(steps,dict) and all(isinstance(steps.get(k),str) for k in ('decision_step','report_step')):
            row['append'] = ' '.join(steps[k] for k in ('decision_step','report_step')).strip()
        row['mechanism'] = value.get('mechanism')
    row['evaluation'] = 'not_run'
    return row


memory = SimpleNamespace(POLICY=VERSION,historical=historical,record=record,measurements=measurements)
engine = helpers.isolated(original,'prototype.universal._scoped_coach_replay')
engine.adapter.b = SimpleNamespace(
    generate=lambda split: interface.generate('holdout') if split=='holdout' else [],
    schedule=interface.schedule,SEEDS=interface.SEEDS,initial_protocol=initial_protocol,
    compare=phase_a_comparison,QUALITY=evaluation.QUALITY,REGRESSIONS=evaluation.REGRESSIONS)
engine.adapter.coach,engine.adapter.memory = context,memory
engine.adapter.SEED,engine.adapter.POLICY = PACKAGE/'seed.json',PACKAGE/'policy.json'
engine.adapter.sources,engine.adapter.test_receipt = sources,test_receipt
runtime = engine.runtime
runtime.VERSION,runtime.POLICY,runtime.sources = VERSION,engine.adapter.POLICY,sources


class ReplayHooks(engine.adapter.CoachHooks):
    COACH = context.COACH

    def curate(self,observations,instructions):
        source,parent,_,packet,_ = checked_archive()
        _,_,frozen = engine.adapter.CONTEXT.get()
        shared.require(not observations and instructions==parent and source==frozen['quality']['replay_origin']
            and frozen['coach_schema']==context.schema(TASK,packet),'Exact recorded development or wire schema changed')
        return packet

    def compile_edit(self,value,packet,raw):
        records,_,_ = engine.adapter.CONTEXT.get()
        return context.compile_edit(TASK,value,packet,raw,records)


def prepare(path,*,simulated=False):
    proof,_,_,packet,_ = checked_archive()
    engine.adapter.b.COACH_SCHEMA = context.schema(TASK,packet)
    engine.adapter.b.QUALITY = {**evaluation.QUALITY,'replay_origin':proof,'separate_pairing_limits':PHASE_B}
    return engine.adapter.prepare(path,simulated=simulated)


def preflight(path):
    report = engine.adapter.preflight(path)
    directory,frozen,_ = runtime.load(path)
    proof,protocol,rows,packet,_ = checked_archive()
    shared.require(not (directory/persistence.PROGRESS).exists() and not frozen['development'] and not frozen['selection']
        and frozen['baseline']==protocol and frozen['holdout_fingerprint']==proof['holdout_commitment']
        and frozen['quality']=={**evaluation.QUALITY,'replay_origin':proof,'separate_pairing_limits':PHASE_B}
        and frozen['coach_schema']==context.schema(TASK,packet) and frozen['coach_instruction']==context.COACH
        and frozen['policy']['total']==frozen['policy']['max_coach_attempts']==1 and
        frozen['policy']['max_agent_attempts']==0 and report['seed_records']==len(rows),
        'Coach-only scope or recorded evidence mismatch')
    return {**report,'replay_origin':proof,'eligible_targets':list(packet['allowed_targets']),
            'coach_request_bytes':context.request_size(TASK,packet,frozen),'agent_attempts_allowed':0,
            'later_paired_stage_limits':PHASE_B}


def cycle(transport,frozen,number,parent,folder):
    result,failure = engine.adapter.run_cycle(transport,frozen,number,parent,folder)
    if failure is None and (result['candidate'] or result['reasons']==['Proposal rejected: '+context.ABSTAIN]):
        path = folder/'coach-experience.json'
        trail = shared.read_json(path)
        result['decision'] = 'proposal_admitted' if result['candidate'] else 'abstained'
        if not result['candidate']:
            result['reasons'] = [context.ABSTAIN]
            trail.update(admission='abstained',admission_reason=None)
        trail['selection'] = result['decision']
        shared.write(path,trail)
        result['artifact_hashes'][path.name] = shared.sha(path)
        shared.write(folder/'cycle.json',result)
    return result,failure


runtime.b,runtime.prepare,runtime.preflight,runtime.run_cycle = ReplayHooks(),prepare,preflight,cycle
telemetry = helpers.isolated(reference_telemetry,'prototype.incident_reference._scoped_coach_telemetry')
telemetry.engine,telemetry.experience = engine,memory
commands = helpers.isolated(combined,'prototype.telemetry._scoped_coach_cli')
commands.experiment,commands.outbox = engine,telemetry.outbox
commands.sources,commands.TEST_RECEIPT = sources,RECEIPT


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0]=='progress':
        return progress_cli.main(args)
    return commands.main(args)


if __name__=='__main__':
    raise SystemExit(main())
