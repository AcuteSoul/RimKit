"""Shared, stdlib-only resolution of the game, external tools and scratch locations.

Every RimKit command resolves the RimWorld installation, its user data, the
.NET host, ILSpy and its scratch root here, so one environment variable changes
them for all tools.  No other file in ``bin/`` builds a Steam or game path.

Game and user data (``Environment``), first match wins:

* ``RIMWORLD_GAME``: the game folder itself (any store, any location);
* ``RIMWORLD_STEAMAPPS``: a Steam library, game in ``common/RimWorld``;
* the platform's default Steam libraries, including those listed in
  ``libraryfolders.vdf``.

``RIMWORLD_WORKSHOP`` overrides the Workshop folder (default: the library's
``workshop/content/294100``; none for a non-Steam game).  ``RIMWORLD_DATA``
overrides the user data folder that holds ``Config``, ``Saves`` and
``Player.log``; ``RIMWORLD_MODSCONFIG`` selects one ``ModsConfig.xml``.

Order for executables: explicit variable, the historical ``~/.dotnet`` layout,
then ``PATH``.  When nothing exists the ``~/.dotnet`` path is returned so the
caller's error names a concrete location.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Optional


ROOT = Path(__file__).resolve().parents[2]
GAME_VERSION = "1.6"
STEAM_APP_ID = "294100"
CATALOG = ROOT / "templates/catalog.json"


def _home():
    return Path(os.path.expanduser("~"))


def _exe(name):
    return name + ".exe" if os.name == "nt" else name


def dotnet():
    """Path of the .NET host: RIMKIT_DOTNET, ~/.dotnet/dotnet, then PATH."""
    explicit = os.environ.get("RIMKIT_DOTNET")
    if explicit:
        return str(Path(explicit).expanduser())
    legacy = _home() / ".dotnet" / _exe("dotnet")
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
    legacy = _home() / ".dotnet/tools" / _exe("ilspycmd")
    if legacy.exists():
        return legacy
    found = shutil.which("ilspycmd")
    return Path(found) if found else legacy


def ilspy_env():
    return {**os.environ, "DOTNET_ROOT": dotnet_root(), "DOTNET_ROLL_FORWARD": "Major"}


def decomp_dir():
    """Decompiled game C#: RIMKIT_DECOMP (old name RIMWORLD_DECOMP), default $RIMKIT_ROOT/decomp/Assembly-CSharp."""
    explicit = os.environ.get("RIMKIT_DECOMP") or os.environ.get("RIMWORLD_DECOMP")
    return Path(explicit).expanduser() if explicit else ROOT / "decomp/Assembly-CSharp"


def scratch_root(create=False):
    """RIMKIT_SCRATCH, default <system temp>/rimkit: generated files outside Git."""
    root = Path(os.environ.get("RIMKIT_SCRATCH") or Path(tempfile.gettempdir()) / "rimkit").expanduser()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def version_profile(version=GAME_VERSION):
    """Constants of the supported game version (framework, required lock DLLs)."""
    profiles = json.loads(CATALOG.read_text(encoding="utf-8"))["profiles"]
    if version not in profiles:
        raise ValueError(f"unsupported RimWorld version: {version}")
    return profiles[version]


# Installed layouts. ``data`` is the Unity player data folder holding Managed.
LAYOUTS = {
    "linux": {"executable": "RimWorldLinux", "data": "RimWorldLinux_Data",
              "process": "RimWorldLinux"},
    "windows": {"executable": "RimWorldWin64.exe", "data": "RimWorldWin64_Data",
                "process": "RimWorldWin64.exe"},
    "macos": {"executable": "RimWorldMac.app/Contents/MacOS/RimWorld by Ludeon Studios",
              "data": "RimWorldMac.app/Contents/Resources/Data",
              "process": "RimWorld by Ludeon Studios"},
}


# Content folders the game reads next to its executable. The macOS app bundle
# may hold them inside RimWorldMac.app, so both places are probed.
MACOS_BUNDLE = "RimWorldMac.app"


def host_platform(value=None):
    value = value or sys.platform
    if value.startswith("win"):
        return "windows"
    if value == "darwin":
        return "macos"
    return "linux"


def _env_path(environ, name):
    value = environ.get(name)
    return Path(value).expanduser() if value else None


def _home_of(environ):
    return Path(environ.get("HOME") or environ.get("USERPROFILE") or os.path.expanduser("~"))


def default_steam_roots(platform, environ):
    """Steam installations searched when neither RIMWORLD_GAME nor RIMWORLD_STEAMAPPS is set."""
    home = _home_of(environ)
    if platform == "windows":
        roots = [Path(environ.get(name, default)) / "Steam" for name, default in (
            ("ProgramFiles(x86)", "C:/Program Files (x86)"), ("ProgramFiles", "C:/Program Files"))]
    elif platform == "macos":
        roots = [home / "Library/Application Support/Steam"]
    else:
        roots = [home / ".local/share/Steam", home / ".steam/steam", home / ".steam/root",
                 home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    return [root / "steamapps" for root in roots]


def steam_libraries(steamapps):
    """A Steam library plus the libraries listed in its libraryfolders.vdf."""
    libraries = [steamapps]
    try:
        text = (steamapps / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return libraries
    for value in re.findall(r'"path"\s+"((?:[^"\\]|\\.)*)"', text):
        library = Path(value.replace("\\\\", "\\")) / "steamapps"
        if library not in libraries:
            libraries.append(library)
    return libraries


def default_user_data(platform, environ):
    home = _home_of(environ)
    if platform == "windows":
        return home / "AppData/LocalLow/Ludeon Studios/RimWorld by Ludeon Studios"
    if platform == "macos":
        return home / "Library/Application Support/RimWorld"
    return home / ".config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios"


def default_log_dir(platform, environ, data):
    if platform == "macos":
        return _home_of(environ) / "Library/Logs/Ludeon Studios/RimWorld by Ludeon Studios"
    return data


@dataclass(frozen=True)
class Environment:
    """Resolved RimWorld installation and user data. Paths need not exist."""

    game: Path
    steamapps: Optional[Path]
    workshop: Optional[Path]
    data: Path
    mods_config: Path
    default_mods_config: Path
    log_dir: Path
    layout: str
    platform: str
    sources: dict

    @classmethod
    def from_environ(cls, environ=None, platform=None):
        environ = os.environ if environ is None else environ
        platform = host_platform(platform)
        sources = {}
        game = _env_path(environ, "RIMWORLD_GAME")
        steamapps = _env_path(environ, "RIMWORLD_STEAMAPPS")
        if game:
            sources["game"] = "RIMWORLD_GAME"
            if steamapps is None and game.parent.name == "common" and game.parent.parent.name == "steamapps":
                steamapps = game.parent.parent
        elif steamapps:
            sources["game"] = "RIMWORLD_STEAMAPPS"
            game = steamapps / "common/RimWorld"
        else:
            candidates = [library for root in default_steam_roots(platform, environ)
                          for library in steam_libraries(root)]
            steamapps = next((c for c in candidates if (c / "common/RimWorld").is_dir()), candidates[0])
            game = steamapps / "common/RimWorld"
            sources["game"] = "steam default"
        workshop = _env_path(environ, "RIMWORLD_WORKSHOP")
        if workshop:
            sources["workshop"] = "RIMWORLD_WORKSHOP"
        elif steamapps:
            workshop = steamapps / "workshop/content" / STEAM_APP_ID
            sources["workshop"] = "steam library"
        else:
            sources["workshop"] = "none"
        data = _env_path(environ, "RIMWORLD_DATA")
        sources["data"] = "RIMWORLD_DATA" if data else "platform default"
        data = data or default_user_data(platform, environ)
        default_config = data / "Config/ModsConfig.xml"
        config = _env_path(environ, "RIMWORLD_MODSCONFIG")
        sources["mods_config"] = "RIMWORLD_MODSCONFIG" if config else "user data"
        log_dir = data if environ.get("RIMWORLD_DATA") else default_log_dir(platform, environ, data)
        layout = next((name for name, entry in LAYOUTS.items() if (game / entry["data"] / "Managed").is_dir()),
                      platform)
        return cls(game, steamapps, workshop, data, config or default_config, default_config,
                   log_dir, layout, platform, sources)

    @property
    def managed_dir(self):
        return self.game / LAYOUTS[self.layout]["data"] / "Managed"

    @property
    def executable(self):
        return self.game / LAYOUTS[self.layout]["executable"]

    @property
    def process_name(self):
        return LAYOUTS[self.layout]["process"]

    def content_dir(self, name):
        """``Data``, ``Mods`` or ``Version.txt`` of the installed game."""
        direct = self.game / name
        if self.layout == "macos" and not direct.exists():
            bundled = self.game / MACOS_BUNDLE / name
            if bundled.exists():
                return bundled
        return direct

    @property
    def version_file(self):
        return self.content_dir("Version.txt")

    @property
    def player_log(self):
        return self.log_dir / "Player.log"

    @property
    def mod_roots(self):
        """Folders that hold mods, in the game's search order."""
        roots = [self.content_dir("Data"), self.content_dir("Mods")]
        return roots + ([self.workshop] if self.workshop else [])

    @property
    def protected_roots(self):
        """Game, Workshop and user data: tools never write there."""
        return [path for path in (self.game, self.workshop, self.data, self.log_dir) if path]

    def describe(self):
        return {"game": str(self.game), "steamapps": str(self.steamapps) if self.steamapps else None,
                "workshop": str(self.workshop) if self.workshop else None, "data": str(self.data),
                "mods_config": str(self.mods_config), "managed_dir": str(self.managed_dir),
                "executable": str(self.executable), "process_name": self.process_name,
                "player_log": str(self.player_log), "layout": self.layout, "platform": self.platform,
                "sources": dict(self.sources)}


def game_running(env=None):
    """True when a RimWorld process of this layout runs; ValueError when unknown."""
    env = env or environment()
    try:
        if env.platform == "windows":
            image = LAYOUTS[env.layout]["process"]
            result = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {image}"],
                                    capture_output=True, text=True, timeout=30)
            if result.returncode != 0:
                raise ValueError("tasklist could not establish whether RimWorld is running")
            return f'"{image.casefold()}"' in result.stdout.casefold()
        if env.layout == "macos":
            # macOS truncates process names to 16 characters; match the bundle path.
            argv = ["pgrep", "-f", f"{MACOS_BUNDLE}/Contents/MacOS/"]
        else:
            argv = ["pgrep", "-x", env.process_name]
        result = subprocess.run(argv, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"could not establish whether RimWorld is running: {exc}") from exc
    if result.returncode not in (0, 1):
        raise ValueError(f"{argv[0]} could not establish whether RimWorld is running")
    return result.returncode == 0


@contextmanager
def file_lock(path, blocking=True):
    """Exclusive lock on ``path`` for this block: fcntl on POSIX, msvcrt on Windows.

    With ``blocking=False`` a held lock raises BlockingIOError at once.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if not blocking:
                        raise BlockingIOError(str(exc)) from exc
                    time.sleep(0.1)
            try:
                yield stream
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            yield stream


def environment():
    """The Environment of this process (reads os.environ each call)."""
    return Environment.from_environ()


def main(argv=None):
    """``rimkit env [KEY]``: print the resolved environment as JSON, or one value."""
    argv = sys.argv[1:] if argv is None else argv
    described = environment().describe()
    described["scratch"] = str(scratch_root())
    if not argv:
        print(json.dumps(described, indent=2))
        return 0
    if len(argv) != 1 or argv[0] not in described or argv[0] == "sources":
        keys = ", ".join(key for key in described if key != "sources")
        print(f"usage: rimkit env [KEY]; KEY is one of: {keys}", file=sys.stderr)
        return 2
    print(described[argv[0]] or "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
