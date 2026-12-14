"""Prepare, verify and operate the isolated structured handoff experiment."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from handoffforge.environment import load_env
from handoffforge.live_cycle import make_backend
from handoffforge.protocol import fingerprint
from . import experiment as e


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    for name in ('prepare','preflight','demo','run','stop','rollback','holdout-plan','holdout','forge-plan','forge-export'):
        sub=commands.add_parser(name)
        sub.add_argument('--experiment',type=Path,required=True)
        if name in {'run','holdout','forge-export'}:
            marker={'run':'APPROVE-FROZEN-PROTOTYPE','holdout':'APPROVE-FINAL-HOLDOUT','forge-export':'APPROVE-FORGE-EXPORT'}[name]
            sub.add_argument('--approve',required=True,choices=[marker]);sub.add_argument('--fingerprint',required=True)
        if name=='rollback': sub.add_argument('--to',required=True)
        if name.startswith('forge-'):
            sub.add_argument('--group',required=True,help='Cycle and record, for example 01/coach or 01/comparison/01')
            sub.add_argument('--project',required=True)
            sub.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        path=e.folder(args.experiment)
        if args.command=='prepare':
            result=e.preflight(e.prepare(path))
        elif args.command=='preflight':
            result=e.preflight(path)
            _,f,_=e.load(path)
            if not f['simulated']:
                load_env(ROOT/'.env');e.check_backend(make_backend(f),f)
            result['configuration_checked_locally']=not f['simulated']
        elif args.command=='demo':
            from .tests.fixture import MockBackend
            e.prepare(path,simulated=True,cycles=2)
            _,f,_=e.load(path)
            state=e.execute(path,MockBackend(f),approval=fingerprint(f))
            result=summary(state)
        elif args.command=='stop':
            e.load(path);e.exclusive(path/'STOP')
            final=path/'final-holdout'
            if final.is_dir() and not (final/'STOP').exists():e.exclusive(final/'STOP')
            result={'stop_requested':True}
        elif args.command=='rollback':
            result=summary(e.rollback(path,args.to))
        elif args.command in {'forge-plan','forge-export'}:
            from . import forge
            if args.command=='forge-plan':
                bundle=forge.projection(path,args.group);output=args.output.resolve()
                e.require(output.is_relative_to((ROOT/'review').resolve()) and not output.exists(),'Use a new review output file')
                e.write(output,bundle)
                result={'projection':str(output),'max_inference_calls':0,'remote_verified':False,
                        'export_fingerprint':fingerprint({'projection':bundle['binding'],'project':args.project})}
            else:
                load_env(ROOT/'.env');result=forge.export(path,args.group,args.project,args.output,approval=args.fingerprint)
        else:
            _,f,state=e.load(path)
            e.require(not f['simulated'],'Use only offline fixtures for synthetic experiments')
            if args.command=='holdout-plan':
                e.require(state['status']=='completed' and state['selected']!=f['baseline_fingerprint'] and not (path/'holdout.lock').exists(),
                          'An unused holdout plan requires a completed run with a selected descendant')
                tries=4*f['holdout_investigations']
                result={'holdout_binding':e.holdout_binding(f,state),'max_agent_attempts':tries,'max_coach_attempts':0,
                        'selected':state['selected'],'max_requested_output_tokens':tries*f['policy']['max_output_tokens'],
                        'seconds':f['policy']['seconds']}
            else:
                load_env(ROOT/'.env');backend=make_backend(f)
                if args.command=='run':
                    result=summary(e.execute(path,backend,approval=args.fingerprint))
                else:
                    result=e.evaluate_holdout(path,backend,approval=args.fingerprint)
        print(json.dumps(result,indent=2))
        return 0
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
        print('Prototype stopped: '+str(error),file=sys.stderr)
        return 1


def summary(state):
    return {k:state[k] for k in ('status','simulated','lineage','counts','selected','cycles','reported_tokens','unknown_usage_attempts','stop_reason') if k in state}


if __name__=='__main__':
    raise SystemExit(main())
