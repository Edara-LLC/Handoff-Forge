"""Reuse the audited once-only dispatch and distinguish output errors from transport faults."""
import copy
import time

from autonomy.controller import Transport as AuditedTransport
from handoffforge.backends import ModelError
from handoffforge.evidence import read_json
from handoffforge.protocol import fingerprint
from handoffforge.tracing import json_safe, utc_now
from prototype import benchmark as b, experiment as original


class OutputFailure(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def provider_output_failure(provider):
    if (provider.get('response_received') is True and provider.get('http_status') == 200
            and isinstance(provider.get('response_id'), str) and provider['response_id']):
        if provider.get('finish_reason') == 'length':
            return 'truncated_output'
        if provider.get('finish_reason') == 'stop':
            return 'invalid_json_output'
    return None


class Transport(AuditedTransport):
    def call(self, kind, role, messages, payload, response_schema=None):
        prior = len(self.state['attempts'])
        try:
            return super().call(kind, role, messages, payload, response_schema)
        except ModelError as error:
            if error.category != 'parsing' or len(self.state['attempts']) != prior + 1:
                raise
            ref = self.state['attempts'][-1]
            path = self.directory/ref['file']
            original.require(original.sha(path) == ref['sha256'], 'Failed attempt audit hash mismatch')
            attempt = read_json(path)
            original.require(attempt['status'] == 'failed' and attempt['role'] == role and attempt['kind'] == kind,
                             'Failed attempt audit identity mismatch')
            code = provider_output_failure(attempt['provider'])
            tokens = attempt['token_usage']['total_tokens']
            if not code:
                raise
            if tokens is None:
                self.stop('Missing usage after model output failure; reservation retained')
            output = attempt['token_usage']['output_tokens']
            if tokens > attempt['reserved_tokens'] or (output is not None and output > self.f['policy']['max_output_tokens']):
                self.stop('Provider usage exceeded the frozen reservation or output limit')
            # The inherited transport has already persisted the original response and charged usage.
            self.halted = None
            self.checkpoint()
            raise OutputFailure(code, attempt['error']) from error


def investigate(transport, case, protocol, path, slot):
    run = {'run_id':path.parent.parent.name+'-'+path.stem, 'case':case['id'], **slot,
           'protocol':fingerprint(protocol), 'status':'running', 'transfers':[],
           'attempt_start':len(transport.state['attempts'])+1, 'started_at':utc_now()}
    original.write(path, run)
    reports = {}
    started = time.monotonic()
    try:
        for role in b.ROLES:
            payload = {'context':case['context'], **({'reports':reports} if role == 'coordinator'
                                                    else {'observations':case['channels'][role]})}
            entry = {'role':role, 'attempt':len(transport.state['attempts'])+1,
                     'payload':copy.deepcopy(payload), 'dispatched_at':utc_now(), 'status':'started'}
            run['transfers'].append(entry)
            original.write(path, run)
            result = original.transport_call(transport,'agent',role,protocol[role],payload,b.response_schema(role)).value
            entry['output'] = json_safe(result)
            try:
                b.validate_report(role, result)
            except ValueError as error:
                raise OutputFailure('invalid_report_schema', str(error)) from error
            entry.update(status='completed', completed_at=utc_now())
            original.write(path, run)
            if role != 'coordinator':
                reports[role] = result
        run.update(metrics=b.assess(case,reports,result), status='completed')
    except OutputFailure as error:
        entry.update(status='failed', failure=error.code, completed_at=utc_now())
        run.update(status='failed', failure=error.code, reason=str(error))
    except BaseException as error:
        run.update(status='interrupted', reason=type(error).__name__+': '+str(error))
        raise
    finally:
        attempts = [read_json(transport.directory/a['file'])
                    for a in transport.state['attempts'][run['attempt_start']-1:]]
        totals = [a.get('token_usage',{}).get('total_tokens') for a in attempts]
        latencies = [a.get('provider',{}).get('seconds') for a in attempts]
        run.update(attempt_end=len(transport.state['attempts']),
                   tokens=sum(totals) if totals and None not in totals else None,
                   seconds=sum(latencies) if latencies and None not in latencies else None,
                   wall_seconds=time.monotonic()-started, ended_at=utc_now())
        original.write(path, run)
    return run
