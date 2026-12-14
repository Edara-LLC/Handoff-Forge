"""python -B -m autonomy.cli ...; separate whole-run sandbox authority only."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from handoffforge.environment import load_env
from handoffforge.live_cycle import make_backend
from . import controller as c


def main(argv=None):
    parser = argparse.ArgumentParser(description='Isolated bounded autonomous communication sandbox')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('check')
    p = sub.add_parser('demo', help='Synthetic offline two-cycle demonstration; zero live calls')
    p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--policy', type=Path, default=c.CONFIG)
    p.add_argument('--calibration', type=Path)
    p = sub.add_parser('preflight')
    p.add_argument('--run', type=Path, required=True)
    p = sub.add_parser('run', help='Once-only whole sandbox run, requires exact owner-authorized fingerprint')
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--approve-sandbox-run', choices=['APPROVE-FROZEN-SANDBOX'], required=True)
    p.add_argument('--fingerprint', required=True)
    p = sub.add_parser('stop', help='Signal stop before next call/selection; in-flight HTTP ends at its timeout')
    p.add_argument('--run', type=Path, required=True)
    p = sub.add_parser('rollback')
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--to', required=True)
    p.add_argument('--reason', required=True)
    p = sub.add_parser('calibration-template', help='Unapproved empty gold-review template, no invented records or reviewer')
    p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            result = c.run_checks()
            print(json.dumps({k:v for k,v in result.items() if k!='sources'}, indent=2))
            return 0 if result['passed'] else 1
        if args.command == 'prepare':
            result = c.preflight(c.prepare(args.output, args.policy, calibration_path=args.calibration))
        elif args.command == 'preflight':
            result = c.preflight(args.run)
        elif args.command == 'demo':
            from .demo import demonstrate
            result = demonstrate(args.output)
        elif args.command == 'run':
            frozen = c.check(args.run)
            c.require(not frozen['simulated'], 'Use demo for simulated execution')
            c.require(frozen['calibration'] is not None, 'Independent calibration not frozen; zero live calls allowed')
            c.require(args.fingerprint == c.fingerprint(frozen), 'Wrong authorization fingerprint')
            load_env(ROOT/'.env')
            result = c.run(args.run, make_backend(frozen), authorized=True, binding=args.fingerprint)
        elif args.command == 'stop':
            directory = c.location(args.run)
            c.check(directory)
            with (directory/'STOP').open('x', encoding='utf-8') as stream:
                stream.write('Owner emergency stop\n')
            result = {'stop_requested': True, 'inference_calls': 0}
        elif args.command == 'rollback':
            result = c.rollback(args.run, args.to, args.reason)
        else:
            path = args.output.resolve()
            c.require(path.is_relative_to(ROOT) and not path.exists(), 'Use a new workspace template path')
            result = {'version': c.VERSION, 'simulated': False, 'independently_reviewed': False,
                      'reviewer': '', 'method': '', 'reviewed_at': '', 'source_artifact_sha256': {},
                      'samples': [{'id': f'{task}-{index}', 'payload_file': '', 'gold_file': '', 'payload': None, 'gold': None}
                                  for task in ['purpose','investigation'] for index in range(1,5)],
                      'instructions': 'Supply eight independently reviewed, source-bound historical samples. Four per task, including pass/fail/uncertain. No gold or reviewer is supplied by the controller. Freeze before new proposals.'}
            c.write(path, result)
        print(json.dumps({k:v for k,v in result.items() if k not in {'attempts','cycles'}}, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        print('Sandbox stopped: '+str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
