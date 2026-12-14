"""Project sealed experiment records after the measured run."""
import base64
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re

from prototype import experiment as original, forge
from prototype.resilient import experiment, memory

PRIVATE_FIELDS = {'expected','expected_answer','expected_answers','expected_output','ground_truth','answers',
                  'gold','criteria','annotations','hidden_criteria','holdout','holdout_cases','case_level_scores'}
SECRET_PATTERNS = (rb'\bsk-[A-Za-z0-9_-]{24,}\b',rb'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b',
                   rb'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----',
                   rb'(?i)"(?:api_key|authorization|access_token|client_secret)"\s*:\s*"[^"\s]{16,}"')


def check_private(value):
    if isinstance(value,dict):
        original.require(not PRIVATE_FIELDS.intersection(value), 'Private evaluator field in telemetry payload')
        for item in value.values():
            check_private(item)
    elif isinstance(value,list):
        for item in value:
            check_private(item)


def check_payload(payload):
    check_private(payload)
    for row in payload['records']:
        for message in row['messages']:
            if message['role']=='user':
                check_private(json.loads(message['content']))
    data = json.dumps(payload,ensure_ascii=False).encode()
    secrets = {value.encode() for name,value in os.environ.items() if len(value)>=8 and
               re.search(r'(?:KEY|TOKEN|PASSWORD|SECRET|CREDENTIAL)',name,re.I) and
               not re.search(r'(?:MAX_TOKENS|LIMIT|COUNT|FORMAT|PATH|VERSION|PORT)',name,re.I)}
    if os.getenv('WANDB_API_KEY'):
        secrets.add(os.environ['WANDB_API_KEY'].encode())
    needles = secrets | {base64.b64encode(value) for value in secrets if len(value)>=16}
    original.require(not any(value in data for value in needles) and
                     not any(re.search(pattern,data) for pattern in SECRET_PATTERNS),
                     'Credential detected in telemetry payload')


class SealedSnapshot:
    def __init__(self,snapshot):
        self.snapshot = snapshot

    def load(self,path):
        original.require(Path(path).resolve()==self.snapshot[0], 'Projection outside verified experiment')
        return self.snapshot

    def __getattr__(self,name):
        return getattr(experiment.runtime,name)


def sealed_groups(path):
    directory,frozen,state = experiment.runtime.load(path)
    original.require(not frozen['simulated'] and state['status'] in {'completed','stopped'},
                     'Telemetry requires a sealed real experiment')
    spec = spec_from_file_location('prototype._automatic_trace_projection',forge.__file__)
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    adapter.e = SealedSnapshot((directory,frozen,state))
    records,excluded,seen = [],[],set()
    for entry in state['cycles']:
        number = entry['cycle']
        prefix = f'{number:02d}'
        folder = directory/'cycles'/prefix
        cycle = original.read_json(folder/'cycle.json')
        groups = []
        coach_index = cycle.get('coach_attempt')
        if coach_index and coach_index<=len(state['attempts']) and state['attempts'][coach_index-1]['kind']=='coach':
            groups.append((prefix+'/coach',None))
        for part in ('development','comparison'):
            for source in sorted((folder/part).glob('*.json')):
                row = original.read_json(source)
                if row['attempt_end']>=row['attempt_start']:
                    groups.append((f'{prefix}/{part}/{source.stem}',row))
        evaluation,aggregate,partial = memory.measurements(directory,cycle,folder)
        for group,row in groups:
            try:
                bundle = adapter.projection(directory,group)
                event = {'type':'experiment_cycle_provenance','experiment':directory.name,
                         'experiment_fingerprint':original.fingerprint(frozen),'experiment_status':state['status'],
                         'cycle':number,'group':group,'parent':cycle['parent'],'candidate':cycle['candidate'],
                         'selected_after_cycle':cycle['selected'],'lineage':state['lineage'],
                         'cycle_decision':cycle['decision'],'comparison_status':evaluation}
                if row is None and aggregate is not None:
                    event['aggregate_evaluation'] = aggregate
                if row is None and partial is not None:
                    event['descriptive_partial_evaluation'] = partial
                if row is not None:
                    event.update(arm=row['arm'],trial_status=row['status'])
                    if row.get('failure'):
                        event['output_failure'] = row['failure']
                for call in bundle['records']:
                    call['communication_events'].append(event)
                metadata = {**bundle['metadata'],'run_id':'automatic-'+bundle['metadata']['run_id'],
                            'case_id':f"HandoffForge | {directory.name} | {group}"}
                payload = {'metadata':metadata,'records':bundle['records'],'source_digest':bundle['source_digest']}
                check_payload(payload)
                indices = [r['call']['call_id'] for r in payload['records']]
                original.require(len(set(indices))==len(indices) and not seen.intersection(indices),
                                 'Attempt assigned to multiple telemetry groups')
            except (ValueError,KeyError,TypeError,OSError):
                excluded.append({'group':group,'reason':'Projection or outbound safety verification failed'})
                continue
            seen.update(indices)
            records.append((group,payload))
    all_attempts = {item['attempt_id'] for item in state['attempts']}
    original.require(seen.issubset(all_attempts), 'Projection contains an unknown attempt')
    return records,excluded,sorted(all_attempts-seen)
