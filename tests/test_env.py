"""Resolution order of external tools and scratch roots in bin/rwenv.py."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

# These tests call strict-layer and index tools, which only the full toolset lists.
os.environ["RIMKIT_MCP_TOOLSET"] = "full"


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import rwenv  # noqa: E402

EXE = rwenv._exe


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def write(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def about(folder, package):
    write(folder / "About/About.xml", f"<ModMetaData><packageId>{package}</packageId></ModMetaData>")
    return folder


class GameEnvironmentTests(unittest.TestCase):
    """Game and user data resolution: variables first, then Steam defaults."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"

    def resolve(self, platform="linux", **variables):
        return rwenv.Environment.from_environ({"HOME": str(self.home), **variables}, platform)

    def test_linux_steam_default(self):
        env = self.resolve()
        steamapps = self.home / ".local/share/Steam/steamapps"
        self.assertEqual(env.game, steamapps / "common/RimWorld")
        self.assertEqual(env.workshop, steamapps / "workshop/content/294100")
        self.assertEqual(env.managed_dir, env.game / "RimWorldLinux_Data/Managed")
        self.assertEqual(env.executable, env.game / "RimWorldLinux")
        self.assertEqual(env.process_name, "RimWorldLinux")
        data = self.home / ".config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios"
        self.assertEqual(env.mods_config, data / "Config/ModsConfig.xml")
        self.assertEqual(env.player_log, data / "Player.log")

    def test_steam_library_from_libraryfolders(self):
        main = self.home / ".steam/steam/steamapps"
        library = self.root / "games disk/SteamLibrary"
        write(main / "libraryfolders.vdf", '"libraryfolders"\n{\n "1"\n {\n  "path"  "%s"\n }\n}\n'
              % str(library).replace("\\", "\\\\"))
        (library / "steamapps/common/RimWorld").mkdir(parents=True)
        env = self.resolve()
        self.assertEqual(env.game, library / "steamapps/common/RimWorld")
        self.assertEqual(env.workshop, library / "steamapps/workshop/content/294100")

    def test_direct_game_path_wins_and_has_no_workshop(self):
        game = self.root / "GOG/RimWorld"
        env = self.resolve(RIMWORLD_GAME=str(game), RIMWORLD_DATA=str(self.root / "data"))
        self.assertEqual(env.game, game)
        self.assertIsNone(env.workshop)
        self.assertEqual(env.mod_roots, [game / "Data", game / "Mods"])
        self.assertEqual(env.mods_config, self.root / "data/Config/ModsConfig.xml")
        self.assertEqual(env.player_log, self.root / "data/Player.log")
        self.assertEqual(env.sources["game"], "RIMWORLD_GAME")

    def test_game_inside_steam_library_keeps_its_workshop(self):
        game = self.root / "lib/steamapps/common/RimWorld"
        env = self.resolve(RIMWORLD_GAME=str(game), RIMWORLD_STEAMAPPS=str(self.root / "other"))
        self.assertEqual(env.game, game)
        self.assertEqual(env.workshop, self.root / "other/workshop/content/294100")
        env = self.resolve(RIMWORLD_GAME=str(game))
        self.assertEqual(env.workshop, self.root / "lib/steamapps/workshop/content/294100")

    def test_explicit_workshop_and_modsconfig(self):
        env = self.resolve(RIMWORLD_STEAMAPPS=str(self.root / "steam"),
                           RIMWORLD_WORKSHOP=str(self.root / "ws"),
                           RIMWORLD_MODSCONFIG=str(self.root / "p.xml"))
        self.assertEqual(env.game, self.root / "steam/common/RimWorld")
        self.assertEqual(env.workshop, self.root / "ws")
        self.assertEqual(env.mods_config, self.root / "p.xml")

    def test_layout_follows_installed_files(self):
        game = self.root / "RimWorld"
        (game / "RimWorldWin64_Data/Managed").mkdir(parents=True)
        env = self.resolve("linux", RIMWORLD_GAME=str(game))
        self.assertEqual(env.layout, "windows")
        self.assertEqual(env.managed_dir, game / "RimWorldWin64_Data/Managed")
        self.assertEqual(env.executable, game / "RimWorldWin64.exe")

    def test_platform_defaults_for_windows_and_macos(self):
        windows = rwenv.Environment.from_environ(
            {"USERPROFILE": str(self.home), "ProgramFiles(x86)": str(self.root / "PF86")}, "win32")
        self.assertEqual(windows.game, self.root / "PF86/Steam/steamapps/common/RimWorld")
        self.assertEqual(windows.data, self.home / "AppData/LocalLow/Ludeon Studios/RimWorld by Ludeon Studios")
        self.assertEqual(windows.managed_dir, windows.game / "RimWorldWin64_Data/Managed")
        mac = self.resolve("darwin")
        self.assertEqual(mac.game, self.home / "Library/Application Support/Steam/steamapps/common/RimWorld")
        self.assertEqual(mac.managed_dir, mac.game / "RimWorldMac.app/Contents/Resources/Data/Managed")
        self.assertEqual(mac.player_log,
                         self.home / "Library/Logs/Ludeon Studios/RimWorld by Ludeon Studios/Player.log")

    def test_cli_prints_one_value(self):
        game = self.root / "Game"
        result = subprocess.run([sys.executable, str(ROOT / "bin/rwenv.py"), "managed_dir"],
                                env={**os.environ, "RIMWORLD_GAME": str(game)},
                                capture_output=True, text=True, check=True)
        layout = rwenv.LAYOUTS[rwenv.host_platform()]
        self.assertEqual(result.stdout.strip(), str(game / layout["data"] / "Managed"))


class ModAssemblyTests(unittest.TestCase):
    """Dependencies are found by packageId, wherever the mod is installed."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.game = self.root / "Game"
        self.workshop = self.root / "Workshop"
        import rwprofile
        self.rwprofile = rwprofile
        self.env = rwenv.Environment.from_environ(
            {"HOME": str(self.root), "RIMWORLD_GAME": str(self.game),
             "RIMWORLD_WORKSHOP": str(self.workshop)}, "linux")

    def test_harmony_in_any_workshop_folder(self):
        dll = write(about(self.workshop / "123456", "brrainz.harmony") / "1.6/Assemblies/0Harmony.dll")
        found = self.rwprofile.mod_assembly("brrainz.harmony", "0Harmony.dll", env=self.env)
        self.assertEqual(found, dll)

    def test_harmony_in_local_mods_with_loadfolders(self):
        mod = about(self.game / "Mods/HarmonyLocal", "brrainz.harmony")
        write(mod / "LoadFolders.xml", "<loadFolders><v1.6><li>Current</li></v1.6></loadFolders>")
        dll = write(mod / "Current/Assemblies/0Harmony.dll")
        write(mod / "1.6/Assemblies/0Harmony.dll")
        found = self.rwprofile.mod_assembly("brrainz.harmony", "0Harmony.dll", env=self.env)
        self.assertEqual(found, dll)

    def test_missing_and_ambiguous(self):
        self.assertIsNone(self.rwprofile.mod_assembly("brrainz.harmony", "0Harmony.dll", env=self.env))
        first = write(about(self.game / "Mods/Harmony", "brrainz.harmony") / "1.6/Assemblies/0Harmony.dll")
        write(about(self.workshop / "1", "brrainz.harmony") / "1.6/Assemblies/0Harmony.dll")
        self.assertEqual(self.rwprofile.mod_assembly("brrainz.harmony", "0Harmony.dll", env=self.env), first)
        with self.assertRaisesRegex(ValueError, "several installed copies"):
            self.rwprofile.mod_assembly("brrainz.harmony", "0Harmony.dll", env=self.env, strict=True)


class EnvTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"
        self.path_dir = self.root / "path"
        self.path_dir.mkdir()

    def environ(self, **extra):
        base = {"HOME": str(self.home), "USERPROFILE": str(self.home), "PATH": str(self.path_dir)}
        if os.name == "nt":
            base["PATHEXT"] = os.environ.get("PATHEXT", ".EXE")
        return mock.patch.dict(os.environ, {**base, **extra}, clear=True)

    def test_explicit_variables_win(self):
        executable(self.home / ".dotnet" / EXE("dotnet"))
        with self.environ(RIMKIT_DOTNET="/opt/sdk/dotnet", RIMKIT_ILSPYCMD="/opt/ilspy"):
            self.assertEqual(rwenv.dotnet(), str(Path("/opt/sdk/dotnet")))
            self.assertEqual(rwenv.ilspycmd(), Path("/opt/ilspy"))

    def test_home_dotnet_before_path(self):
        legacy = executable(self.home / ".dotnet" / EXE("dotnet"))
        executable(self.path_dir / EXE("dotnet"))
        with self.environ():
            self.assertEqual(rwenv.dotnet(), str(legacy))
            self.assertEqual(rwenv.dotnet_root(), str(legacy.parent.resolve()))

    def test_path_fallback(self):
        on_path = executable(self.path_dir / EXE("dotnet"))
        tool = executable(self.path_dir / EXE("ilspycmd"))
        with self.environ():
            self.assertEqual(os.path.normcase(rwenv.dotnet()), os.path.normcase(on_path))
            self.assertEqual(rwenv.ilspycmd(), tool)
            self.assertEqual(rwenv.ilspy_env()["DOTNET_ROOT"], str(self.path_dir.resolve()))

    def test_missing_tools_name_legacy_location(self):
        with self.environ():
            self.assertEqual(rwenv.dotnet(), str(self.home / ".dotnet" / EXE("dotnet")))
            self.assertEqual(rwenv.ilspycmd(), self.home / ".dotnet/tools" / EXE("ilspycmd"))

    def test_scratch_root_variable_and_creation(self):
        target = self.root / "scratch/rimkit"
        with self.environ(RIMKIT_SCRATCH=str(target)):
            self.assertEqual(rwenv.scratch_root(create=True), target)
        self.assertTrue(target.is_dir())
        with self.environ():
            self.assertEqual(rwenv.scratch_root(), Path(tempfile.gettempdir()) / "rimkit")

    def test_mcp_accepts_paths_under_rimkit_scratch(self):
        scratch = self.root / "evidence"
        report = scratch / "rwlog-input.log"
        report.parent.mkdir()
        report.write_text("")
        outside = self.root / "outside.log"
        outside.write_text("")
        calls = [{"jsonrpc": "2.0", "id": index, "method": "tools/call",
                  "params": {"name": "rimkit.read_log", "arguments": {"log": str(path)}}}
                 for index, path in enumerate((report, outside), 1)]
        result = subprocess.run(
            [sys.executable, str(ROOT / "bin/rimkit-mcp")], text=True, capture_output=True, timeout=60,
            input="\n".join(json.dumps(call) for call in calls) + "\n",
            env={**os.environ, "RIMKIT_SCRATCH": str(scratch),
                 "XDG_CACHE_HOME": str(self.root / "cache")})
        inside, rejected = (json.loads(line)["result"]["structuredContent"]
                            for line in result.stdout.splitlines())
        self.assertNotIn("outside the RimKit allowlist", "\n".join(inside["warnings"]))
        self.assertEqual(rejected["status"], "invalid_input")
        self.assertIn("outside the RimKit allowlist", "\n".join(rejected["warnings"]))


if __name__ == "__main__":
    unittest.main()
