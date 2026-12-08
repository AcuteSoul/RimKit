"""Shared, stdlib-only resolution of external tools and scratch locations.

Every RimKit command resolves the .NET host, ILSpy and its scratch root here,
so one environment variable changes them for all tools.

Order for executables: explicit variable, the historical ``~/.dotnet`` layout,
then ``PATH``.  When nothing exists the ``~/.dotnet`` path is returned so the
caller's error names a concrete location.
"""

import os
from pathlib import Path
import shutil


def _home():
    return Path(os.path.expanduser("~"))


def dotnet():
    """Path of the .NET host: RIMKIT_DOTNET, ~/.dotnet/dotnet, then PATH."""
    explicit = os.environ.get("RIMKIT_DOTNET")
    if explicit:
        return str(Path(explicit).expanduser())
    legacy = _home() / ".dotnet/dotnet"
    if legacy.exists():
        return str(legacy)
    return shutil.which("dotnet") or str(legacy)


def dotnet_root():
    """DOTNET_ROOT for framework-dependent tools such as ilspycmd."""
    explicit = os.environ.get("DOTNET_ROOT")
    if explicit:
        return explicit
    return str(Path(os.path.realpath(dotnet())).parent)


def ilspycmd():
    """Path of ilspycmd: RIMKIT_ILSPYCMD, ~/.dotnet/tools/ilspycmd, then PATH."""
    explicit = os.environ.get("RIMKIT_ILSPYCMD")
    if explicit:
        return Path(explicit).expanduser()
    legacy = _home() / ".dotnet/tools/ilspycmd"
    if legacy.exists():
        return legacy
    found = shutil.which("ilspycmd")
    return Path(found) if found else legacy


def ilspy_env():
    return {**os.environ, "DOTNET_ROOT": dotnet_root(), "DOTNET_ROLL_FORWARD": "Major"}


# Historical fixed roots stay accepted so existing reports and tests keep working.
LEGACY_SCRATCH = (
    Path("/tmp/opencode/rimkit-a4-a6"),
    Path("/tmp/opencode/rimkit-a8-a9"),
    Path("/tmp/opencode/rimkit-a7-pre-embeddings"),
    Path("/tmp/opencode/rimkit-a7-complete"),
)


def scratch_root(create=False):
    """RIMKIT_SCRATCH, default /tmp/opencode/rimkit: generated files outside Git."""
    root = Path(os.environ.get("RIMKIT_SCRATCH") or "/tmp/opencode/rimkit").expanduser()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root
