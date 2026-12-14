"""Prepare, execute and monitor the separately frozen OpenRouter incident study."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from handoffforge import lens_export
from handoffforge.environment import load_env
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.incident import engine as helpers
from prototype.incident_reference import persistence, telemetry as reference
from prototype.openrouter.telemetry import inference_event, isolated_outbox
from prototype.telemetry import cli as combined, outbox, projection
from prototype.universal import experience
from . import engine

telemetry = helpers.isolated(reference, 'prototype.incident_reference._openrouter_incident_telemetry')
telemetry.engine, telemetry.experience = engine, experience


def projected_groups(directory):
    groups, excluded, unprojected = telemetry.sealed_groups(directory)
    state = shared.state_at(directory)
    paths = {entry['attempt_id']: directory / entry['file'] for entry in state['attempts']}
    projected = []
    for group, payload in groups:
        eligible = []
        for record in payload['records']:
            call = record['call']
            attempt = shared.read_json(paths[call['call_id']])['provider']
            if (attempt.get('underlying_provider') != openrouter.PROVIDER or attempt.get('actual_cost_usd') is None
                or not attempt.get('response_id') or (call['raw_content'] is not None and not isinstance(call['raw_content'], str))):
                unprojected.append(call['call_id'])
                continue
            record['communication_events'].append(inference_event(attempt))
            eligible.append(record)
        if eligible:
            payload['records'] = eligible
            projection.check_payload(payload)
            projected.append((group, payload))
        else:
            excluded.append({'group': group, 'reason': 'No grounded CoreWeave response with reported billing'})
    return projected, excluded, sorted(set(unprojected))


commands = helpers.isolated(combined, 'prototype.telemetry._openrouter_incident_commands')
commands.experiment, commands.outbox = engine, isolated_outbox(projected_groups)
commands.sources, commands.checked_test_receipt = engine.sources, engine.test_receipt


def backend_for(frozen):
    settings = frozen['settings']
    keys = ('max_tokens', 'temperature', 'top_p', 'timeout', 'max_request_bytes', 'max_cost_usd')
    backend = openrouter.OpenRouterBackend(**{key: settings[key] for key in keys})
    engine.check_backend(backend, frozen)
    return backend


def preflight(path):
    directory, frozen, _, plan = commands.load_plan(path)
    shared.require(not (directory / commands.AUTH).exists() and plan['telemetry']['mode'] == 'agent_lens',
                   'Experiment is spent or automatic Forge verification is missing')
    backend_for(frozen)
    outbox.verify_route(plan['telemetry']['destination'])
    return {'status': 'prepared', 'plan': plan, 'inference': engine.preflight(directory), 'new_inference_attempts': 0}


def run(path, fingerprint):
    report = preflight(path)
    directory, frozen, _, plan = commands.load_plan(path)
    shared.require(fingerprint == report['plan']['fingerprint'], 'Exact combined authorization fingerprint required')
    route = openrouter.get_catalog_route()
    bounds = frozen['policy']
    shared.require(bounds['max_output_tokens'] <= route['max_completion_tokens']
                   and bounds['max_request_bytes'] + openrouter.CHAT_TEMPLATE_ALLOWANCE + bounds['max_output_tokens']
                   <= route['context_length'], 'The pinned CoreWeave endpoint does not meet the frozen limits')
    key = outbox.verify_route(plan['telemetry']['destination'])
    expected = f"handoffforge-automatic-prototype-{directory.name}-01-development-{frozen['development'][0]['id']}"
    shared.require(not lens_export.query_spans(outbox.PROJECT, expected, key), 'Prior Forge trace exists for this fresh experiment')
    shared.write(directory / 'provider-preflight.json', {'at': utc_now(), 'route': route,
                 'forge_authentication_readback': 'succeeded', 'expected_new_trace': expected})
    return commands.run(directory, fingerprint, backend_for(frozen))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'preflight', 'run', 'progress', 'recover'):
        command = sub.add_parser(name)
        command.add_argument('--experiment', type=Path, default=engine.EXPERIMENT)
        if name in ('run', 'recover'):
            command.add_argument('--fingerprint', required=True)
        if name == 'run':
            command.add_argument('--approve', choices=['APPROVE-OPENROUTER-INCIDENT'], required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'progress':
            result = persistence.progress(args.experiment)
        else:
            load_env(ROOT / '.env')
            if args.command == 'prepare':
                commands.prepare(args.experiment, 'agent_lens')
                result = preflight(args.experiment)
            elif args.command == 'preflight':
                result = preflight(args.experiment)
            elif args.command == 'recover':
                result = commands.recover(args.experiment, args.fingerprint)
            else:
                result = run(args.experiment, args.fingerprint)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        detail = str(error)
        for name in ('OPENROUTER_API_KEY', 'WANDB_API_KEY'):
            if key := os.getenv(name):
                detail = detail.replace(key, '[REDACTED]')
        print(detail, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
