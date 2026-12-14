"""Execute one authorized 24-call replay and score its structured replies locally."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json

from handoffforge import lens_export
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.incident_reference import interface, persistence
from prototype.openrouter.telemetry import inference_event, isolated_outbox
from prototype.openrouter_incident import spend
from prototype.resilient.execution import OutputFailure
from prototype.telemetry import outbox
from prototype.telemetry.cli import execution_lock
from prototype.telemetry.projection import check_payload
from . import design

MEASUREMENTS = ('category_correct','grounded_diagnosis','appropriate_abstention','upstream_exact',
                'coordinator_exact_given_received','end_to_end_exact','end_to_end_relationships',
                'citation_accuracy','critical_citations','reference_validity')
UNSUPPORTED = ('unsupported','wrong_source','unsupported_citation','inconsistent_relationship')


def grade(case, payload, specialist_checks, value):
    reports = payload['reports']
    available = [fact for report in reports.values() for fact in report['facts']]
    all_ids = {fact['id'] for channel in case['channels'].values() for fact in channel}
    result, resolution = interface.resolve('coordinator',value,available,all_ids)
    if result is None:
        return {'status':'invalid_contract','metrics':None,'reference_errors':resolution['errors'],
                'unsupported_structured_items':sum(resolution['errors'].get(key,0) for key in UNSUPPORTED)}
    transfers = [{'reference_check':check} for check in [*specialist_checks,resolution]]
    metrics = interface.assess(case,reports,result,transfers)
    return {'status':'completed','metrics':{key:metrics[key] for key in MEASUREMENTS},'reference_errors':metrics['errors'],
            'false_abstention':int(value['root_cause']=='insufficient_evidence' and case['expected']['root']!='insufficient_evidence'),
            'unsupported_structured_items':sum(metrics['errors'].get(key,0) for key in UNSUPPORTED)}


def summarize(rows):
    completed = [row for row in rows if row['status']=='completed']
    metrics = {}
    for key in MEASUREMENTS:
        values = [row['metrics'][key] for row in completed]
        metrics[key] = ([sum(value[index] for value in values) for index in (0,1)]
                        if values and isinstance(values[0],list) else sum(values) if values else None)
    costs = [row['cost_usd'] for row in rows if row['cost_usd'] is not None]
    latencies = [row['latency_seconds'] for row in rows if row['latency_seconds'] is not None]
    return {'recorded_trials':len(rows),'scored_trials':len(completed),'metrics':metrics,
            'false_abstentions':sum(row['false_abstention'] for row in completed) if completed else None,
            'unsupported_structured_items':sum(row.get('unsupported_structured_items',0) for row in rows),
            'reported_cost_usd':format(sum((Decimal(cost) for cost in costs),Decimal(0)),'f'),
            'trials_with_reported_cost':len(costs),'latency_seconds':latencies,
            'tokens':{key:sum(row['token_usage'].get(key) or 0 for row in rows)
                      for key in ('input_tokens','output_tokens','total_tokens')},
            'trials_with_complete_usage':sum(row['token_usage'].get('complete',False) for row in rows)}


def backend_for(config):
    settings = config['settings']
    options = ('max_tokens','timeout','temperature','top_p','max_request_bytes','max_cost_usd')
    backend = openrouter.OpenRouterBackend(**{key:settings[key] for key in options})
    shared.require(backend.configuration == settings and backend.model == config['model'],'OpenRouter settings differ from the frozen request')
    return backend


def dispatch(transport, config, cases, slot):
    wire, schema, body = design.request_for(config,slot)
    payload = json.loads(wire['messages'][1]['content'])
    check_payload({'records':[{'messages':wire['messages']}]})
    quote = config['quotes'][slot['index']-1]
    digest = sha256(body).hexdigest()
    price = openrouter.reservation(len(body),config['settings']['max_tokens'])
    shared.require(quote['wire_sha256'] == digest and quote['request_bytes'] == len(body)
                   and Decimal(quote['reservation_usd']) == price,'Exact Coordinator A/B request differs from the freeze')
    state = transport.state
    ledger = state['openrouter_spend']
    prior = len(state['attempts'])
    if ledger['pending'] or sum(spend.amounts(ledger)) + price > Decimal(config['policy']['spend_cap_usd']):
        transport.stop('Remaining $0.25 experiment budget cannot cover the next request')
    ledger['pending'] = {'attempt_number':prior+1,'wire_sha256':digest,'reserved_usd':str(price)}
    transport.backend.wire_sha256 = digest
    value = None
    status = {'status':'invalid_output','metrics':None}
    try:
        value = transport.call('agent','coordinator',wire['messages'],payload,schema).value
    except OutputFailure as error:
        status['output_error'] = error.code
    finally:
        transport.backend.wire_sha256 = None
        if len(state['attempts']) == prior:
            ledger['pending'] = None
        else:
            ref = state['attempts'][-1]
            source = transport.directory / ref['file']
            attempt = shared.read_json(source)
            shared.require(shared.sha(source) == ref['sha256'],'Local billing receipt does not match the seal')
            exceeded = spend.settle(ledger,attempt)
            transport.persist()
            if exceeded:
                transport.stop('Provider cost exceeded the bound reservation')
    if value is not None:
        status = grade(cases[slot['case']],payload,config['inputs'][slot['case']]['specialist_checks'],value)
    provider = attempt.get('provider',{})
    return {**slot,**status,'attempt_id':ref['attempt_id'],'attempt_file':ref['file'], 'value':value,
            'token_usage':attempt['token_usage'],'cost_usd':provider.get('actual_cost_usd'),
            'latency_seconds':provider.get('seconds')}


def project(directory):
    _,config,manifest = design.load(directory)
    state = shared.state_at(directory)
    shared.require(state['status'] in ('completed','stopped') and shared.sha(directory/'results.json') == state['results_sha256'],
                   'Forge projection requires sealed Coordinator A/B results')
    groups = defaultdict(list)
    omitted = []
    for slot,ref in zip(config['schedule'],state['attempts']):
        attempt = shared.read_json(directory / ref['file'])
        provider = attempt.get('provider',{})
        if (provider.get('underlying_provider') != openrouter.PROVIDER or not provider.get('response_id')
            or provider.get('actual_cost_usd') is None or not provider.get('started_at') or not provider.get('ended_at')
            or (provider.get('raw_content') is not None and not isinstance(provider['raw_content'],str))):
            omitted.append(ref['attempt_id'])
            continue
        wire,_,_ = design.request_for(config,slot)
        shared.require(wire == provider['wire_request'],'Saved request differs from the frozen trial')
        fingerprint = shared.fingerprint(config['prompts'][slot['arm']])
        event = {'type':'coordinator_prompt_replay','case':slot['case'],'arm':slot['arm'],'repetition':slot['repetition'],
                 'experiment_fingerprint':manifest['fingerprint'],'saved_input_attempt_id':config['inputs'][slot['case']]['attempt_id']}
        groups[slot['case'],slot['arm']].append({'call':{
            'agent':'coordinator','call_id':ref['attempt_id'],'requested_model':wire['model'],'response_model':provider['response_model'],
            'response_id':provider['response_id'],'raw_content':provider.get('raw_content'),'finish_reason':provider.get('finish_reason'),
            'started_at':provider['started_at'],'ended_at':provider['ended_at'],'token_usage':attempt['token_usage'],'outcome':attempt['status']},
            'messages':wire['messages'],'request_event_id':ref['attempt_id']+':request','provider_settings':config['settings'],
            'response_format':wire['response_format'],'protocol_fingerprint':fingerprint,'message_ids':[],
            'communication_events':[inference_event(provider),event],'source_sha256':ref['sha256']})
    payloads = []
    for (case,arm), records in groups.items():
        metadata = {'run_id':f'{directory.name}-{case}-{arm}','case_id':f'HandoffForge | {case} | Coordinator prompt {arm}',
                    'protocol_version':design.VERSION,'protocol_fingerprint':records[0]['protocol_fingerprint'],
                    'provider_settings':config['settings']}
        payloads.append((case+'/'+arm,{'metadata':metadata,'records':records,
                                      'source_digest':shared.fingerprint([r['source_sha256'] for r in records])}))
    return payloads,[],omitted


def execute(path, fingerprint):
    directory,config,manifest = design.load(path)
    shared.require(fingerprint == manifest['fingerprint'],'Exact Coordinator A/B fingerprint required')
    with execution_lock(directory):
        design.preflight(directory)
        backend = backend_for(config)
        key = outbox.verify_route(config['telemetry']['destination'])
        route = openrouter.get_catalog_route()
        max_wire = max(quote['request_bytes'] for quote in config['quotes'])
        shared.require(config['settings']['max_tokens'] <= route['max_completion_tokens']
                       and max_wire + config['settings']['max_tokens'] + openrouter.CHAT_TEMPLATE_ALLOWANCE <= route['context_length'],
                       'CoreWeave route cannot support the frozen request limits')
        first = config['schedule'][0]
        conversation = f"handoffforge-{directory.name}-{first['case']}-{first['arm']}"
        shared.require(not lens_export.query_spans(outbox.PROJECT,conversation,key),'Forge already contains a trial for this experiment')
        cases = design.development_cases()
        shared.exclusive(directory / 'run.lock')
        shared.write(directory/'authorization.json',{'fingerprint':fingerprint,'at':utc_now(),
                     'scope':config['scope'],'telemetry':config['telemetry'],'spend_cap_usd':design.CAP})
        state = {'status':'running','started_at':utc_now(),'attempts':[],'cycles':[],'counts':{'agent':0,'coach':0},
                 'openrouter_spend':spend.initial(),'reserved_tokens':0,'reported_tokens':0,'unknown_usage_attempts':0}
        frozen = {**config,'simulated':False}
        transport = persistence.Transport(backend,directory,frozen,state)
        transport.persist()
        rows = []
        try:
            for slot in config['schedule']:
                rows.append(dispatch(transport,config,cases,slot))
                shared.write(directory/'results.json',{'status':'running','trials':rows})
                transport.checkpoint()
            state['status'] = 'completed'
        except (OSError,RuntimeError,ValueError,KeyError,TypeError) as error:
            state.update(status='stopped',stop_reason=str(error).replace(backend.key,'[REDACTED]'))
        by_case = {case:{arm:summarize([row for row in rows if row['case']==case and row['arm']==arm]) for arm in ('A','B')}
                   for case in config['inputs']}
        results = {'status':state['status'],'fingerprint':fingerprint,'trials':rows,'by_case':by_case,
                   'aggregate':{arm:summarize([row for row in rows if row['arm']==arm]) for arm in ('A','B')},
                   'attempt_counts':state['counts'],
                   'spend':state['openrouter_spend'],'stop_reason':state.get('stop_reason')}
        shared.write(directory/'results.json',results)
        state.update(ended_at=utc_now(),results_sha256=shared.sha(directory/'results.json'))
        transport.persist()
        seals = {name:shared.sha(directory/name) for name in ('state.json','state-seal.json','results.json')}
        scope = config['telemetry']
        results['telemetry'] = isolated_outbox(project).deliver(directory,scope['destination'],scope['max_calls'],scope['max_conversations'],seals)
        return results
