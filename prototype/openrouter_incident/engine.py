"""Reuse the frozen universal controller with role-aware live coach packets."""
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coach_context import cli as replay, context as correction
from prototype.incident import engine as helpers
from prototype.incident_reference import interface, persistence
from prototype.openrouter import coach as openrouter_replay
from prototype.universal import engine as original, evaluation, experience
from prototype.universal_continuation import cli as continuation
from . import spend

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT / 'review/openrouter-incident-20261212'
EXPERIMENT = shared.ROOT_RUNS / 'incident-universal-openrouter-five-cycle-20261212'
RECEIPT = REVIEW / 'OFFLINE_TEST_RECEIPT.json'
SEED = REVIEW / 'SEED_PRIVATE.json'
DEADLINE_SECONDS = 3600
CAP = '1.00'
ORIGIN = continuation.engine.runtime.folder(replay.ORIGIN)
TASK = original.TASK
context = helpers.isolated(correction, 'prototype.coach_context._openrouter_incident_context')
engine = helpers.isolated(original, 'prototype.universal._openrouter_incident_engine')
adapter, runtime = engine.adapter, engine.runtime


def historical():
    proof, _, history, _, _ = replay.checked_archive()
    directory, frozen, state = replay.runtime.load(openrouter_replay.ORIGIN)
    shared.require(shared.fingerprint(frozen) == openrouter_replay.ORIGIN_FINGERPRINT
                   and state['status'] == 'completed' and state['counts'] == {'coach': 1, 'agent': 0}
                   and state['selected'] == proof['selected'], 'The latest sealed coach-only run changed')
    row = shared.read_json(directory / 'cycles/01/coach-experience.json')
    shared.require(row['attempt_id'] == state['attempts'][0]['attempt_id']
                   and row['evidence_origin'] == 'genuine_execution' and row['admission'] == 'rejected',
                   'The latest coach-only admission record is not bound to the sealed attempt')
    # Only the policy label is normalized for memory retrieval. The original row and attempt stay sealed.
    return [*history, {**row, 'policy': TASK.POLICY, 'source_policy': row['policy']}]


def sources():
    paths = sorted(PACKAGE.rglob('*.py'))
    return {**openrouter_replay.sources(),
            **{path.relative_to(shared.ROOT).as_posix(): shared.sha(path) for path in paths}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['source_fingerprint'] == shared.fingerprint(sources()) and receipt['passed'] > 0
                   and receipt['failures'] == receipt['errors'] == 0, 'Incident OpenRouter test receipt changed')
    for name, digest in receipt['logs'].items():
        path = (RECEIPT.parent / name).resolve()
        shared.require(path.parent == RECEIPT.parent and shared.sha(path) == digest, 'Offline test log changed')
    return shared.sha(RECEIPT)


def record(directory, frozen, attempt, cycle, policy):
    row = experience.record(directory, frozen, attempt, cycle, policy)
    if not attempt:
        return row
    saved = shared.read_json(directory / attempt['file'])
    value = saved.get('value') or {}
    packet = saved['payload']
    ref = value.get('target_example_ref')
    target = packet['allowed_targets'].get(ref) if isinstance(ref, str) else None
    if target:
        role = target['role']
        steps = value.get('amendment')
        append = (steps['decision_step'] + ' ' + steps['report_step'] if isinstance(steps, dict)
                  and all(isinstance(steps.get(k), str) and steps[k] for k in ('decision_step', 'report_step')) else None)
        row.update(role=role, append=append, target_example_ref=ref,
                   parent_role_instruction=shared.fingerprint(packet['instructions'][role]),
                   supporting_development_evidence=[entry for entry in packet['examples']
                                                    if entry['id'] == target['development_example_ref'] and entry['role'] == role])
    return row


def messages(system, packet):
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(packet, ensure_ascii=False)}]


def request_size(task, packet, frozen):
    return len(openrouter.request_body('prototype_coach', messages(frozen['coach_instruction'], packet),
                                       context.schema(task, packet), frozen['settings']))


context.request_size = request_size
runtime_dispatch = runtime.transport_call


def dispatch(transport, kind, role, system, payload, schema):
    if kind == 'coach':
        schema = context.schema(TASK, payload)
    return runtime_dispatch(transport, kind, role, system, payload, schema)


class CoachHooks(engine.DualCoachHooks):
    COACH = context.COACH

    def curate(self, observations, instructions):
        folder = engine.FOLDER.get()
        history, _, frozen = adapter.CONTEXT.get()
        readiness = evaluation.structural(experience.rows_at(folder, 'development'), frozen['development'])
        shared.write(folder / 'qualification.json', readiness)
        shared.write(folder / 'performance-readiness.json', interface.qualify(observations))
        if not readiness['passed']:
            return {'examples': [], 'structural_readiness': 'failed'}
        return context.packet(TASK, observations, instructions, history, frozen)

    def compile_edit(self, value, packet, raw):
        history, _, _ = adapter.CONTEXT.get()
        return context.compile_edit(TASK, value, packet, raw, history)


def frozen_for(directory):
    _, old, _ = continuation.engine.runtime.load(ORIGIN)
    proof, parent, _, _, _ = replay.checked_archive()
    seed = historical()
    shared.require(shared.read_json(SEED) == seed and len(seed) == 7, 'Genuine incident history differs from the saved seed')
    policy = {**old['policy'], 'seconds': DEADLINE_SECONDS, 'max_spend_usd': CAP,
              'spend_reservation': 'exact UTF-8 wire bytes + 1024 template tokens + requested output at capped rates'}
    settings = {**openrouter_replay.configure(old['settings'], policy['max_request_bytes']), 'max_cost_usd': CAP}
    shared.require(len(old['development']) == 6 and len(old['selection']) == 4
                   and policy['cycles'] == policy['max_coach_attempts'] == 5
                   and policy['max_agent_attempts'] == 440 and policy['total'] == 445
                   and len(old['selection_schedules']) == 5
                   and all(len(schedule) == 16 and len({(r['case'],r['arm'],r['repetition']) for r in schedule}) == 16
                           for schedule in old['selection_schedules'])
                   and old['quality'] == evaluation.QUALITY and old['regressions'] == list(evaluation.REGRESSIONS),
                   'Incident schedule, call limits or evaluation changed')
    return {**old, 'experiment': directory.name, 'model': openrouter.MODEL, 'settings': settings,
            'policy': policy, 'sources': sources(), 'test_receipt_sha256': test_receipt(),
            'baseline': parent, 'baseline_fingerprint': shared.fingerprint(parent),
            'history_sha256': shared.fingerprint(seed), 'historical_origin': proof,
            'openrouter_smoke_receipt_sha256': openrouter_replay.verified_smoke(),
            'coach_instruction': context.COACH, 'coach_schema': context.schema(TASK, {'allowed_targets': {}}),
            'dynamic_coach_schema': 'one role-specific target enum per live development packet'}


def prepare(path):
    directory = shared.folder(path)
    frozen = frozen_for(directory)
    directory.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(ORIGIN / 'holdout-private.json', directory / 'holdout-private.json')
    shared.write(directory / 'frozen-private.json', frozen)
    shared.write(directory / 'manifest.json', {'fingerprint': shared.fingerprint(frozen), 'created_at': utc_now(),
                 'holdout_commitment': frozen['holdout_fingerprint'], 'holdout_file_sha256': shared.sha(directory / 'holdout-private.json')})
    shared.save_state(directory, {**shared.new_state(frozen), 'openrouter_spend': spend.initial()})
    return directory


def check_backend(backend, frozen):
    shared.require(not frozen['simulated'] and isinstance(backend, openrouter.OpenRouterBackend)
                   and backend.model == frozen['model'] and backend.configuration == frozen['settings'],
                   'Live backend differs from the exact OpenRouter freeze')


def preflight(path):
    report = adapter.preflight(path)
    directory, frozen, state = runtime.load(path)
    shared.require(frozen == frozen_for(directory) and not (directory / persistence.PROGRESS).exists()
                   and state['openrouter_spend'] == spend.initial(), 'Freeze or initial cost ledger changed')
    return {**report, 'development_cases_per_cycle': len(frozen['development']),
            'selection_cases': len(frozen['selection']), 'selection_repetitions_per_arm': 2,
            'holdout_execution': False, 'routing': frozen['settings']['routing'],
            'spend_cap_usd': frozen['policy']['max_spend_usd'], 'history_sha256': frozen['history_sha256']}


adapter.sources, adapter.test_receipt, adapter.POLICY, adapter.SEED = sources, test_receipt, continuation.engine.adapter.POLICY, SEED
adapter.memory = SimpleNamespace(POLICY=TASK.POLICY, historical=historical, record=record, measurements=experience.measurements)
runtime.sources, runtime.POLICY = sources, adapter.POLICY
runtime.b, runtime.Transport, runtime.transport_call = CoachHooks(), spend.Transport, dispatch
runtime.prepare, runtime.preflight, runtime.check_backend = prepare, preflight, check_backend
