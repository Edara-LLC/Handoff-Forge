"""Bind the uncertainty task to the existing December 9 recursive controller."""
from pathlib import Path
from types import SimpleNamespace

from handoffforge import lens_export
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coach_correction import design as previous
from prototype.coordinator_prompt.run import backend_for
from prototype.experience import memory as journal
from prototype.incident.engine import isolated
from prototype.incident_reference import telemetry as reference_telemetry
from prototype.openrouter.telemetry import inference_event, isolated_outbox
from prototype.openrouter_incident import spend
from prototype.resilient import experiment as original, memory as resilient_memory
from prototype.telemetry import outbox
from prototype.telemetry.cli import execution_lock
from . import benchmark, coach, evaluation

PACKAGE = Path(__file__).resolve().parent
POLICY = PACKAGE/'policy.json'
SEED = PACKAGE/'seed.json'
REVIEW = shared.ROOT/'review/uncertainty-baseline-20261212'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
PREFIX = 'uncertainty-baseline-'
EXPERIMENT = shared.ROOT_RUNS/(PREFIX+'20261212')
SPLITS = ('development', 'selection', 'holdout')


def sources():
    paths = [*PACKAGE.rglob('*.py'), POLICY, SEED, *(benchmark.dataset_path(split) for split in SPLITS)]
    return {**previous.sources(), **{p.relative_to(shared.ROOT).as_posix(): shared.sha(p) for p in sorted(paths)}}


def test_receipt():
    report = shared.read_json(RECEIPT)
    shared.require(report['passed'] > 0 and report['source_fingerprint'] == shared.fingerprint(sources())
                   and report['failures'] == report['errors'] == report['skips'] == 0, 'Uncertainty test receipt changed')
    for name, digest in report['logs'].items():
        path = (REVIEW/name).resolve()
        shared.require(path.parent == REVIEW and shared.sha(path) == digest, 'Uncertainty test log changed')
    return shared.sha(RECEIPT)


def measurements(directory, cycle, folder):
    if not cycle.get('candidate'):
        return 'not_run', None, None
    paired = shared.read_json(folder/'comparison.json')
    rows = resilient_memory.rows_at(folder, 'comparison')
    schedule = shared.read_json(folder/'schedule.json')
    shared.require(paired == evaluation.compare(rows, schedule), 'Sealed uncertainty comparison changed')
    if 'primary_mean_paired_gain' not in paired:
        return 'incomplete', None, {'planned': len(schedule), 'recorded': len(rows)}
    aggregate = {key: paired[key] for key in ('primary_mean_paired_gain', 'cost_ratios', 'passed', 'reasons')}
    return 'complete', aggregate, None


def record(directory, frozen, attempt, cycle, policy):
    if not attempt:
        return {'attempt_id': None, 'policy': policy, 'admission': 'not_attempted', 'evaluation': 'not_run',
                'parent': cycle['parent'], 'selection': 'baseline_only' if frozen['mode'] == 'baseline' else cycle['decision'],
                'resulting_version': cycle['selected']}
    row = journal.record(directory, frozen, attempt, cycle, policy)
    folder = directory/'cycles'/f"{cycle['cycle']:02d}"
    row['evaluation'], row['aggregate_performance'], row['partial_measurements'] = measurements(directory, cycle, folder)
    if row['role'] == 'abstain' and (row['admission_reason'] or '').startswith('Coach abstained:'):
        row.update(role=None, admission='abstained', abstention_reason=row['admission_reason'], admission_reason=None)
    return row


adapter = isolated(original, 'prototype.resilient._uncertainty')
task = SimpleNamespace(ROLES=benchmark.ROLES, response_schema=benchmark.response_schema,
                       validate_report=benchmark.validate_report, assess=evaluation.assess, compare=evaluation.compare)
adapter.b = task
adapter.memory = SimpleNamespace(POLICY=coach.POLICY, historical=list, record=record, measurements=measurements)
adapter.SEED, adapter.POLICY, adapter.sources, adapter.test_receipt = SEED, POLICY, sources, test_receipt
investigator = isolated(shared, 'prototype._uncertainty_investigation')
investigator.b = task
runtime = adapter.runtime


class Hooks(adapter.CoachHooks):
    COACH = coach.COACH

    def curate(self, observations, instructions):
        records, _, frozen = adapter.CONTEXT.get()
        if frozen['mode'] == 'baseline':
            return {'examples': []}
        return coach.packet(observations, instructions, records)

    def compile_edit(self, value, packet, raw):
        records, _, _ = adapter.CONTEXT.get()
        return coach.compile_edit(value, packet, raw, records)


def run_cycle(transport, frozen, number, parent, directory):
    cycle, error = adapter.run_cycle(transport, frozen, number, parent, directory)
    if frozen['mode'] == 'baseline' and error is None:
        rows = resilient_memory.rows_at(directory, 'development')
        completed = [row for row in rows if row['status'] == 'completed']
        summary = {
            'status': 'complete' if len(completed) == len(frozen['development']) else 'incomplete',
            'completed_cases': len(completed), 'planned_cases': len(frozen['development']),
            'primary': [sum(row['metrics']['primary'][0] for row in completed),
                        sum(len(benchmark.references([case])[case['id']]) for case in frozen['development'])],
        }
        shared.write(directory/'baseline-summary.json', summary)
        cycle['artifact_hashes']['baseline-summary.json'] = shared.sha(directory/'baseline-summary.json')
        cycle.update(decision='baseline_only', reasons=['Development baseline only; coach and comparisons disabled'])
        shared.write(directory/'cycle.json', cycle)
    return cycle, error


def binding(cases):
    return {'cases': shared.fingerprint(cases), 'scoring_references': shared.fingerprint(benchmark.references(cases))}


def frozen_for(directory, development, commitments):
    policy = shared.read_json(POLICY)['baseline']
    largest = openrouter.reservation(policy['max_request_bytes'], policy['max_output_tokens'])
    reserved = largest * policy['max_agent_attempts']
    shared.require(reserved <= openrouter.dollar_value(policy['max_spend_usd'])
                   and policy['max_agent_attempts'] == 4*len(development), 'Baseline reservation or call limit changed')
    protocol = benchmark.initial_protocol()
    return {
        'version': coach.POLICY, 'mode': 'baseline', 'experiment': directory.name, 'simulated': False,
        'model': openrouter.MODEL, 'settings': {
            'base_url': openrouter.BASE_URL, 'project': None, 'timeout': 120,
            'temperature': 0.2, 'top_p': 1.0, 'max_tokens': policy['max_output_tokens'],
            'max_request_bytes': policy['max_request_bytes'], 'max_cost_usd': policy['max_spend_usd'],
            'routing': openrouter.routing(), 'api_gateway': openrouter.GATEWAY, 'underlying_provider': openrouter.PROVIDER,
        },
        'policy': {**policy, 'total': policy['max_agent_attempts'],
                   'max_reserved_tokens': policy['max_agent_attempts']*(policy['max_request_bytes']
                                         + policy['max_output_tokens']+openrouter.CHAT_TEMPLATE_ALLOWANCE)},
        'policy_sha256': shared.sha(POLICY), 'sources': sources(), 'test_receipt_sha256': test_receipt(),
        'history_sha256': shared.fingerprint([]), 'development': development, 'selection': [], 'selection_schedules': [[]],
        'holdout_schedule': [], 'holdout_investigations': 0, 'holdout_fingerprint': commitments['holdout']['cases'],
        'dataset_commitments': commitments, 'baseline': protocol, 'baseline_fingerprint': shared.fingerprint(protocol),
        'quality': evaluation.QUALITY, 'regressions': list(evaluation.REGRESSIONS), 'coach_instruction': coach.COACH,
        'coach_schema': coach.SCHEMA, 'conservative_total_usd': format(reserved, 'f'),
        'telemetry': {'mode': 'agent_lens', 'destination': outbox.SCOPE, 'schedule': 'after_local_seal',
                      'max_calls': 16, 'max_conversations': 4, 'max_spans': 32},
    }


def folder(path):
    directory = shared.folder(path)
    shared.require(directory.name.startswith(PREFIX), 'Use a new uncertainty baseline directory')
    return directory


def prepare(path):
    directory = folder(path)
    cases = {split: benchmark.generate(split) for split in SPLITS}
    all_ids = [case['id'].split('-', 1)[-1] for rows in cases.values() for case in rows]
    shared.require(len(all_ids) == len(set(all_ids)) == 12, 'Dataset splits must not overlap')
    commitments = {split: binding(rows) for split, rows in cases.items()}
    frozen = frozen_for(directory, cases['development'], commitments)
    directory.mkdir(exist_ok=False)
    shared.write(directory/'holdout-private.json', cases['holdout'])
    shared.write(directory/'frozen-private.json', frozen)
    shared.write(directory/'manifest.json', {'fingerprint': shared.fingerprint(frozen), 'created_at': utc_now(),
                 'holdout_commitment': frozen['holdout_fingerprint'],
                 'holdout_file_sha256': shared.sha(directory/'holdout-private.json')})
    shared.save_state(directory, {**shared.new_state(frozen), 'openrouter_spend': spend.initial()})
    return preflight(directory)


def preflight(path):
    directory, frozen, state = runtime.load(folder(path))
    shared.require(frozen == frozen_for(directory, frozen['development'], frozen['dataset_commitments'])
                   and binding(frozen['development']) == frozen['dataset_commitments']['development']
                   and state['selected'] == frozen['baseline_fingerprint'] and state['status'] == 'prepared'
                   and not state['attempts'] and not state['cycles'] and not any(state['counts'].values())
                   and state['openrouter_spend'] == spend.initial()
                   and not any((directory/name).exists() for name in ('run.lock', 'authorization.json', 'holdout.lock', 'STOP')),
                   'Baseline freeze or unused execution state changed')
    return {'status': 'prepared', 'fingerprint': shared.fingerprint(frozen),
            'experiment': directory.relative_to(shared.ROOT).as_posix(),
            'cases': [c['id'] for c in frozen['development']], 'baseline_protocol': frozen['baseline_fingerprint'],
            'model': frozen['model'], 'routing': frozen['settings']['routing'], 'policy': frozen['policy'],
            'conservative_total_usd': frozen['conservative_total_usd'], 'telemetry': frozen['telemetry'],
            'dataset_commitments': frozen['dataset_commitments'], 'test_receipt_sha256': frozen['test_receipt_sha256']}


runtime.VERSION, runtime.POLICY, runtime.sources = coach.POLICY, POLICY, sources
runtime.b, runtime.investigate, runtime.run_cycle = Hooks(), investigator.investigate, run_cycle
runtime.Transport, runtime.preflight = spend.Transport, preflight
adapter.preflight = preflight
runtime.check_backend = previous.old.check_backend

projection = isolated(reference_telemetry, 'prototype.incident_reference._uncertainty_telemetry')
projection.engine, projection.experience = SimpleNamespace(runtime=runtime), adapter.memory


def project(path):
    groups, excluded, omitted = projection.sealed_groups(path)
    state = shared.state_at(path)
    providers = {ref['attempt_id']: shared.read_json(path/ref['file']).get('provider', {}) for ref in state['attempts']}
    for _, payload in groups:
        for row in payload['records']:
            row['communication_events'].append(inference_event(providers[row['call']['call_id']]))
    return groups, excluded, omitted


def execute(path, fingerprint):
    directory, frozen, _ = runtime.load(folder(path))
    shared.require(fingerprint == shared.fingerprint(frozen), 'Exact uncertainty baseline fingerprint required')
    with execution_lock(directory):
        preflight(directory)
        backend = backend_for(frozen)
        scope = frozen['telemetry']
        key = outbox.verify_route(scope['destination'])
        route = openrouter.get_catalog_route()
        policy = frozen['policy']
        shared.require(policy['max_output_tokens'] <= route['max_completion_tokens'] and
                       policy['max_request_bytes']+policy['max_output_tokens']+openrouter.CHAT_TEMPLATE_ALLOWANCE
                       <= route['context_length'], 'Pinned route cannot support frozen limits')
        for case in frozen['development']:
            label = f"handoffforge-automatic-prototype-{directory.name}-01-development-{case['id']}"
            shared.require(not lens_export.query_spans(outbox.PROJECT, label, key), 'Forge already contains a baseline conversation')
        state = runtime.execute(directory, backend, approval=fingerprint)
        cycle = directory/'cycles'/'01'/'baseline-summary.json'
        summary = shared.read_json(cycle) if cycle.exists() else None
        seals = {name: shared.sha(directory/name) for name in ('state.json', 'state-seal.json')}
        traces = isolated_outbox(project).deliver(directory, scope['destination'], scope['max_calls'], scope['max_conversations'], seals)
        return {'status': state['status'], 'counts': state['counts'], 'spend': state['openrouter_spend'],
                'reason': state.get('stop_reason'), 'baseline': summary, 'telemetry': traces}
