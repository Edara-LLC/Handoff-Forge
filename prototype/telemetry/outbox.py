"""Durable, readback-first delivery of independently authorized trace records."""
from collections import Counter
import os
from pathlib import Path

from handoffforge import lens_export
from handoffforge.tracing import utc_now
from prototype import experiment as original, forge
from .projection import check_payload, sealed_groups

PROJECT = 'atharv1-edara/handoffforge'
TRACE_HOST = 'https://trace.wandb.ai'
SCOPE = {'project':PROJECT,'write_endpoint':TRACE_HOST+'/agents/otel/v1/traces',
         'readback_endpoint':TRACE_HOST+'/agents/spans/query','includes_holdout':False,
         'includes_dataset_writes':False,'includes_evaluation_service_writes':False}


def verify_route(destination):
    original.require(destination==SCOPE and lens_export.TRACE_BASE==TRACE_HOST,
                     'Unauthorized Agent Lens destination')
    override = os.getenv('WF_TRACE_SERVER_URL','').rstrip('/')
    wandb = os.getenv('WANDB_BASE_URL','https://api.wandb.ai').rstrip('/')
    original.require(override==TRACE_HOST or (not override and wandb=='https://api.wandb.ai'),
                     'SDK trace host differs from authorized destination')
    key = os.getenv('WANDB_API_KEY')
    original.require(bool(key),'Local WANDB_API_KEY required for Agent Lens')
    return key


def move(path,job,state,detail=None):
    job['status'] = state
    job['history'].append({'state':state,'at':utc_now(),'detail':detail})
    original.write(path,{**job,'state_fingerprint':original.fingerprint(job)})


def read_job(path):
    job = original.read_json(path)
    seal = job.pop('state_fingerprint')
    original.require(original.fingerprint(job)==seal,'Telemetry job state seal changed')
    return job


def enqueue(folder,group,payload):
    check_payload(payload)
    conversation = 'handoffforge-'+payload['metadata']['run_id']
    binding = original.fingerprint({'project':PROJECT,'payload':payload})
    path = folder/(original.fingerprint(conversation)+'.json')
    identity = {'group':group,'conversation_id':conversation,'binding':binding,'payload':payload}
    if path.exists():
        job = read_job(path)
        original.require(all(job[k]==v for k,v in identity.items()),'Persisted telemetry job changed')
    else:
        job = {**identity,'submission_possible':False,'history':[]}
        move(path,job,'pending')
    return path


def verified(path,job,spans,receipt_path):
    payload = job['payload']
    original.require(all(span['conversation_id']==job['conversation_id'] for span in spans),
                     'Agent Lens conversation mismatch')
    checks = lens_export.verify_spans(spans,payload['records'])
    forge.verify_events(spans,payload['records'])
    raw = receipt_path.with_suffix('.remote.json')
    original.write(raw,{'spans':spans})
    original.write(receipt_path,{'status':'verified_by_readback','conversation_id':job['conversation_id'],
                                 'project':PROJECT,'checks':checks,'span_count':len(spans),
                                 'new_inference_calls':0,'binding':job['binding'],'readback_sha256':original.sha(raw)})
    move(path,job,'verified')


def process(path,key):
    job = read_job(path)
    payload = job['payload']
    binding = original.fingerprint({'project':PROJECT,'payload':payload})
    original.require(job['binding']==binding,'Telemetry payload binding changed')
    check_payload(payload)
    receipt_path = path.parent.parent/'receipts'/path.name
    transport_receipt = path.parent.parent/'transport-receipts'/path.name
    if job['status']=='verified':
        receipt = original.read_json(receipt_path)
        original.require(receipt['status']=='verified_by_readback' and receipt['binding']==binding and
                         receipt['readback_sha256']==original.sha(receipt_path.with_suffix('.remote.json')),
                         'Verified telemetry receipt changed')
        return 'verified'
    try:
        spans = lens_export.query_spans(PROJECT,job['conversation_id'],key)
        if spans:
            move(path,job,'uploaded','Conversation found by authenticated readback')
            verified(path,job,spans,receipt_path)
            return 'verified'
        if job['submission_possible']:
            move(path,job,'failed','Earlier delivery could have sent spans. No readback yet. No resend.')
            return 'failed'
        # Mark before the first possible write. After a crash, recover by readback only.
        job['submission_possible'] = True
        move(path,job,'pending','Dispatch reserved')
        receipt = lens_export._export_model_records(payload['metadata'],payload['records'],PROJECT,transport_receipt,
                                                     source_digest=payload['source_digest'])
        original.require(receipt['status']=='verified_by_readback','Agent Lens exporter did not verify delivery')
        move(path,job,'uploaded','Exporter completed and returned authenticated readback')
        raw = original.read_json(transport_receipt.with_suffix('.remote.json'))
        verified(path,job,raw['spans'],receipt_path)
        return 'verified'
    except (RuntimeError,ValueError,KeyError,OSError,TypeError) as error:
        if job['submission_possible'] and transport_receipt.is_file():
            receipt = original.read_json(transport_receipt)
            if receipt.get('flush_returned'):
                move(path,job,'uploaded','Exporter reported a flush before verification failed')
        move(path,job,'failed',str(error).replace(key,'[REDACTED]')[:300])
        return 'failed'


def deliver(directory,destination,max_calls,max_conversations,seals):
    """Queue and send after the controller has persisted its terminal journal."""
    root = directory/'telemetry'
    records,excluded,unprojected = sealed_groups(directory)
    original.require(len(records)<=max_conversations and sum(len(p['records']) for _,p in records)<=max_calls,
                     'Sealed telemetry exceeds the authorized bounds')
    paths = [enqueue(root/'outbox',group,payload) for group,payload in records]
    original.require(set((root/'outbox').glob('*.json'))==set(paths),'Unexpected telemetry job')
    try:
        key = verify_route(destination)
        counts = dict(Counter(process(p,key) for p in paths))
        error = None
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:
        counts = dict(Counter(read_job(p)['status'] for p in paths))
        error = str(exc).replace(os.getenv('WANDB_API_KEY') or '[no key]','[REDACTED]')[:300]
    original.require(all(original.sha(directory/name)==digest for name,digest in seals.items()),
                     'Experiment journal changed during telemetry')
    result = {'mode':'agent_lens','states':counts,'conversations':len(paths),
              'calls_eligible':sum(len(p['records']) for _,p in records),
              'omitted_groups':excluded,'unprojected_attempt_ids':unprojected,'error':error,
              'verified_conversation_ids':[job['conversation_id'] for p in paths if (job:=read_job(p))['status']=='verified'],
              'experiment_journal_unchanged':True,'new_inference_calls_for_telemetry':0}
    original.write(root/'summary.json',result)
    return result
