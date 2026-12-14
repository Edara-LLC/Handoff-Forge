"""Whole-run authorized, fail-closed sandbox. No operational review/selection writes."""
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from handoffforge.backends import CoreWeaveBackend, LiveBackend, json_response_format
from handoffforge.communication_cycle import sha
from handoffforge.contracts import require
from handoffforge.evidence import analyze_run, read_json, validate_dataset
from handoffforge.feedback_v3 import (load_records, contract_issue, review_issues, make_packet,
                                     record_identity, serialize_packet)
from handoffforge.feedback_v32 import enrich_context
from handoffforge.optimizer_v34 import controller as operational
from handoffforge.optimization import snapshot
from handoffforge.proposer_v31 import project_context
from handoffforge.proposer_v34 import INSTRUCTION, annotate_anchors, compile_proposal, schema
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT as ROOT, run_incident, RunFailed
from handoffforge.tracing import json_safe, token_usage, utc_now
from . import evaluation as ev

VERSION = 'sandbox-1.0'
WORK = ROOT / 'review/autonomy-20261203'
RECEIPT = WORK / 'tests.json'
CONFIG = ROOT / 'autonomy/policy.json'
ROOT_RUNS = ROOT / 'runs/sandbox'
GATES = {'token_ratio': 1.25, 'latency_ratio': 2.0}


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(json_safe(value), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def sources():
    return {**operational.sources(), **{str(p.resolve()): sha(p) for p in (ROOT/'autonomy').rglob('*')
            if p.is_file() and p.suffix in {'.py', '.json'} and '__pycache__' not in p.parts}}


def save_state(directory, state):
    write(Path(directory)/'state.json', state)
    write(Path(directory)/'state-seal.json', {'fingerprint': fingerprint(state)})


def run_checks():
    before = sources()
    results = []
    for label, directory in [('baseline', 'tests'), ('sandbox', 'autonomy/tests')]:
        command = [sys.executable, '-B', '-m', 'unittest', 'discover', '-s', directory, '-v']
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=1200)
        log = result.stdout + result.stderr
        path = WORK / (label + '-tests.log')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(log, encoding='utf-8')
        match = re.search(r'Ran (\d+) tests?', log)
        results.append({'command': command, 'returncode': result.returncode, 'count': int(match[1]) if match else 0,
                        'skips': int(m[1]) if (m := re.search(r'OK \(skipped=(\d+)\)', log)) else 0,
                        'log': str(path), 'log_sha256': sha(path)})
    receipt = {'version': VERSION, 'passed': all(r['returncode'] == 0 and r['count'] and not r['skips'] for r in results)
               and before == sources(), 'results': results, 'sources': before, 'source_fingerprint': fingerprint(before),
               'recorded_at': utc_now(), 'real_inference_calls': 0}
    write(RECEIPT, receipt)
    return receipt


def receipt():
    value = read_json(RECEIPT)
    require(value['passed'] is True and value['sources'] == sources(), 'Current complete offline receipt required')
    require(len(value['results']) == 2 and all(r['returncode'] == 0 and r['count'] > 0 and r['skips'] == 0
            and sha(r['log']) == r['log_sha256'] for r in value['results']), 'Offline log/receipt mismatch')
    return value


def location(directory):
    directory = Path(directory).resolve()
    require(directory.is_relative_to(ROOT_RUNS.resolve()) and directory != ROOT_RUNS.resolve(), 'Use an isolated runs/sandbox child')
    return directory


def validate_policy(policy):
    require(policy['version'] == VERSION and policy['permitted_change'] == 'one_role_append_max_1200', 'Unsupported sandbox policy')
    integer_keys = ['max_cycles', 'max_coach_attempts', 'max_agent_attempts', 'max_trials', 'max_evaluator_attempts',
                    'max_calibration_attempts', 'max_reserved_tokens', 'max_request_bytes', 'seconds', 'max_output_tokens']
    require(all(type(policy[k]) is int and policy[k] > 0 for k in integer_keys), 'Positive finite whole-run bounds required')
    require(policy['max_cycles'] <= 5 and policy['max_coach_attempts'] <= policy['max_cycles'], 'At most five cycles, one coach per cycle')
    require(policy['case_ids'] == read_json(operational.DEFAULT_CONFIG)['case_ids'], 'Retain the existing six development cases')
    require(policy['thresholds'] == GATES and policy['repetitions'] == 2, 'Frozen paired criteria/design required')
    require(policy['max_trials'] <= policy['max_cycles'] * 4 * len(policy['case_ids']), 'Unexpected trial exposure')
    require(policy['max_agent_attempts'] <= 4 * policy['max_trials'], 'Agent attempts exceed trial envelope')
    require(policy['max_output_tokens'] == 4096 and policy['max_request_bytes'] <= 100000 and policy['seconds'] <= 7200,
            'Request/time bounds exceed sandbox implementation limits')


def gold_status(value, payload):
    sig = ev.signature(value, payload)
    if payload['task'] == 'purpose':
        statuses = list(sig.values())
    else:
        statuses = list(sig['criteria'].values()) + list(sig['sweeps'].values())
        statuses += ['pass' if v == 'preserved' else 'uncertain' if v == 'uncertain' else 'fail' for v in sig['facts'].values()]
        if any(f[0] != 'citation_only_omission' for f in sig['failures']):
            statuses.append('fail')
    return 'uncertain' if 'uncertain' in statuses else 'fail' if 'fail' in statuses else 'pass'


def validate_gold(bundle, *, simulated=False):
    """Upfront external gold is a trust input, not a fabricated reviewer attestation."""
    require(bundle['version'] == VERSION and bundle['simulated'] is simulated, 'Calibration mode mismatch')
    require(bundle['reviewer'].strip() and bundle['method'].strip() and bundle['reviewed_at'].strip(), 'Independent gold provenance required')
    require(simulated or bundle['independently_reviewed'] is True, 'Independent review required before live qualification')
    if not simulated:
        require(not any(word in bundle['reviewer'].casefold() for word in ('synthetic', 'mock', 'ai-assisted')),
                'Synthetic/AI draft provenance is not independent gold')
        for sample in bundle['samples']:
            require('synthetic_gold_status' not in sample['payload'], 'Mock calibration labels cannot enter live evaluation')
    require(len(bundle['samples']) == 8 and len({s['id'] for s in bundle['samples']}) == 8, 'Eight unique calibration samples required')
    for task in ('purpose', 'investigation'):
        samples = [s for s in bundle['samples'] if s['payload']['task'] == task]
        require(len(samples) == 4 and {'pass', 'fail', 'uncertain'} <= {gold_status(s['gold'], s['payload']) for s in samples},
                'Gold must cover positive, negative and abstention cases in both tasks')
    paths = bundle['source_artifact_sha256']
    require(simulated or bool(paths), 'Actual calibration provenance required')
    for name, digest in paths.items():
        path = Path(name).resolve()
        require(path.is_relative_to((ROOT/'runs').resolve()) or path.is_relative_to((ROOT/'review').resolve()), 'Calibration source path outside evidence roots')
        require(path.is_file() and sha(path) == digest, 'Calibration source changed')
    if not simulated:
        for sample in bundle['samples']:
            bind_gold_sample(sample, paths)
    return bundle


def bind_gold_sample(sample, paths):
    """Freeze the reviewed payload/gold bytes, not just a reviewer-name claim."""
    for field, value in [('payload_file', 'payload'), ('gold_file', 'gold')]:
        path = Path(sample[field]).resolve()
        require(str(path) in paths and path.is_file() and sha(path) == paths[str(path)], 'Calibration sample lacks a protected file binding')
        require(read_json(path) == sample[value], 'Calibration sample differs from independently reviewed file')


def prepare(directory, policy_path=CONFIG, *, simulated=False, calibration_path=None):
    directory = location(directory)
    require(not directory.exists(), 'Preserve existing sandbox run; choose a new directory')
    policy = read_json(policy_path)
    validate_policy(policy)
    tested = receipt()
    seed_dir = ROOT / policy['seed_experiment']
    seed = operational.check(seed_dir)  # Existing V3.4 freeze/receipt still valid; never re-freeze it.
    require(seed['protocol'] == snapshot(seed['harness']), 'Seed parent mismatch')
    calibration = validate_gold(read_json(calibration_path), simulated=simulated) if calibration_path else None
    protected = {**seed['protected_files'], **{str(p.resolve()): sha(p) for p in seed_dir.rglob('*') if p.is_file()}}
    if calibration_path:
        protected[str(Path(calibration_path).resolve())] = sha(calibration_path)
        protected.update(calibration['source_artifact_sha256'])
    frozen = {'version': VERSION, 'simulated': simulated, 'policy': policy, 'sources': sources(),
              'test_receipt': tested, 'protected_files': protected, 'harness': seed['harness'],
              'seed_packet': seed['packet'],
              'cases': seed['cases'], 'answers': seed['answers'], 'annotations': seed['annotations'],
              'calibration': calibration, 'judge_instruction': ev.JUDGE_INSTRUCTION,
              'coach_instruction': INSTRUCTION + ' This experiment is an isolated sandbox: independent machine review and the whole-run owner policy govern sandbox trials; operational human-review restrictions are unchanged.',
              'model': seed['model'], 'settings': seed['settings'], 'gates': 'strict-semantic-paired-v1',
              'holdout': 'not_provisioned'}
    directory.mkdir(parents=True, exist_ok=False)
    write(directory/'frozen-private.json', frozen)
    write(directory/'manifest.json', {'version': VERSION, 'frozen_fingerprint': fingerprint(frozen), 'created_at': utc_now()})
    parent = fingerprint(snapshot(seed['harness']))
    write(directory/'versions'/f'{parent}.json', {'parent': None, 'harness': seed['harness'], 'protocol_fingerprint': parent, 'scope': 'sandbox'})
    save_state(directory, {'status': 'prepared', 'simulated': simulated, 'current': parent,
          'lineage': [parent], 'cycles': [], 'attempts': [], 'counts': {'coach': 0, 'agent': 0, 'evaluator': 0, 'calibration': 0, 'trials': 0},
          'reserved_tokens': 0, 'reported_tokens': 0, 'unknown_usage_attempts': 0, 'rollbacks': []})
    return directory


def check(directory):
    directory = location(directory)
    f = read_json(directory/'frozen-private.json')
    require(fingerprint(f) == read_json(directory/'manifest.json')['frozen_fingerprint'], 'Sandbox freeze changed')
    require(f['sources'] == sources() and f['test_receipt'] == receipt(), 'Sandbox source/test configuration changed')
    for name, digest in f['protected_files'].items():
        require(Path(name).is_file() and sha(name) == digest, 'Protected historical/evaluator evidence changed')
    require(f['harness'] == operational.check(ROOT/f['policy']['seed_experiment'])['harness'], 'Operational V1 changed')
    state = read_json(directory/'state.json')
    require(fingerprint(state) == read_json(directory/'state-seal.json')['fingerprint'], 'Sandbox state integrity changed')
    require(state['simulated'] is f['simulated'] and state['lineage'][0] == fingerprint(snapshot(f['harness']))
            and state['current'] in state['lineage'], 'Sandbox lineage identity changed')
    previous = None
    for version in state['lineage']:
        require(isinstance(version,str) and re.fullmatch('[a-f0-9]{64}',version), 'Unsafe sandbox version identifier')
        entry = read_json(directory/'versions'/f'{version}.json')
        require(entry['scope'] == 'sandbox' and entry['parent'] == previous and entry['protocol_fingerprint'] == version
                and fingerprint(snapshot(entry['harness'])) == version, 'Sandbox version/ancestry changed')
        previous = version
    require(len(state['attempts']) == state['counts']['coach'] + state['counts']['agent'] + state['counts']['evaluator'],
            'Attempt reservation journal mismatch')
    for index, attempt in enumerate(state['attempts'], 1):
        require(attempt['file'] == f'attempts/{index:04d}.json', 'Unsafe attempt record path')
        path = directory/attempt['file']
        require(path.is_file() and sha(path) == attempt['sha256'], 'Attempt request/response record changed')
        require(read_json(path)['attempt_id'] == attempt['attempt_id'], 'Attempt identity changed')
    for kind in ('coach','agent','evaluator','calibration','trials'):
        limit = f['policy']['max_trials' if kind == 'trials' else 'max_'+kind+'_attempts']
        require(type(state['counts'][kind]) is int and 0 <= state['counts'][kind] <= limit, 'Corrupt budget counter')
    for cycle in state['cycles']:
        seal = directory/'cycles'/f"{cycle['number']:02d}"/'seal.json'
        if seal.exists():
            for name, digest in read_json(seal).items():
                path = (seal.parent/name).resolve()
                require(path.is_relative_to(seal.parent.resolve()) and sha(path) == digest, 'Previous sandbox cycle seal changed')
    return f


def preflight(directory):
    f = check(directory)
    state = read_json(Path(directory)/'state.json')
    return {'frozen_fingerprint': fingerprint(f), 'simulated': f['simulated'], 'status': state['status'],
            'already_started': (Path(directory)/'run.lock').exists(), 'live_eligible': not f['simulated'] and f['calibration'] is not None,
            'calibration_present': f['calibration'] is not None, 'model_calls': 0, 'policy': f['policy'],
            'operational_selection': 'V1', 'remote_access_verified': False, 'holdout': f['holdout']}


class Stop(RuntimeError):
    pass


class Transport:
    """Persist reservations BEFORE dispatch; failed/uncertain attempts stay charged."""
    def __init__(self, backend, directory, frozen, state):
        self.backend, self.directory, self.f, self.state = backend, Path(directory), frozen, state
        self.deadline = time.monotonic() + frozen['policy']['seconds']
        self.cycle = 0
        self.halted = None

    def persist(self):
        save_state(self.directory, self.state)

    def stop(self, reason):
        self.halted = reason
        raise Stop(reason)

    def checkpoint(self):
        if self.halted or (self.directory/'STOP').exists():
            self.stop(self.halted or 'Owner emergency stop')
        if time.monotonic() >= self.deadline:
            self.stop('Whole-run time limit exhausted')

    def call(self, kind, role, messages, payload, response_schema=None):
        self.checkpoint()
        policy = self.f['policy']
        counter = 'evaluator' if kind == 'calibration' else kind
        if self.state['counts'][counter] >= policy[f'max_{counter}_attempts']:
            self.stop(counter + ' attempt budget exhausted')
        if kind == 'calibration' and self.state['counts']['calibration'] >= policy['max_calibration_attempts']:
            self.stop('Calibration attempt budget exhausted')
        request = {'model': self.backend.model, 'messages': messages, 'response_format': json_response_format(role, response_schema),
                   'max_tokens': policy['max_output_tokens'], 'temperature': self.f['settings']['temperature'], 'top_p': self.f['settings']['top_p']}
        size = len(json.dumps(request).encode('utf-8'))
        reserve = size + policy['max_output_tokens'] + 1024
        if size > policy['max_request_bytes'] or self.state['reserved_tokens'] + reserve > policy['max_reserved_tokens']:
            self.stop('Request-size/token-reservation budget exhausted')
        self.state['counts'][counter] += 1
        if kind == 'calibration':
            self.state['counts']['calibration'] += 1
        self.state['reserved_tokens'] += reserve
        number = len(self.state['attempts']) + 1
        name = f'attempts/{number:04d}.json'
        record = {'attempt_id': uuid4().hex, 'kind': kind, 'role': role, 'cycle': self.cycle,
                  'status': 'reserved', 'request': request, 'payload': payload, 'reserved_tokens': reserve,
                  'started_at': utc_now(), 'simulated': self.f['simulated']}
        write(self.directory/name, record)
        entry = {'file': name, 'attempt_id': record['attempt_id'], 'kind': kind, 'cycle': self.cycle,
                 'sha256': sha(self.directory/name)}
        self.state['attempts'].append(entry)
        self.persist()
        started = time.monotonic()
        original_timeout = getattr(self.backend, 'timeout', None)
        if original_timeout is not None:
            self.backend.timeout = min(original_timeout, max(.001, self.deadline-time.monotonic()))
        try:
            reply = self.backend.complete(role, messages, payload, response_schema=response_schema)
            record.update(status='returned', value=json_safe(reply.value), provider=json_safe(reply.attempt),
                          raw_content=reply.attempt.get('raw_content'), response_id=reply.response_id,
                          usage=json_safe(reply.usage), token_usage=token_usage(reply.usage))
            usage = record['token_usage']
            if usage['total_tokens'] is None:
                self.state['unknown_usage_attempts'] += 1
                self.halted = 'Missing usage; reservation retained and no further calls allowed'
            else:
                self.state['reported_tokens'] += usage['total_tokens']
                if usage['total_tokens'] > reserve:
                    self.halted = 'Provider usage exceeded conservative token reservation'
            return reply
        except BaseException as exc:
            key = getattr(self.backend, 'key', None)
            error = str(exc).replace(key, '[REDACTED]') if key else str(exc)
            record.update(status='failed', error_type=type(exc).__name__, error=error,
                          provider=json_safe(getattr(exc, 'attempt', {})))
            record['token_usage'] = token_usage(record['provider'].get('usage'))
            if record['token_usage']['total_tokens'] is None:
                self.state['unknown_usage_attempts'] += 1
            else:
                self.state['reported_tokens'] += record['token_usage']['total_tokens']
            self.halted = 'Transport failure; no retries'
            raise
        finally:
            if original_timeout is not None:
                self.backend.timeout = original_timeout
            record.update(ended_at=utc_now(), seconds=round(time.monotonic()-started, 6))
            write(self.directory/name, record)
            entry['sha256'] = sha(self.directory/name)
            self.persist()


class Agents:
    def __init__(self, transport):
        self.transport = transport
        self.name, self.model = transport.backend.name, transport.backend.model
        self.is_model, self.supports_schema = transport.backend.is_model, True
        self.configuration = transport.f['settings']

    def complete(self, role, messages, payload, *, response_schema=None):
        return self.transport.call('agent', role, messages, payload, response_schema)


def judge(transport, payload, *, calibration=False):
    values = []
    for reviewer in ('A', 'B'):
        instruction = transport.f['judge_instruction'] + (' Check evidence before claims.' if reviewer == 'A' else ' Check claims against evidence independently.')
        messages = [{'role': 'system', 'content': instruction}, {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
        reply = transport.call('calibration' if calibration else 'evaluator', 'sandbox_judge', messages, payload, ev.schema(payload))
        values.append(ev.validate(reply.value, payload))
        transport.checkpoint()
    return ev.agreed(values, payload)


def calibrate(transport):
    bundle = transport.f['calibration']
    require(bundle is not None, 'No independently reviewed gold: live autonomous selection is blocked')
    validate_gold(bundle, simulated=transport.f['simulated'])
    rows = []
    for sample in bundle['samples']:
        result = judge(transport, sample['payload'], calibration=True)
        passed = ev.signature(result, sample['payload']) == ev.signature(sample['gold'], sample['payload'])
        rows.append({'id': sample['id'], 'passed': passed})
        write(transport.directory/'calibration-result.json', {'rows': rows, 'passed': False, 'simulated': transport.f['simulated']})
        require(passed, 'Independent evaluator failed frozen calibration; stop before proposals')
    write(transport.directory/'calibration-result.json', {'rows': rows, 'passed': True, 'simulated': transport.f['simulated'],
          'limit': 'Small upfront screen, not a guarantee of semantic truth or unseen generalization'})


def feedback(f, harness, observed):
    parent = fingerprint(snapshot(harness))
    records, issues, reviews = [], [], {}
    public = {case['id']: case for case in validate_dataset()[0]}
    for row in observed:
        actual = load_records(row['run_dir'], public, parent)
        records += actual
        issues += [value for r in actual if (value := contract_issue(r))]
        if row['analysis'].get('review'):
            detail = row['analysis']['review']
            issues += review_issues(actual, detail, f['annotations'][row['case_id']])
            reviews[row['analysis']['run_id']] = detail
    if not observed:
        require(parent == f['seed_packet']['parent_protocol_fingerprint'], 'No actual observations of this sandbox parent')
        return copy.deepcopy(f['seed_packet'])
    base, _ = make_packet(snapshot(harness), records, issues, max_groups=10, byte_cap=65536)
    packet, _ = project_context(base, harness, byte_cap=49152)
    packet, _ = enrich_context(packet, records, {'rubric_reviews': reviews}, byte_cap=49152)
    packet['controls'] = sorted(packet['controls'], key=lambda item: json.dumps(item, sort_keys=True))
    return annotate_anchors(packet)


def drafts(directory, cycle, rows):
    decision = cycle.get('decision', 'rejected')
    technical = {'review_format_version': 'sandbox-1.0', 'reviewer': 'Machine evaluation draft; not human-confirmed',
                 'verdict': 'uncertain', 'human_confirmation_recorded': False, 'sandbox_cycle': cycle,
                 'rubric_reviews': {r['analysis']['run_id']: r['analysis'].get('review') for r in rows},
                 'operational_selection': 'V1', 'sandbox_decision': decision}
    write(directory/'HUMAN_REVIEW_DRAFT.json', technical)
    lines = ['# Sandbox cycle — human review draft', '',
             '**Simulated; no real improvement established.**' if cycle['simulated'] else '**Machine judgments; no human approval recorded.**',
             '', 'Sandbox decision: ' + decision + '. Operational V1 is unchanged.', '',
             '| Case | Repetition | Arm | Completed | Correct label | Explanation |', '|---|---:|---|---|---|---|']
    for row in rows:
        a = row['analysis']; m = a['metrics']
        lines.append(f"| {row['case_id']} | {row['repetition']} | {row['arm']} | {a['run_status']} | {m['diagnosis_category_correct']} | {m['explanation_sufficiency']} |")
    lines += ['', 'Decision evidence:', *['- '+reason for reason in cycle.get('reasons', [])],
              '', 'Full proposal, independent judgments, actual traces and metric comparisons are saved alongside this draft. Failed/missing investigations remain in the frozen planned denominator. No validated unseen holdout was evaluated.']
    (directory/'HUMAN_REVIEW_SIMPLE.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')


def run(directory, backend, *, authorized=False, binding=None):
    directory = location(directory)
    f = check(directory)
    require(authorized and binding == fingerprint(f), 'Explicit exact-fingerprint whole-run owner authorization required')
    require(bool(backend.is_model) is not f['simulated'] and backend.model == f['model'], 'Backend execution mode/model mismatch')
    require(isinstance(backend, CoreWeaveBackend) if not f['simulated'] else not isinstance(backend, LiveBackend),
            'Live runs require the CoreWeave backend; mock runs cannot dispatch a live backend')
    require(getattr(backend, 'configuration', f['settings']) == f['settings'], 'Backend frozen settings mismatch')
    require(f['calibration'] is not None, 'Live/complete sandbox execution needs frozen independent calibration; no calls made')
    # Once-only full-run authorization. There is deliberately no resume/reset/retry interface.
    with (directory/'run.lock').open('x', encoding='utf-8') as stream:
        stream.write(utc_now())
    write(directory/'owner-authorization.json', {'binding': binding, 'policy': f['policy'], 'scope': 'sandbox_only',
          'simulated': f['simulated'], 'explicit_whole_run_authorization': True, 'recorded_at': utc_now(),
          'note': 'Not operational promotion or independent human review'})
    state = read_json(directory/'state.json')
    require(state['status'] == 'prepared', 'Sandbox has already started')
    state['status'] = 'running'
    transport = Transport(backend, directory, f, state)
    observed = []
    try:
        calibrate(transport)
        for number in range(1, f['policy']['max_cycles']+1):
            check(directory)
            transport.checkpoint()
            transport.cycle = number
            parent = state['current']
            harness = read_json(directory/'versions'/f'{parent}.json')['harness']
            require(parent == fingerprint(snapshot(harness)), 'Sandbox parent version changed')
            cycle_dir = directory/'cycles'/f'{number:02d}'
            cycle_dir.mkdir(parents=True, exist_ok=False)
            cycle = {'number': number, 'parent': parent, 'simulated': f['simulated'], 'decision': 'rejected', 'reasons': [], 'trials': [], 'planned_trials': 0}
            state['cycles'].append(cycle)
            transport.persist()
            rows = []
            try:
                packet = feedback(f, harness, observed)
                write(cycle_dir/'coach-packet.json', packet)
                messages = [{'role': 'system', 'content': f['coach_instruction']}, {'role': 'user', 'content': serialize_packet(packet)}]
                proposal = transport.call('coach', 'protocol_proposer', messages, packet, schema(packet))
                write(cycle_dir/'proposal-call.json', {'raw_content': proposal.attempt.get('raw_content'), 'value': proposal.value,
                      'response_id': proposal.response_id, 'usage': proposal.usage, 'simulated': f['simulated']})
                transport.checkpoint()
                require(isinstance(proposal.attempt.get('raw_content'), str), 'Exact original coach content required')
                require(json.loads(proposal.attempt['raw_content']) == proposal.value, 'Raw/parsed proposal mismatch')
                candidate = compile_proposal(proposal.attempt['raw_content'], packet, harness)
                write(cycle_dir/'candidate.json', candidate)
                require(not candidate['advisory_review_flags'], 'Placeholder proposal requires rejection in autonomous policy')
                purpose = judge(transport, ev.purpose_payload(packet, candidate, f['annotations']))
                write(cycle_dir/'purpose-assessment.json', purpose)
                require(ev.purpose_pass(purpose), 'Independent proposal-purpose assessment failed or uncertain')
                schedule = operational.design(f['policy']['case_ids'], seed=f['policy']['seed']+number)['schedule']
                cycle['planned_trials'] = len(schedule)
                write(cycle_dir/'schedule.json', schedule)
                for index, entry in enumerate(schedule, 1):
                    transport.checkpoint()
                    if state['counts']['trials'] >= f['policy']['max_trials']:
                        transport.stop('Investigation trial budget exhausted')
                    state['counts']['trials'] += 1
                    trial = {**entry, 'index': index, 'run_dir': None, 'status': 'started'}
                    cycle['trials'].append(trial)
                    transport.persist()
                    trial_root = cycle_dir/'trials'/f'{index:02d}'
                    try:
                        result = run_incident(f['cases'][entry['case_id']], Agents(transport), trial_root,
                                              harness if entry['arm'] == 'baseline' else candidate['harness'])
                        run_dir = Path(result['output_dir'])
                    except RunFailed as exc:
                        run_dir = Path(exc.run_dir)
                    trial.update(run_dir=str(run_dir), status=read_json(run_dir/'state.json')['status'])
                    transport.persist()
                    annotation, answer = f['annotations'][entry['case_id']], f['answers'][entry['case_id']]
                    a = analyze_run(run_dir, answer, annotation)
                    events = [json.loads(l) for l in (run_dir/'trace.jsonl').read_text(encoding='utf-8').splitlines()]
                    row = {**entry, 'run_dir': str(run_dir), 'analysis': a, 'calls': [e['payload'] for e in events if e['event'] in {'model_response','model_call_failed'}],
                           'judge_agreement': False, 'sweeps': {}}
                    rows.append(row)  # Preserve operational failures even if evaluation cannot run.
                    write(cycle_dir/'evaluation-private.json', {'rows': rows})
                    transport.checkpoint()
                    if a['run_status'] == 'completed':
                        payload = ev.run_payload(f['cases'][entry['case_id']], annotation, read_json(run_dir/'result.json'))
                        judgment = judge(transport, payload)
                        detail = ev.review(judgment, payload, a['run_id'])
                        row.update(analysis=analyze_run(run_dir, answer, annotation, detail), judge_agreement=True, sweeps=judgment['sweeps'])
                    write(cycle_dir/'evaluation-private.json', {'rows': rows})
                assessment = ev.gates(rows, schedule, f['policy']['thresholds'], candidate['proposal']['prediction']['metric_id'])
                cycle.update(assessment=assessment, reasons=assessment['reasons'])
                observed = rows
                if assessment['passed']:
                    # Stop, history, data and version checks occur again before the sandbox-only commit.
                    transport.checkpoint()
                    check(directory)
                    require(candidate['parent_protocol_fingerprint'] == parent, 'Candidate parent changed')
                    selected = candidate['protocol_fingerprint']
                    write(directory/'versions'/f'{selected}.json', {'parent': parent, 'harness': candidate['harness'],
                          'protocol_fingerprint': selected, 'scope': 'sandbox', 'cycle': number})
                    cycle.update(decision='selected', selected=selected)
                    state['current'] = selected
                    state['lineage'].append(selected)
                else:
                    cycle['selected'] = parent
            except Stop as exc:
                cycle['reasons'].append(str(exc))
                raise
            except (ValueError, KeyError, TypeError) as exc:
                cycle['reasons'].append(type(exc).__name__ + ': ' + str(exc))
                cycle['selected'] = parent
                # No real selected-parent issues is a valid stop, never a manufactured defect.
                if 'Selected-parent' in str(exc) or 'No actual observations' in str(exc):
                    cycle['no_observed_weakness'] = True
            finally:
                if rows:
                    observed = rows
                if (cycle_dir/'schedule.json').exists() and 'assessment' not in cycle:
                    cycle['assessment'] = ev.gates(rows, read_json(cycle_dir/'schedule.json'), f['policy']['thresholds'], candidate['proposal']['prediction']['metric_id'])
                write(cycle_dir/'cycle.json', cycle)
                drafts(cycle_dir, cycle, rows)
                write(cycle_dir/'seal.json', {p.relative_to(cycle_dir).as_posix(): sha(p) for p in cycle_dir.rglob('*') if p.is_file() and p.name != 'seal.json'})
                transport.persist()
            if cycle.get('no_observed_weakness'):
                break
        state['status'] = 'completed'
    except BaseException as exc:
        if state['cycles']:
            last = state['cycles'][-1]
            if last['decision'] == 'selected' and not (directory/'cycles'/f"{last['number']:02d}"/'seal.json').exists():
                state['rollbacks'].append({'from': state['current'], 'to': last['parent'], 'reason': 'Incomplete cycle audit commit'})
                state['current'] = last['parent']
                if state['lineage'][-1] != last['parent']:
                    state['lineage'].pop()
                last['decision'] = 'rolled_back_incomplete_audit'
        state.update(status='stopped', stop_reason=type(exc).__name__ + ': ' + str(exc))
    finally:
        state['ended_at'] = utc_now()
        transport.persist()
    return state


def rollback(directory, target, reason):
    directory = location(directory)
    check(directory)
    state = read_json(directory/'state.json')
    require(state['status'] != 'running' and reason.strip(), 'Stop a running sandbox before rollback; provide reason')
    require(target in state['lineage'] and target != state['current'], 'Rollback target must be a prior sandbox version')
    current = state['current']
    while current != target:
        current = read_json(directory/'versions'/f'{current}.json')['parent']
        require(current is not None, 'Target is not an ancestor of current sandbox selection')
    state['rollbacks'].append({'from': state['current'], 'to': target, 'reason': reason, 'recorded_at': utc_now()})
    state['current'] = target
    save_state(directory, state)
    return {'sandbox_selected': target, 'operational_selected': 'V1', 'inference_calls': 0}
