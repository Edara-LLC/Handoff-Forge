"""Publish scoped raw selections and resolved handoffs using the tested outbox."""
from prototype import experiment as shared, forge
from prototype.incident import engine as helpers, telemetry as working
from prototype.telemetry import outbox as base_outbox
from . import engine, experience

outbox = helpers.isolated(base_outbox,'prototype.telemetry._incident_reference_outbox')
outbox.process = working.process


def sealed_groups(path):
    directory,frozen,state = engine.runtime.load(path)
    shared.require(not frozen['simulated'] and state['status'] in {'completed','stopped'},
                   'Telemetry requires a sealed real reference experiment')
    bridge = helpers.isolated(forge,'prototype._incident_reference_forge')
    bridge.e = working.projection.SealedSnapshot((directory,frozen,state))
    bridge.e.__dict__.update(VERSION=engine.runtime.VERSION)
    groups,excluded,seen = [],[],set()
    for entry in state['cycles']:
        number = entry['cycle']
        prefix = f'{number:02d}'
        folder = directory/'cycles'/prefix
        cycle = shared.read_json(folder/'cycle.json')
        files = ([('coach',None)] if cycle.get('coach_attempt') else []) + [
            (f'{stage}/{file.stem}',file) for stage in ('development','comparison')
            for file in sorted((folder/stage).glob('*.json'))]
        evaluation,aggregate,partial = experience.measurements(directory,cycle,folder)
        qa = folder/'qualification.json'
        qualification = shared.read_json(qa) if qa.is_file() else None
        for name,file in files:
            group = prefix+'/'+name
            try:
                row = shared.read_json(file) if file else None
                view = row
                trimmed = []
                if row:
                    view = row.copy()
                    # Remove trailing records without terminal provider timing. The sealed source stays intact.
                    while row['status']!='completed' and view['attempt_end']>=row['attempt_start']:
                        ref = state['attempts'][view['attempt_end']-1]
                        attempt = shared.read_json(directory/ref['file'])
                        provider = attempt.get('provider',{})
                        if attempt['status'] in {'returned','failed'} and provider.get('started_at') and provider.get('ended_at'):
                            break
                        trimmed.append(ref['attempt_id'])
                        view['attempt_end'] -= 1
                    if view['attempt_end']<view['attempt_start']:
                        excluded.append({'group':group,'reason':'No terminal provider records'})
                        continue
                def project_read(source):
                    return view if file is not None and source==file else shared.read_json(source)
                bridge.read_json = project_read
                bundle = bridge.projection(directory,group)
                event = {'type':'experiment_cycle_provenance','experiment':directory.name,
                         'experiment_fingerprint':shared.fingerprint(frozen),'cycle':number,
                         'group':group,'parent':cycle['parent'],'candidate':cycle['candidate'],
                         'selected_after_cycle':cycle['selected'],'lineage':state['lineage'],
                         'cycle_decision':cycle['decision'],'comparison_status':evaluation}
                if row:
                    event.update(arm=row['arm'],trial_status=row['status'],trace_incomplete=row['status']!='completed',
                                 excluded_local_attempt_ids=trimmed)
                else:
                    event.update(aggregate_evaluation=aggregate,descriptive_partial_evaluation=partial)
                if qualification:
                    event['baseline_qualification'] = {k:qualification[k] for k in ('passed','reasons','completed','ratios','counts')}
                for record in bundle['records']:
                    record['communication_events'].append(event)
                    transfer = next((t for t in (row or {}).get('transfers',[])
                                     if state['attempts'][t['attempt']-1]['attempt_id']==record['call']['call_id']),None)
                    if transfer and 'reference_check' in transfer:
                        record['communication_events'].append({'type':'reference_resolution',
                            'role':transfer['role'],'raw_model_selection':transfer['raw_output'],
                            'resolved_handoff':transfer.get('output'),'reference_validation':transfer['reference_check']})
                metadata = {**bundle['metadata'],'run_id':'automatic-'+bundle['metadata']['run_id'],
                            'case_id':f'HandoffForge | {directory.name} | {group}'}
                payload = {'metadata':metadata,'records':bundle['records'],'source_digest':bundle['source_digest']}
                working.projection.check_payload(payload)
                indices = [r['call']['call_id'] for r in payload['records']]
                shared.require(len(set(indices))==len(indices) and not seen.intersection(indices),
                               'Attempt projected more than once')
            except (ValueError,KeyError,IndexError,TypeError,OSError):
                excluded.append({'group':group,'reason':'Projection or outbound safety verification failed'})
                continue
            groups.append((group,payload))
            seen.update(indices)
    all_attempts = {ref['attempt_id'] for ref in state['attempts']}
    shared.require(seen.issubset(all_attempts),'Unknown projected attempt')
    return groups,excluded,sorted(all_attempts-seen)


outbox.sealed_groups = sealed_groups
