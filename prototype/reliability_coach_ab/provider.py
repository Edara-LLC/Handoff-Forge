"""Configure per-arm OpenRouter transport without changing the runtime backend."""
from decimal import Decimal
import json
from urllib import request

from handoffforge.backends import NoRedirect
from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.openrouter_incident import spend

ARMS = {
    'A': {'model': openrouter.MODEL, 'route': openrouter.ROUTE, 'input_per_million': '0.71',
          'output_per_million': '0.71', 'catalog_statuses': [0, -2], 'reasoning': None},
    'B': {'model': 'openai/gpt-oss-120b', 'route': 'coreweave/fp4', 'input_per_million': '0.03',
          'output_per_million': '0.17', 'catalog_statuses': [0], 'reasoning': {'effort': 'medium', 'exclude': True}},
}
SETTINGS = {'max_tokens': 16384, 'temperature': 0.2, 'top_p': 1.0, 'timeout': 180,
            'max_request_bytes': 60000, 'max_cost_usd': '0.25'}


def rates(arm):
    return tuple(Decimal(arm[key])/1_000_000 for key in ('input_per_million','output_per_million'))


def routing(arm):
    return {'only': [arm['route']], 'allow_fallbacks': False, 'require_parameters': True,
            'max_price': {'prompt': float(arm['input_per_million']),
                          'completion': float(arm['output_per_million']), 'request': 0}}


def request_body(arm, role, messages, schema, settings):
    wire = json.loads(openrouter.request_body(role,messages,schema,settings))
    wire.update(model=arm['model'], provider=routing(arm))
    if arm['reasoning']:
        wire['reasoning'] = arm['reasoning']
    return json.dumps(wire).encode('utf-8')


def reservation(arm, size, max_tokens):
    prompt, completion = rates(arm)
    return prompt*(size+openrouter.CHAT_TEMPLATE_ALLOWANCE)+completion*max_tokens


def validate_catalog(arm, rows, largest_body):
    matches = [row for row in rows if row['tag']==arm['route']]
    shared.require(len(matches)==1, f"Catalog must contain exactly one {arm['route']} endpoint for {arm['model']}")
    row = matches[0]
    required = {'structured_outputs','response_format','max_tokens','temperature','top_p'}
    if arm['reasoning']:
        required.update(('reasoning','reasoning_effort'))
    status = row['status']
    shared.require(row['provider_name']==openrouter.PROVIDER and row['model_id']==arm['model']
                   and type(status) is int and status in arm['catalog_statuses']
                   and required.issubset(row['supported_parameters']), 'Pinned route failed identity, status or capability checks')
    prompt, completion = rates(arm)
    price = row['pricing']
    shared.require(openrouter.dollar_value(price['prompt'])<=prompt
                   and openrouter.dollar_value(price['completion'])<=completion
                   and all(openrouter.dollar_value(price.get(key,0))<=prompt
                           for key in ('input_cache_read','input_cache_write'))
                   and not openrouter.dollar_value(price.get('request',0)), 'Pinned route pricing exceeds its frozen ceiling')
    shared.require(row['max_completion_tokens']>=SETTINGS['max_tokens']
                   and row['context_length']>=largest_body+openrouter.CHAT_TEMPLATE_ALLOWANCE+SETTINGS['max_tokens'],
                   'Pinned route cannot serve the frozen context and output limits')
    return {key: row[key] for key in ('tag','model_id','provider_name','status','pricing','context_length',
                                      'max_completion_tokens','supported_parameters')}


def live_catalog(arm, largest_body):
    endpoint = openrouter.BASE_URL+f"/models/{arm['model']}/endpoints"
    query = request.Request(endpoint, headers={'Cache-Control': 'no-cache'})
    with request.build_opener(NoRedirect).open(query,timeout=20) as response:
        rows = json.load(response)['data']['endpoints']
    return validate_catalog(arm,rows,largest_body)


def transport_for(label, directory, frozen, state):
    arm = frozen['arms'][label]
    backend_module = isolated(openrouter,f'handoffforge.providers._coach_ab_{label}')
    backend_module.MODEL, backend_module.ROUTE = arm['model'], arm['route']
    backend_module.routing = lambda: routing(arm)
    backend_module.request_body = lambda role,messages,schema,settings: request_body(arm,role,messages,schema,settings)
    backend_module.reservation = lambda size,max_tokens: reservation(arm,size,max_tokens)
    backend = backend_module.OpenRouterBackend(**frozen['settings'])
    shared.require(backend.model==arm['model'] and backend.configuration['routing']==routing(arm),
                   'Inference backend does not match its frozen arm')
    billing = isolated(spend,f'prototype.openrouter_incident._coach_ab_billing_{label}')
    billing.openrouter = backend_module
    base_quote = billing.quote

    def quote(body, settings, ledger, cap):
        try:
            return base_quote(body,settings,ledger,cap)
        except ValueError as exc:
            raise ValueError(str(exc).replace('$1 budget',f'${cap} budget')) from None

    billing.quote = quote
    return billing.Transport(backend,directory,frozen,state)
