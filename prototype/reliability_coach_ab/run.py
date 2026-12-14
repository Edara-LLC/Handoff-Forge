"""Execute the authorized coach replay and verify post-seal Agent Lens traces."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json

from handoffforge import lens_export
from handoffforge.backends import ModelError
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coach_correction.coach import Rejection
from prototype.openrouter.telemetry import inference_event, isolated_outbox
from prototype.openrouter_incident import spend
from prototype.reliability_recursive import coach
from prototype.resilient.execution import OutputFailure
from prototype.telemetry import outbox
from prototype.telemetry.cli import execution_lock
from . import design, provider


def assess(value, packet, raw, history):
    proposal = value if isinstance(value,dict) else {}
    role = proposal.get('role')
    references = proposal.get('evidence_ids')
    available = {entry['id']:entry['role'] for entry in packet['examples']}
    scoped = isinstance(role,str) and role in available.values()
    valid_references = (scoped and isinstance(references,list) and bool(references)
                        and all(isinstance(ref,str) and available.get(ref)==role for ref in references)
                        and len(references)==len(set(references)))
    try:
        coach.compile_edit(value,packet,raw,history)
    except Rejection as exc:
        admission = {'status':'abstained' if exc.code=='abstained' else 'rejected','code':exc.code,'reason':str(exc)}
    except (ValueError,TypeError) as exc:
        admission = {'status':'rejected','code':'invalid_proposal_format','reason':str(exc)}
    else:
        admission = {'status':'admitted_untested'}
    return {'role':role, 'references':references, 'correct_target_in_packet':scoped,
            'evidence_reference_consistency':valid_references, 'admission':admission}


def reasoning_usage(provider_receipt):
    raw = provider_receipt.get('usage') or {}
    details = raw.get('completion_tokens_details') or {}
    return details.get('reasoning_tokens') if isinstance(details,dict) else None


def dispatch(transport, directory, frozen, slot, history):
    body = design.request_for(frozen,slot)
    quote = frozen['quotes'][slot['index']-1]
    shared.require(sha256(body).hexdigest()==quote['wire_sha256'] and len(body)==quote['request_bytes'],
                   'The dispatched request differs from the bound wire bytes')
    wire = json.loads(body)
    packet = json.loads(wire['messages'][1]['content'])
    past = history[:slot['source_cycle']-1]
    shared.require(shared.fingerprint(past)==frozen['inputs'][str(slot['source_cycle'])]['prior_history_sha256'],
                   'Archived admission history does not match')
    try:
        reply = transport.call('coach',design.ROLE,wire['messages'],packet,frozen['schema'])
        decision = assess(reply.value,packet,reply.attempt['raw_content'],past)
    except OutputFailure as exc:
        decision = {'role':None,'references':None,'correct_target_in_packet':False,'evidence_reference_consistency':False,
                    'admission':{'status':'rejected','code':exc.code,'reason':str(exc)}}
    ref = transport.state['attempts'][-1]
    saved = shared.read_json(directory/ref['file'])
    receipt = saved['provider']
    shared.require(receipt['wire_request']==wire and receipt['reserved_cost_usd']==quote['reserved_usd'],
                   'Provider dispatch or reservation differs from the freeze')
    return {**slot,**decision,'attempt_id':ref['attempt_id'],'attempt_file':ref['file'],'proposal':saved.get('value'),
            'token_usage':saved['token_usage'],'reasoning_tokens':reasoning_usage(receipt),
            'latency_seconds':receipt.get('seconds'),'reported_cost_usd':receipt.get('actual_cost_usd')}


def review_draft(frozen, rows):
    cases = {}
    for row in rows:
        key = str(row['source_cycle'])
        case = cases.setdefault(key,{'packet':json.loads(frozen['inputs'][key]['messages'][1]['content']), 'replies':[]})
        case['replies'].append({'review_id':row['attempt_id'],'proposal':row['proposal'],
                                'correct_failure_identification':None,'amendment_actionable':None,'evidence':None})
    for case in cases.values():
        case['replies'].sort(key=lambda row: row['review_id'])
    return {'status':'pending_review','cases':cases,
            'rubric':('For failure identification, assess whether the proposal names the observed change and locates '
                      'the input-to-output boundary where it first occurs. For actionability, assess whether the '
                      'proposed role can apply a specific, reusable procedure with its current inputs and output fields. '
                      'Use supported, partial, unsupported or unclear with a brief evidence note. A missing proposal is '
                      'unscorable. These judgments are separate from the unchanged deterministic admission outcome.')}


def arm_summary(rows):
    latencies = [row['latency_seconds'] for row in rows if row['latency_seconds'] is not None]
    measured_costs = [Decimal(row['reported_cost_usd']) for row in rows if row['reported_cost_usd'] is not None]
    return {'scored_responses':len(rows), 'admission':dict(Counter(row['admission']['status'] for row in rows)),
            'correct_target_count':sum(row['correct_target_in_packet'] for row in rows),
            'consistent_references_count':sum(row['evidence_reference_consistency'] for row in rows),
            'tokens':{key:sum(row['token_usage'][key] or 0 for row in rows)
                      for key in ('input_tokens','output_tokens','total_tokens')},
            'reported_reasoning_tokens':sum(row['reasoning_tokens'] for row in rows if row['reasoning_tokens'] is not None),
            'reasoning_usage_samples':sum(row['reasoning_tokens'] is not None for row in rows),
            'mean_latency_seconds':round(sum(latencies)/len(latencies),6) if latencies else None,
            'reported_cost_usd':format(sum(measured_costs),'f')}


def conversation(directory, slot):
    return f"{directory.name}-cycle-{slot['source_cycle']:02d}-{slot['arm']}"


def project(directory):
    _,frozen,manifest = design.load(directory)
    state = shared.state_at(directory)
    shared.require(state['status'] in ('completed','stopped')
                   and shared.sha(directory/'results.json')==state['results_sha256'], 'Coach results are unsealed')
    by_id = {row['attempt_id']:row for row in shared.read_json(directory/'results.json')['trials']}
    groups, omitted = [], []
    for slot,ref in zip(frozen['schedule'],state['attempts']):
        saved = shared.read_json(directory/ref['file'])
        receipt = saved.get('provider',{})
        arm = frozen['arms'][slot['arm']]
        if (receipt.get('underlying_provider')!=provider.openrouter.PROVIDER or receipt.get('response_model')!=arm['model']
                or not receipt.get('response_id') or receipt.get('actual_cost_usd') is None
                or not receipt.get('started_at') or not receipt.get('ended_at')):
            omitted.append(ref['attempt_id'])
            continue
        wire = json.loads(design.request_for(frozen,slot))
        shared.require(receipt['wire_request']==wire, 'Projected request differs from the original wire body')
        label = conversation(directory,slot)
        digest = shared.fingerprint(wire['messages'][0]['content'])
        settings = {**frozen['settings'],'reasoning':arm['reasoning']}
        event = {'type':'coach_model_replay','arm':slot['arm'],'source_cycle':slot['source_cycle'],
                 'experiment_fingerprint':manifest['fingerprint'],'source_attempt_id':frozen['inputs'][str(slot['source_cycle'])]['source_attempt_id'],
                 'reasoning':arm['reasoning'],'reasoning_tokens':reasoning_usage(receipt),
                 'admission':by_id.get(ref['attempt_id'],{}).get('admission'),'empirical_evaluation':'not_run'}
        call = {'agent':design.ROLE,'call_id':ref['attempt_id'],'requested_model':wire['model'],
                'response_model':receipt['response_model'],'response_id':receipt['response_id'],
                'raw_content':receipt.get('raw_content'),'finish_reason':receipt.get('finish_reason'),
                'started_at':receipt['started_at'],'ended_at':receipt['ended_at'],
                'token_usage':saved['token_usage'],'outcome':saved['status']}
        groups.append((label,{'metadata':{'run_id':label,'case_id':label,'protocol_version':frozen['version'],
                        'protocol_fingerprint':digest,'provider_settings':settings},
                        'records':[{'call':call,'messages':wire['messages'],'request_event_id':ref['attempt_id']+':request',
                                    'provider_settings':settings,'response_format':wire['response_format'],
                                    'protocol_fingerprint':digest,'message_ids':[],
                                    'communication_events':[inference_event(receipt),event],'source_sha256':ref['sha256']}],
                        'source_digest':ref['sha256']}))
    return groups,[],omitted


def execute(fingerprint):
    directory,frozen,manifest = design.load()
    shared.require(fingerprint==manifest['fingerprint'],'Exact model comparison fingerprint required')
    with execution_lock(directory):
        design.preflight(directory)
        scope = frozen['telemetry']
        key = outbox.verify_route(scope['destination'])
        routes = {}
        for label, arm in frozen['arms'].items():
            peak = max(quote['request_bytes'] for slot,quote in zip(frozen['schedule'],frozen['quotes']) if slot['arm']==label)
            routes[label] = provider.live_catalog(arm,peak)
        for slot in frozen['schedule']:
            shared.require(not lens_export.query_spans(outbox.PROJECT,'handoffforge-'+conversation(directory,slot),key),
                           'Forge already contains a conversation for this comparison')
        _,history,_ = design.archive()
        state = {'status':'running','started_at':utc_now(),'attempts':[],'cycles':[],
                 'counts':{'coach':0,'agent':0,'evaluator':0},'reserved_tokens':0,'reported_tokens':0,
                 'unknown_usage_attempts':0,'openrouter_spend':spend.initial()}
        transports = {label:provider.transport_for(label,directory,frozen,state) for label in frozen['arms']}
        first = transports['A']
        for transport in transports.values():
            transport.deadline = first.deadline
        shared.exclusive(directory/'run.lock')
        shared.write(directory/'authorization.json',{'fingerprint':fingerprint,'at':utc_now(),
                     'policy':frozen['policy'],'scope':frozen['scope'],'telemetry':scope,'startup_routes':routes})
        first.persist()
        rows = []
        try:
            for slot in frozen['schedule']:
                transport = transports[slot['arm']]
                rows.append(dispatch(transport,directory,frozen,slot,history))
                transport.checkpoint()
            state['status'] = 'completed'
        except (OSError,ValueError,ModelError,RuntimeError,KeyError,TypeError) as exc:
            state.update(status='stopped',stop_reason=str(exc).replace(first.backend.key,'[REDACTED]'))
        results = {'status':state['status'],'reason':state.get('stop_reason'),'fingerprint':fingerprint,'trials':rows,
                   'by_arm':{label:arm_summary([row for row in rows if row['arm']==label])
                             for label in frozen['arms']},
                   'counts':state['counts'],'spend':state['openrouter_spend']}
        shared.write(directory/'results.json',results)
        shared.write(directory/'COACH_REVIEW_DRAFT.json',review_draft(frozen,rows))
        state.update(ended_at=utc_now(),results_sha256=shared.sha(directory/'results.json'))
        first.persist()
        seals = {name:shared.sha(directory/name) for name in ('state.json','state-seal.json','results.json','COACH_REVIEW_DRAFT.json')}
        try:
            telemetry = isolated_outbox(project).deliver(directory,scope['destination'],scope['max_calls'],scope['max_conversations'],seals)
        except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
            telemetry = {'mode':'agent_lens','status':'failed','new_inference_calls_for_telemetry':0,
                         'error':str(exc).replace(key,'[REDACTED]').replace(first.backend.key,'[REDACTED]')[:300]}
            shared.write(directory/'telemetry/summary.json',telemetry)
        return {**results,'telemetry':telemetry}
