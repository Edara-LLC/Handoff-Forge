"""Project saved prototype attempts for the existing Agent Lens exporter."""
import json
from pathlib import Path

from handoffforge.evidence import read_json
from handoffforge.protocol import fingerprint
from handoffforge.tracing import token_usage
from . import experiment as e


def projection(directory, group):
    """Use stable local identities. Never read frozen criteria into messages or attributes."""
    directory,f,state=e.load(directory)
    e.require(not f['simulated'] and state['status'] in {'completed','stopped'},'Only terminal real prototype runs are exportable')
    cycle,slash,name=group.partition('/')
    e.require(slash and len(cycle)==2 and cycle.isascii() and cycle.isdecimal() and
              any(entry['cycle']==int(cycle) for entry in state['cycles']), 'Use an actual recorded cycle')
    base=directory/'cycles'/cycle; record=read_json(base/'cycle.json')
    if name=='coach':
        e.require(record.get('coach_attempt'),'No coach attempt for this cycle')
        indices=[record['coach_attempt']]; case='coach'; version=record['parent']; transfers=[]
    else:
        parts=name.split('/')
        e.require(len(parts)==2 and parts[0] in {'development','comparison'} and parts[1]+'.json' in
                  {Path(p).name for p in record['artifact_hashes'] if Path(p).parent.as_posix()==parts[0]},'Unknown development or comparison record')
        run=read_json(base/parts[0]/(parts[1]+'.json'))
        indices=list(range(run['attempt_start'],run['attempt_end']+1)); case=run['case'];version=run['protocol'];transfers=run['transfers']
    e.require(indices, 'No real transport records in this group')
    conversation='prototype-'+directory.name+'-'+group.replace('/','-')
    digest=[]; records=[]
    for index in indices:
        attempt=state['attempts'][index-1]; source=read_json(directory/attempt['file']); digest.append(attempt['sha256'])
        provider=source.get('provider',{}); request=source['request']
        e.require(not source['simulated'] and source['status'] in {'failed','returned'} and source['cycle']==int(cycle), 'Attempt is not a terminal real dispatch')
        e.require(provider.get('started_at') and provider.get('ended_at'),'Provider timing was not captured for this attempt')
        e.require(source['kind']==('coach' if name=='coach' else 'agent'),'Saved call kind mismatch')
        e.require(all('holdout' not in message['content'] or name!='coach' for message in request['messages']),
                  'Unexpected holdout reference in coach request')
        e.require(not ({'expected','criteria','annotations','gold','holdout'} & source['payload'].keys()),'Private evaluator material in request projection')
        relevant=[{'role': t['role'],'completed_at':t['completed_at'],'payload':t['output'],
                   'message_id':f"{conversation}:handoff:{t['attempt']}"}
                  for t in transfers if t['role']!='coordinator' and t['status']=='completed' and
                  (source['role']=='coordinator' or t['attempt']==index)]
        if name=='coach':
            comparison=base/'comparison.json'
            result=read_json(comparison) if comparison.exists() else {}
            relevant.append({'type':'prototype_cycle_decision','decided_at':record['ended_at'],'decision':record['decision'],
                             'parent':record['parent'],'candidate':record['candidate'],'selected':record['selected'],
                             'gain':result.get('primary_mean_paired_gain'),'planned':result.get('planned'),'recorded':result.get('recorded'),
                             'message_id':conversation+':decision'})
        # These message IDs are stable projection IDs, not preexisting Forge IDs.
        call={'agent':source['role'],'call_id':source['attempt_id'],'requested_model':request['model'],
              'response_model':provider.get('response_model'),'response_id':provider.get('response_id'),
              'started_at':provider['started_at'],'ended_at':provider['ended_at'],'finish_reason':provider.get('finish_reason'),
              'raw_content':provider.get('raw_content'),'token_usage':source.get('token_usage',token_usage(provider.get('usage'))),
              'outcome':source['status'],'failure_category':provider.get('failure_category','')}
        records.append({'call':call,'messages':request['messages'],'request_event_id':source['attempt_id']+':request',
                        'provider_settings':f['settings'],'protocol_fingerprint':version,'response_format':request['response_format'],
                        'message_ids':[r['message_id'] for r in relevant],'communication_events':relevant})
    metadata={'run_id':conversation,'case_id':case,'protocol_version':e.VERSION,'protocol_fingerprint':version,'provider_settings':f['settings']}
    decision={'cycle':int(cycle),'parent':record['parent'],'candidate':record['candidate'],'selected':record['selected'],
              'decision':record['decision'],'reasons':record['reasons'],'cycle_record_sha256':e.sha(base/'cycle.json'),
              'lineage':state['lineage'],'rollbacks':state['rollbacks']}
    result={'metadata':metadata,'records':records,'source_digest':fingerprint(digest),'decision_sidecar':decision,
            'new_inference_calls':0,'remote_verification':'not_performed'}
    result['binding']=fingerprint(result)
    return result


def verify_events(spans, records):
    """Require explicit readback of our handoff and controller event projections."""
    for record in records:
        matching=[]
        for span in spans:
            if span['operation_name']!='chat': continue
            custom=json.loads(span.get('raw_span_dump') or '{}').get('attributes',{}).get('handoffforge',{})
            if custom.get('call_id')==record['call']['call_id']: matching.append(custom)
        e.require(len(matching)==1,'Missing projected event call during readback')
        events=matching[0].get('communication_events')
        e.require((json.loads(events) if isinstance(events,str) else events)==record['communication_events'],
                  'Projected handoff/controller events did not match readback')


def export(directory, group, project, output, *, approval):
    from handoffforge.lens_export import _export_model_records
    bundle=projection(directory,group)
    e.require(approval==fingerprint({'projection':bundle['binding'],'project':project}),'Exact separate Forge egress approval required')
    out=Path(output).resolve()
    e.require(out.is_relative_to((e.ROOT/'review').resolve()) and not out.exists() and not out.with_suffix('.remote.json').exists(),
              'Use a new review receipt path')
    out.parent.mkdir(parents=True,exist_ok=True)
    receipt=_export_model_records(bundle['metadata'],bundle['records'],project,out,source_digest=bundle['source_digest'])
    try:
        verify_events(read_json(out.with_suffix('.remote.json'))['spans'],bundle['records'])
    except (OSError,KeyError,ValueError) as error:
        receipt.update(status='failed_or_unverified',projection_error=str(error));e.write(out,receipt)
        raise
    receipt['projected_events_verified']=True;e.write(out,receipt)
    return receipt
