"""Freeze three exact coach requests built from sealed development attempts."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coach_correction.coach import Rejection
from prototype.incident.engine import isolated
from prototype.reliability_coach_ab import design as replay, provider, run
from prototype.reliability_fault_recovery import design as fault, run as prior
from prototype.telemetry.outbox import SCOPE
from prototype.telemetry.projection import check_payload
from . import interface

PACKAGE = Path(__file__).resolve().parent
NAME = 'reliability-coach-edits-diagnostic-20261213'
REVIEW = shared.ROOT/'review'/NAME
EXPERIMENT = shared.ROOT_RUNS/NAME
SOURCE = '888aaf0ac15f51d2546c8cdae6f9f9d98c2a2c266ba64659ce9ad1056e92ff61'
CYCLES = (1,3,7)
SETTINGS = {**provider.SETTINGS,'max_tokens':2048,'max_cost_usd':'0.10'}
design = isolated(replay,'prototype.reliability_coach_ab._edit_design')
design.EXPERIMENT,design.REVIEW,design.RECEIPT = EXPERIMENT,REVIEW,REVIEW/'OFFLINE_TEST_RECEIPT.json'


def sources():
    return {**fault.sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p)
                                 for p in sorted(PACKAGE.rglob('*.py'))}}


def source_run():
    folder,frozen,state = prior.engine.runtime.load(fault.RECURSIVE)
    shared.require(shared.fingerprint(frozen)==SOURCE and state['status']=='completed'
                   and state['counts']=={'agent':288,'coach':10} and len(state['cycles'])==10
                   and state['lineage']==[frozen['baseline_fingerprint']]
                   and not (folder/'holdout.lock').exists(), 'The sealed source experiment changed')
    return folder,frozen,state


def archive():
    folder,frozen,state = source_run()
    parent = frozen['baseline']
    inputs,history = {},[]
    for ref in state['cycles']:
        cycle = ref['cycle']
        path = folder/'cycles'/f'{cycle:02d}'
        event = shared.read_json(path/'cycle.json')
        attempt_ref = state['attempts'][event['coach_attempt']-1]
        attempt = shared.read_json(folder/attempt_ref['file'])
        saved = attempt['payload']
        wire = attempt['provider']['wire_request']
        shared.require(attempt['kind']=='coach' and not attempt['simulated'] and attempt['cycle']==cycle
                       and json.loads(wire['messages'][1]['content'])==saved
                       and event['parent']==frozen['baseline_fingerprint']
                       and len(saved['experience'])==len(history) and all(key.startswith('development-')
                                                                         for key in saved['investigations']),
                       'An archived development coach attempt no longer matches')
        if cycle in CYCLES:
            packet = interface.coach_packet(saved,parent,history)
            packet['instruction_scope'] = ('The instructions field contains role contracts. '
                                           'Editable instructions are listed by agent in their current order.')
            messages = [{'role':'system','content':interface.COACH},
                        {'role':'user','content':json.dumps(packet,ensure_ascii=False)}]
            check_payload({'records':[{'messages':messages}]})
            inputs[str(cycle)] = {'messages':messages,'source_attempt_id':attempt_ref['attempt_id'],
                                  'source_attempt_sha256':attempt_ref['sha256'],
                                  'prior_history_sha256':shared.fingerprint(history)}
        memory = shared.read_json(path/'coach-experience.json')
        shared.require(memory['attempt_id']==attempt_ref['attempt_id'],'Archived feedback identity changed')
        history.append(memory)
    return inputs,history,{'fingerprint':SOURCE,'state_sha256':shared.sha(folder/'state.json'),
                           'protocol_fingerprint':frozen['baseline_fingerprint']}


def configuration():
    inputs,_,origin = archive()
    schedule = [{'index':index,'source_cycle':cycle,'arm':'A'} for index,cycle in enumerate(CYCLES,1)]
    output = SETTINGS['max_tokens']
    frozen = {'version':'reliability-coach-edit-1','experiment':design.EXPERIMENT.name,'origin':origin,
              'arms':{'A':provider.ARMS['A']},'settings':SETTINGS,'schema':interface.SCHEMA,'inputs':inputs,
              'arm_a_startup_evidence':fault.verified_smoke(),'schedule':schedule,'simulated':False,
              'sources':sources(),'test_receipt_sha256':design.test_receipt(),
              'policy':{'max_coach_attempts':3,'max_agent_attempts':0,'max_evaluator_attempts':0,
                        'max_request_bytes':SETTINGS['max_request_bytes'],'max_output_tokens':output,'seconds':600,
                        'max_spend_usd':SETTINGS['max_cost_usd'],
                        'max_reserved_tokens':3*(SETTINGS['max_request_bytes']+output+openrouter.CHAT_TEMPLATE_ALLOWANCE)},
              'scope':{'retries':0,'holdout_attempts':0,'paired_comparisons':0,'selection':False},
              'telemetry':{'destination':SCOPE,'schedule':'after_local_seal','max_conversations':3,'max_calls':3,'max_spans':6}}
    quotes = []
    for slot in schedule:
        body = replay.request_for(frozen,slot)
        shared.require(len(body)<=SETTINGS['max_request_bytes'],'Archived request exceeds the frozen byte limit')
        cost = provider.reservation(provider.ARMS['A'],len(body),output)
        quotes.append({'wire_sha256':sha256(body).hexdigest(),'request_bytes':len(body),'reserved_usd':format(cost,'f')})
    total = sum(Decimal(row['reserved_usd']) for row in quotes)
    shared.require(total<=Decimal(SETTINGS['max_cost_usd']),'Full diagnostic reservation exceeds cap')
    return {**frozen,'quotes':quotes,'maximum_total_reservation_usd':format(total,'f'),
            'catalog_receipt_sha256':shared.sha(replay.CATALOG)}


def assess(value, packet, raw, history):
    role,reference,diff = None,None,None
    try:
        decision,example = interface.resolve(value,packet,raw)
        role,reference = example['role'],example['id']
        _,frozen,_ = source_run()
        parent = frozen['baseline']
        candidate = interface.compile_edit(decision,example,packet,parent,history)
        diff = interface.difference(parent,candidate,role)
    except Rejection as error:
        admission = {'status':'abstained' if error.code=='abstained' else 'rejected','code':error.code,'reason':str(error)}
    else:
        admission = {'status':'admitted_untested'}
    return {'role':role,'references':[reference] if reference else None,'correct_target_in_packet':role is not None,
            'evidence_reference_consistency':reference is not None,'admission':admission,'version_diff':diff}


def replay_outbox(project):
    outbox = run.isolated_outbox(project)
    deliver = outbox.deliver

    def publish(directory, destination, max_calls, max_conversations, seals):
        for name in ('receipts','transport-receipts'):
            (directory/'telemetry'/name).mkdir(parents=True,exist_ok=True)
        return deliver(directory,destination,max_calls,max_conversations,seals)

    outbox.deliver = publish
    return outbox


design.sources,design.configuration,design.archive = sources,configuration,archive
runner = isolated(run,'prototype.reliability_coach_ab._edit_run')
runner.design,runner.assess,runner.isolated_outbox = design,assess,replay_outbox
prepare,preflight,execute = design.prepare,design.preflight,runner.execute
