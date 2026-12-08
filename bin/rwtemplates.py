#!/usr/bin/env python3
"""Old name of lib/rimkit/template.py (`rimkit` lists the commands); kept so old commands and imports work."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
if __name__ == "__main__":
    from rimkit.cli import run_module
    sys.exit(run_module("template", sys.argv[1:], prog="rwtemplates.py"))
from rimkit import template as _module  # noqa: E402

sys.modules[__name__] = _module
