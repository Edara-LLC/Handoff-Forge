"""Journal a conservative USD reservation before each sequential model dispatch."""
from decimal import Decimal
from hashlib import sha256

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident_reference.persistence import Transport as AuditedTransport
from prototype.telemetry.projection import check_payload


def initial():
    return {'reported_usd': '0', 'uncertain_usd': '0', 'pending': None, 'settled_attempts': 0}


def amounts(ledger):
    return Decimal(ledger['reported_usd']), Decimal(ledger['uncertain_usd'])


def quote(body, settings, ledger, cap):
    reserve = openrouter.reservation(len(body), settings['max_tokens'])
    if len(body) > settings['max_request_bytes']:
        raise ValueError('Serialized OpenRouter request exceeds the frozen byte limit')
    if ledger['pending'] is not None or sum(amounts(ledger)) + reserve > Decimal(cap):
        raise ValueError('Remaining $1 budget cannot cover the next conservative reservation')
    return reserve


def settle(ledger, attempt):
    reported, uncertain = amounts(ledger)
    pending = ledger['pending']
    reserved = Decimal(pending['reserved_usd'])
    provider = attempt.get('provider', {})
    cost = provider.get('actual_cost_usd')
    if cost is None:
        uncertain += reserved
    else:
        reported += openrouter.dollar_value(cost)
    ledger.update(reported_usd=format(reported, 'f'), uncertain_usd=format(uncertain, 'f'), pending=None,
                  settled_attempts=ledger['settled_attempts'] + 1)
    return cost is not None and openrouter.dollar_value(cost) > reserved


class Transport(AuditedTransport):
    def call(self, kind, role, messages, payload, response_schema=None):
        self.checkpoint()
        settings = self.f['settings']
        ledger = self.state['openrouter_spend']
        body = openrouter.request_body(role, messages, response_schema, settings)
        try:
            reserved = quote(body, settings, ledger, self.f['policy']['max_spend_usd'])
            check_payload({'records': [{'messages': messages}]})
        except ValueError as error:
            self.stop(str(error))
        prior = len(self.state['attempts'])
        digest = sha256(body).hexdigest()
        ledger['pending'] = {'attempt_number': prior + 1, 'reserved_usd': format(reserved, 'f'), 'wire_sha256': digest}
        self.backend.wire_sha256 = digest
        # The parent durably writes this pending reservation alongside the attempt index before sending HTTP.
        try:
            return super().call(kind, role, messages, payload, response_schema)
        finally:
            self.backend.wire_sha256 = None
            if len(self.state['attempts']) == prior:
                ledger['pending'] = None
            else:
                ref = self.state['attempts'][-1]
                attempt = shared.read_json(self.directory / ref['file'])
                shared.require(shared.sha(self.directory / ref['file']) == ref['sha256'], 'Spend record does not match attempt seal')
                exceeded = settle(ledger, attempt)
                if exceeded:
                    self.halted = 'Provider reported cost above the frozen per-request price bound'
                self.persist()
                if exceeded:
                    self.stop(self.halted)
