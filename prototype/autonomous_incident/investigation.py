"""Reference-based investigations with an independent Coordinator assessment record."""
from copy import deepcopy
import time

from handoffforge.tracing import json_safe, utc_now
from prototype import experiment as shared
from prototype.coordinator_schema import assessment
from prototype.incident_reference import interface
from prototype.resilient.execution import OutputFailure


def investigate(transport,case,protocol,path,slot):
    run = {'run_id':path.parent.parent.name+'-'+path.stem,'case':case['id'],**slot,
           'protocol':shared.fingerprint(protocol),'status':'running','transfers':[],
           'attempt_start':len(transport.state['attempts'])+1,'started_at':utc_now()}
    shared.write(path,run)
    reports = {}
    available_ids = {row['id'] for channel in case['channels'].values() for row in channel}
    started = time.monotonic()
    try:
        for role in interface.ROLES:
            coord = role=='coordinator'
            available = [fact for report in reports.values() for fact in report['facts']] if coord else case['channels'][role]
            allowed = [fact['id'] for fact in available]
            payload = {'context':case['context'],'allowed_source_refs':allowed,
                       **({'reports':reports} if coord else {'observations':available})}
            entry = {'role':role,'attempt':len(transport.state['attempts'])+1,'payload':deepcopy(payload),
                     'dispatched_at':utc_now(),'status':'started'}
            run['transfers'].append(entry)
            shared.write(path,run)
            schema = interface.response_schema(role,allowed)
            schema = assessment.extend(schema,allowed) if coord else schema
            value = shared.transport_call(transport,'agent',role,protocol[role],payload,schema).value
            entry['raw_output'] = json_safe(value)
            if coord:
                entry['assessment_structure'] = assessment.structural(value,allowed)
                value = {key:item for key,item in value.items() if key!=assessment.FIELD}
            handoff,receipt = interface.resolve(role,value,available,available_ids)
            entry['reference_check'] = receipt
            if handoff is None:
                raise OutputFailure('invalid_source_references','Response failed the scoped reference contract')
            entry.update(status='completed',output=handoff,completed_at=utc_now())
            shared.write(path,run)
            if not coord:
                reports[role] = handoff
        run.update(metrics=interface.assess(case,reports,handoff,run['transfers']),status='completed')
    except OutputFailure as error:
        entry.update(status='failed',failure=error.code,completed_at=utc_now())
        run.update(status='failed',failure=error.code,reason=str(error))
    except BaseException as error:
        run.update(status='interrupted',reason=type(error).__name__+': '+str(error))
        raise
    finally:
        attempts = [shared.read_json(transport.directory/ref['file']) for ref in transport.state['attempts'][run['attempt_start']-1:]]
        totals = [a.get('token_usage',{}).get('total_tokens') for a in attempts]
        latency = [a.get('provider',{}).get('seconds') for a in attempts]
        run.update(attempt_end=len(transport.state['attempts']),tokens=sum(totals) if totals and None not in totals else None,
                   seconds=sum(latency) if latency and None not in latency else None,
                   wall_seconds=time.monotonic()-started,ended_at=utc_now())
        shared.write(path,run)
    return run
