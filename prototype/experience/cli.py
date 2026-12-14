"""Operate the experience-aware protocol under a new, once-only fingerprint."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from .experiment import runtime


def main(argv=None):
    # Existing CLI reused in a separate namespace for preflight, run, stop and holdout.
    args = list(sys.argv[1:] if argv is None else argv)
    # The demo reuses the original explicitly synthetic fixture. Forge uses the
    # revision adapter, with exactly the same authorization gates as the original.
    module_name = 'prototype._experience_demo_cli' if args and args[0] == 'demo' else 'prototype.experience._cli_runtime'
    spec = spec_from_file_location(module_name, ROOT/'prototype/cli.py')
    cli = module_from_spec(spec)
    spec.loader.exec_module(cli)
    cli.e = runtime
    return cli.main(args)


if __name__ == '__main__':
    raise SystemExit(main())
