"""Run one frozen holdout invocation and publish only after sealing the local results."""
from handoffforge import lens_export
from handoffforge.backends import ModelError
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.reliability_coach_reference.recursive import engine
from prototype.reliability_route_check import catalog
from prototype.telemetry.cli import execution_lock
from . import design, report, trace


def execute(fingerprint):
    directory,frozen,manifest = design.load()
    shared.require(fingerprint==manifest['fingerprint'],'Exact independent holdout fingerprint required')
    with execution_lock(directory):
        design.preflight()
        scope = frozen['telemetry']
        key = trace.delivery.verify_route(scope['destination'])
        backend = engine.controller.backend_for(frozen)
        route = catalog.fetch(permit_degraded=-2 in frozen['startup_policy']['accepted_catalog_statuses'])
        settings = frozen['settings']
        shared.require(route['tag']==frozen['startup_policy']['route'] and route['model']==frozen['model']
                       and route['catalog_status'] in frozen['startup_policy']['accepted_catalog_statuses']
                       and settings['max_tokens']<=route['max_completion_tokens']
                       and settings['max_request_bytes']+settings['max_tokens']+engine.openrouter.CHAT_TEMPLATE_ALLOWANCE
                       <=route['context_length'],'Pinned holdout route does not support the frozen request')
        for index in range(1,len(frozen['schedule'])+1):
            shared.require(not lens_export.query_spans(scope['destination']['project'],
                           'handoffforge-'+trace.label(directory,index),key),'Forge already has a holdout trial')
        held_cases,commitment = design.held_cases()
        shared.require(commitment==frozen['case_commitments'],'Holdout case commitment changed at dispatch')
        cases = {case['id']:case for case in held_cases}
        state = {'status':'running','started_at':utc_now(),'attempts':[],'cycles':[],'trials':[],
                 'counts':{'agent':0,'coach':0,'evaluator':0},'reserved_tokens':0,'reported_tokens':0,
                 'unknown_usage_attempts':0,'openrouter_spend':engine.spend.initial()}
        transport = engine.Transport(backend,directory,frozen,state)
        shared.exclusive(directory/'run.lock')
        shared.write(directory/'authorization.json',{'fingerprint':fingerprint,'at':utc_now(),'scope':frozen['scope'],
                     'policy':frozen['policy'],'telemetry':scope,'observed_route':route})
        transport.persist()
        rows = []
        try:
            for index,slot in enumerate(frozen['schedule'],1):
                transport.checkpoint()
                path = directory/'trials'/f'{index:02d}.json'
                try:
                    engine.runtime.investigate(transport,cases[slot['case']],frozen['protocols'][slot['arm']],path,slot)
                finally:
                    if path.is_file():
                        rows.append(shared.read_json(path))
                        state['trials'].append({'file':path.relative_to(directory).as_posix(),'sha256':shared.sha(path)})
                        transport.persist()
            state['status'] = 'completed'
        except (OSError,ValueError,ModelError,RuntimeError,KeyError,TypeError) as exc:
            state.update(status='stopped',stop_reason=str(exc).replace(backend.key,'[REDACTED]'))
        results = report.build(directory,frozen,state,rows,cases,fingerprint)
        shared.write(directory/'results.json',results)
        state.update(ended_at=utc_now(),results_sha256=shared.sha(directory/'results.json'))
        transport.persist()
        seals = {name:shared.sha(directory/name) for name in ('state.json','state-seal.json','results.json')}
        try:
            telemetry = trace.delivery.deliver(directory,scope['destination'],scope['max_calls'],scope['max_conversations'],seals)
        except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
            detail = str(exc).replace(key,'[REDACTED]').replace(backend.key,'[REDACTED]')
            telemetry = {'status':'failed','error':detail[:300],'new_inference_calls_for_telemetry':0}
            shared.write(directory/'telemetry/summary.json',telemetry)
        return {**results,'telemetry':telemetry}
