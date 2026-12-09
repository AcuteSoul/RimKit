"""rimkit doctor on a fixture installation described only by variables."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

FAKE_POSIX = unittest.skipIf(os.name == "nt", "fake game and .NET executables here are POSIX scripts")

ROOT = Path(__file__).resolve().parents[1]
DOCTOR = ROOT / "bin/rimkit"
GAME_DLLS = ("Assembly-CSharp.dll", "UnityEngine.CoreModule.dll", "UnityEngine.IMGUIModule.dll",
             "UnityEngine.TextRenderingModule.dll")


def write(path, data=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


class DoctorTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.game = self.root / "Games/RimWorld"
        write(self.game / "Version.txt", "1.6.4630 rev467\n")
        write(self.game / "RimWorldLinux", "#!/bin/sh\n")
        for name in GAME_DLLS:
            write(self.game / "RimWorldLinux_Data/Managed" / name, name)
        for folder, package in (("Data/Core", "ludeon.rimworld"), ("Mods/Harmony", "brrainz.harmony")):
            write(self.game / folder / "About/About.xml",
                  f"<ModMetaData><packageId>{package}</packageId></ModMetaData>")
        self.harmony = write(self.game / "Mods/Harmony/1.6/Assemblies/0Harmony.dll", "harmony")
        self.data = self.root / "data"
        write(self.data / "Config/ModsConfig.xml",
              "<ModsConfigData><version>1.6.4630 rev467</version><activeMods>"
              "<li>ludeon.rimworld</li><li>brrainz.harmony</li></activeMods></ModsConfigData>")
        dotnet = write(self.root / "tools/dotnet", "#!/bin/sh\necho '8.0.100 [/fixture/sdk]'\n")
        dotnet.chmod(0o755)
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(self.root / "home"),
            "RIMWORLD_GAME": str(self.game), "RIMWORLD_DATA": str(self.data),
            "RIMWORLD_DECOMP": str(self.root / "decomp/Assembly-CSharp"),
            "RIMKIT_DOTNET": str(dotnet), "RIMKIT_ILSPYCMD": str(self.root / "tools/ilspycmd"),
            "RIMKIT_SCRATCH": str(self.root / "scratch"),
        }

    def doctor(self):
        result = subprocess.run([sys.executable, str(DOCTOR), "doctor", "--json"], env=self.env,
                                capture_output=True, text=True, timeout=60)
        report = json.loads(result.stdout)
        self.assertEqual(report["command_exit_code"], result.returncode)
        return result.returncode, report, {row["check"]: row for row in report["results"]}

    @FAKE_POSIX
    def test_ready_non_steam_install(self):
        code, report, rows = self.doctor()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["status"], "checked")
        for check in ("game", "game_dlls", "executable", "workshop", "profile", "harmony", "scratch"):
            self.assertEqual(rows[check]["status"], "ok", rows[check])
        self.assertEqual(rows["harmony"]["detail"], str(self.harmony))
        self.assertIsNone(report["environment"]["workshop"])
        self.assertEqual(rows["decomp"]["status"], "warn")

    def test_rimkit_on_path_or_how_to_put_it_there(self):
        _, _, rows = self.doctor()
        self.assertEqual(rows["rimkit"]["status"], "warn")
        self.assertIn(str(ROOT / "bin"), rows["rimkit"]["fix"])
        self.env["PATH"] = f"{ROOT / 'bin'}{os.pathsep}{self.env['PATH']}"
        _, _, rows = self.doctor()
        self.assertEqual(rows["rimkit"]["status"], "ok")

    def test_decomp_freshness_and_missing_game(self):
        source = self.root / "decomp/Assembly-CSharp"
        source.mkdir(parents=True)
        write(source.parent / "assembly.sha256", "0" * 64 + "  Assembly-CSharp.dll\n")
        _, _, rows = self.doctor()
        self.assertIn("another Assembly-CSharp.dll", rows["decomp"]["detail"])
        self.env["RIMWORLD_GAME"] = str(self.root / "absent")
        code, report, rows = self.doctor()
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "source_missing")
        self.assertEqual(rows["game"]["status"], "fail")
        self.assertIn("RIMWORLD_GAME", rows["game"]["fix"])


if __name__ == "__main__":
    unittest.main()
