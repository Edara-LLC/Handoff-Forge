"""Operate the fault-tolerant prototype under its own once-only fingerprint."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from .experiment import runtime


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    name = 'prototype._resilient_demo_cli' if args and args[0]=='demo' else 'prototype.resilient._cli_runtime'
    spec = spec_from_file_location(name,ROOT/'prototype/cli.py')
    cli = module_from_spec(spec)
    spec.loader.exec_module(cli)
    cli.e = runtime
    return cli.main(args)


if __name__ == '__main__':
    raise SystemExit(main())
