"""Prepare a new reliability freeze bound to the verified FP16 startup policy."""
from pathlib import Path

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.reliability_recursive import engine as original
from . import catalog

PACKAGE = Path(__file__).resolve().parent
EXPERIMENT = shared.ROOT_RUNS/'reliability-uncertainty-recursive-coreweave-status-20261212'
REVIEW = shared.ROOT/'review/reliability-uncertainty-recursive-coreweave-status-20261212'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
SMOKE = original.REVIEW/'pinned-route-smoke-degraded-20261212'
SMOKE_FINGERPRINT = '145e9adb7b729476a11b02e6ba4f7c74a93c8fe831a0b5749b6949c2f8f7160f'
SMOKE_RECEIPT_SHA256 = '50506ce1be6dfcfcadb0d55b1258879d12d599a2ad596333bfbf824d3fcaa58b'
ORIGINAL_FINGERPRINT = '185427ac93bf3dc5044e33218767b1b21923fb789128641e9d51563b74639a9d'
engine = isolated(original, 'prototype.reliability_recursive._coreweave_status_engine')
original_design = engine.frozen_for


def verified_smoke():
    path = SMOKE/'receipt.json'
    shared.require(shared.sha(path) == SMOKE_RECEIPT_SHA256, 'Verified diagnostic receipt changed')
    receipt = shared.read_json(path)
    attempt = receipt['provider_attempt']
    route = receipt['catalog']
    wire = attempt['wire_request']
    cost = openrouter.dollar_value(attempt['actual_cost_usd'])
    shared.require(receipt['fingerprint'] == SMOKE_FINGERPRINT and receipt['attempts'] == 1
                   and receipt['status'] == 'verified' and receipt['response'] == {'status': 'ok'}
                   and route['tag'] == openrouter.ROUTE and route['catalog_status'] == -2
                   and route['status_exception_applied'] is True and attempt['http_status'] == 200
                   and attempt['underlying_provider'] == openrouter.PROVIDER
                   and attempt['requested_model'] == attempt['response_model'] == openrouter.MODEL
                   and attempt['route_requested'] == openrouter.ROUTE and wire['provider'] == openrouter.routing()
                   and 'models' not in wire and wire['response_format']['json_schema']['strict'] is True
                   and cost <= openrouter.dollar_value(receipt['reserved_cost_usd']) <= openrouter.dollar_value('0.02'),
                   'The diagnostic does not verify the approved degraded route')
    return {
        'model': openrouter.MODEL, 'route': openrouter.ROUTE, 'accepted_catalog_statuses': [0, -2],
        'original_experiment_fingerprint': ORIGINAL_FINGERPRINT,
        'verified_smoke_fingerprint': SMOKE_FINGERPRINT, 'verified_smoke_receipt_sha256': SMOKE_RECEIPT_SHA256,
    }


def sources():
    return {**original.sources(), **{path.relative_to(shared.ROOT).as_posix(): shared.sha(path)
                                    for path in sorted(PACKAGE.rglob('*.py'))}}


def test_receipt():
    original.controller.test_receipt()
    report = shared.read_json(RECEIPT)
    shared.require(report['source_fingerprint'] == shared.fingerprint(sources()) and report['passed'] > 0
                   and report['failures'] == report['errors'] == report['skips'] == 0,
                   'Startup correction offline test receipt changed')
    for name, digest in report['logs'].items():
        path = (REVIEW/name).resolve()
        shared.require(path.parent == REVIEW and shared.sha(path) == digest, 'Startup correction test log changed')
    return shared.sha(RECEIPT)


def frozen_for(directory):
    shared.require(directory == EXPERIMENT, 'Use the prepared CoreWeave status experiment directory')
    original_preflight = original.preflight(original.EXPERIMENT)
    shared.require(original_preflight['fingerprint'] == ORIGINAL_FINGERPRINT, 'The original experiment changed')
    _, parent, _ = original.runtime.load(original.EXPERIMENT)
    corrected = original_design(directory)
    changed = {key for key in corrected if corrected[key] != parent.get(key)} | (parent.keys()-corrected.keys())
    shared.require(changed == {'experiment', 'sources', 'test_receipt_sha256'},
                   'The corrected freeze changes fields outside the startup policy')
    return {**corrected, 'startup_policy': verified_smoke()}


def get_catalog_route():
    policy = verified_smoke()
    route = catalog.fetch(permit_degraded=True)
    shared.require(route['tag'] == policy['route'] and route['model'] == policy['model']
                   and route['catalog_status'] in policy['accepted_catalog_statuses'],
                   'Live route differs from the verified startup policy')
    shared.write(EXPERIMENT/'provider-startup.json', {'startup_policy': policy, 'observed': route})
    return route


engine.sources = engine.controller.sources = engine.adapter.sources = engine.runtime.sources = sources
engine.adapter.test_receipt = engine.controller.test_receipt = test_receipt
engine.frozen_for = frozen_for
engine.openrouter = isolated(openrouter, 'handoffforge.providers._verified_reliability_startup')
engine.openrouter.get_catalog_route = get_catalog_route


def preflight():
    return {**engine.preflight(EXPERIMENT), 'startup_policy': verified_smoke()}


def prepare():
    engine.prepare(EXPERIMENT)
    return preflight()


def execute(fingerprint):
    readiness = preflight()
    shared.require(fingerprint == readiness['fingerprint'], 'Exact corrected reliability fingerprint required')
    return engine.execute(EXPERIMENT, fingerprint)
