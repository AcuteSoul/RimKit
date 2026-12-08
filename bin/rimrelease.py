#!/usr/bin/env python3
"""Old name of lib/rimkit/release.py (`rimkit` lists the commands); kept so old commands and imports work."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
if __name__ == "__main__":
    from rimkit.cli import run_module
    sys.exit(run_module("release", sys.argv[1:], prog="rimrelease.py"))
from rimkit import release as _module  # noqa: E402

sys.modules[__name__] = _module
