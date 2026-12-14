"""Incident dispatch adapter using the existing audited transport and run artifacts."""
from copy import deepcopy
import time

from handoffforge.tracing import json_safe, utc_now
from prototype import experiment as shared
from prototype.resilient.execution import OutputFailure
from . import interface


def investigate(transport,case,protocol,path,slot):
    run = {'run_id':path.parent.parent.name+'-'+path.stem,'case':case['id'],**slot,
           'protocol':shared.fingerprint(protocol),'status':'running','transfers':[],
           'attempt_start':len(transport.state['attempts'])+1,'started_at':utc_now()}
    shared.write(path,run)
    reports = {}
    all_ids = {row['id'] for channel in case['channels'].values() for row in channel}
    started = time.monotonic()
    try:
        for role in interface.ROLES:
            coordinator = role=='coordinator'
            available = ([row for report in reports.values() for row in report['facts']]
                         if coordinator else case['channels'][role])
            allowed = [row['id'] for row in available]
            payload = {'context':case['context'],'allowed_source_refs':allowed,
                       **({'reports':reports} if coordinator else {'observations':available})}
            entry = {'role':role,'attempt':len(transport.state['attempts'])+1,
                     'payload':deepcopy(payload),'dispatched_at':utc_now(),'status':'started'}
            run['transfers'].append(entry)
            shared.write(path,run)
            schema = interface.response_schema(role,allowed)
            reply = shared.transport_call(transport,'agent',role,protocol[role],payload,schema).value
            entry['raw_output'] = json_safe(reply)
            handoff,receipt = interface.resolve(role,reply,available,all_ids)
            entry['reference_check'] = receipt
            if handoff is None:
                raise OutputFailure('invalid_source_references','Response failed the scoped reference contract')
            entry.update(status='completed',output=handoff,completed_at=utc_now())
            shared.write(path,run)
            if not coordinator:
                reports[role] = handoff
        run.update(metrics=interface.assess(case,reports,handoff,run['transfers']),status='completed')
    except OutputFailure as error:
        entry.update(status='failed',failure=error.code,completed_at=utc_now())
        run.update(status='failed',failure=error.code,reason=str(error))
    except BaseException as error:
        run.update(status='interrupted',reason=type(error).__name__+': '+str(error))
        raise
    finally:
        attempts = [shared.read_json(transport.directory/ref['file'])
                    for ref in transport.state['attempts'][run['attempt_start']-1:]]
        totals = [a.get('token_usage',{}).get('total_tokens') for a in attempts]
        latencies = [a.get('provider',{}).get('seconds') for a in attempts]
        run.update(attempt_end=len(transport.state['attempts']),
                   tokens=sum(totals) if totals and None not in totals else None,
                   seconds=sum(latencies) if latencies and None not in latencies else None,
                   wall_seconds=time.monotonic()-started,ended_at=utc_now())
        shared.write(path,run)
    return run
