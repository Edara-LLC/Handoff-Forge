"""Project only sealed, actually delivered runtime traces to the authorized holdout destination."""
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.openrouter.telemetry import inference_event
from prototype.telemetry import outbox
from prototype.telemetry.projection import check_payload
from . import design


def label(directory, index):
    return f'{directory.name}-trial-{index:02d}'


def project(path):
    directory,frozen,manifest = design.load()
    shared.require(path==directory,'Holdout projection outside the authorized directory')
    state = shared.state_at(directory)
    shared.require(state['status'] in ('completed','stopped')
                   and shared.sha(directory/'results.json')==state['results_sha256'],'Holdout results are not sealed')
    groups,excluded,seen = [],[],set()
    for index,ref in enumerate(state['trials'],1):
        conversation = label(directory,index)
        record_path = directory/ref['file']
        shared.require(ref['file']==f'trials/{index:02d}.json' and shared.sha(record_path)==ref['sha256'],
                       'Holdout trial seal changed')
        row = shared.read_json(record_path)
        shared.require({key:row[key] for key in ('case','arm','repetition')}==frozen['schedule'][index-1]
                       and row['protocol']==frozen['origin'][row['arm']], 'Holdout trial differs from its frozen slot')
        if row['attempt_end']<row['attempt_start']:
            continue
        calls,digests = [],[]
        for number in range(row['attempt_start'],row['attempt_end']+1):
            attempt_ref = state['attempts'][number-1]
            attempt = shared.read_json(directory/attempt_ref['file'])
            provider = attempt.get('provider',{})
            wire = provider.get('wire_request',{})
            if not (provider.get('underlying_provider')=='CoreWeave' and provider.get('response_model')==frozen['model']
                    and provider.get('response_id') and provider.get('started_at') and provider.get('ended_at')
                    and provider.get('actual_cost_usd') is not None):
                continue
            shared.require(attempt['kind']=='agent' and wire['messages']==attempt['request']['messages'],
                           'Unexpected agent request in holdout evidence')
            role = attempt['role']
            handoffs = [{'type':'runtime_handoff','role':item['role'],'completed_at':item['completed_at'],
                         'payload':item['output'],'message_id':f"{conversation}:handoff:{item['attempt']}"}
                        for item in row['transfers'] if item['status']=='completed' and item['role']!='coordinator'
                        and (role=='coordinator' or item['attempt']==number)]
            events = [*handoffs,inference_event(provider),{'type':'holdout_trial','fingerprint':manifest['fingerprint'],
                      'case_id':row['case'],'arm':row['arm'],'repetition':row['repetition'],
                      'protocol_fingerprint':row['protocol'],'trial_status':row['status']}]
            call = {'agent':role,'call_id':attempt['attempt_id'],'requested_model':wire['model'],
                    'response_model':provider['response_model'],'response_id':provider['response_id'],
                    'started_at':provider['started_at'],'ended_at':provider['ended_at'],'finish_reason':provider.get('finish_reason'),
                    'raw_content':provider.get('raw_content'),'token_usage':attempt['token_usage'],'outcome':attempt['status']}
            calls.append({'call':call,'messages':wire['messages'],'request_event_id':attempt['attempt_id']+':request',
                          'provider_settings':frozen['settings'],'protocol_fingerprint':row['protocol'],
                          'response_format':wire['response_format'],'message_ids':[item['message_id'] for item in handoffs],
                          'communication_events':events})
            digests.append(attempt_ref['sha256'])
        if not calls:
            excluded.append({'group':conversation,'reason':'No provider-verifiable call in trial'})
            continue
        payload = {'metadata':{'run_id':conversation,'case_id':row['case'],'protocol_version':frozen['version'],
                   'protocol_fingerprint':row['protocol'],'provider_settings':frozen['settings']},
                   'records':calls,'source_digest':shared.fingerprint(digests)}
        check_payload(payload)
        ids = {record['call']['call_id'] for record in calls}
        shared.require(not seen.intersection(ids) and len(ids)==len(calls),'Holdout call projected twice')
        seen.update(ids)
        groups.append((conversation,payload))
    unprojected = sorted({item['attempt_id'] for item in state['attempts']}-seen)
    return groups,excluded,unprojected


delivery = isolated(outbox,'prototype.telemetry._reliability_holdout_outbox')
delivery.SCOPE,delivery.sealed_groups = design.DESTINATION,project
