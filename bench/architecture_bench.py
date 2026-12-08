#!/usr/bin/env python3
"""Compare current rimmod with and without rimcode's preflight on the same tasks."""
import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from lxml import etree


KIT = Path(__file__).resolve().parents[1]
REPO = KIT.parent
TASKS = {
    "reservation": (
        "mods/PrisonerDoorsAlways", "RespectsReservationsOf",
        "Find the private reservation comparison for two pawns in the installed game DLL. "
        "Report the declaring type, access and argument types, DLL SHA-256, one real vanilla caller "
        "and its file:line, and the existing patch and its file:line. Explain what that patch preserves. "
        "This task is read-only.",
        None,
    ),
    "masonry": (
        "mods/MetalsCompatPatch", "EM_DiggableSoil",
        "In the existing MetalsCompatPatch, change only the coal yield for ordinary soil's middle "
        "layer from 2 to 5. Keep other layers, terrains and the conditional mod loading intact. "
        "Verify the patch against the selected profile.",
        "mods/MetalsCompatPatch/Masonry/Patches/Metals_Digging.xml",
    ),
    "extra": (
        "mods/AnomalyCompat", "NeedInterval",
        "In the existing AnomalyCompat, explicitly select the zero-argument overload of the "
        "ExtraMod method already patched to pause need updates on the holding platform. Confirm the "
        "installed DLL target before editing. Preserve the prefix and behavior for all pawns. "
        "Compile the existing project.",
        "mods/AnomalyCompat/Source/Compatibility.cs",
    ),
}


def git(*args, cwd=REPO):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


def independent_checks(name, changed, expected, tree, transcript, env, base):
    result = {"changed_files": changed, "accepted": False, "build": None, "game": None}
    if name == "reservation":
        steam = Path(env.get("RIMWORLD_STEAMAPPS", Path.home() / ".local/share/Steam/steamapps"))
        dll = steam / "common/RimWorld/RimWorldLinux_Data/Managed/Assembly-CSharp.dll"
        digest = hashlib.sha256(dll.read_bytes()).hexdigest()
        result["accepted"] = (not changed and "Verse.AI.ReservationManager" in transcript
            and "private" in transcript and "Patch_PrisonerReservations" in transcript
            and re.search(r"RespectsReservationsOf\(\s*(?:Verse\.)?Pawn\b[^,]*,\s*(?:Verse\.)?Pawn\b", transcript)
            is not None
            and re.search(r"\b(?:CanReserve|Reserve|ReservedBy|FirstRespectedReserver|ReleaseClaimedBy)\b", transcript)
            is not None and re.search(r"ReservationManager\.cs:\d+", transcript) is not None
            and re.search(r"Patch\.cs:\d+", transcript) is not None and digest in transcript)
        return result

    modified_path = tree / expected
    if (changed and changed != [expected]) or not modified_path.is_file() or modified_path.is_symlink():
        return result
    check = ["patch", expected] if name == "masonry" else [
        "csproj", "mods/AnomalyCompat/Source/AnomalyCompat.csproj"]
    try:
        proc = subprocess.run([KIT / "bin/rwcheck", *check], cwd=tree, env=env,
                              capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        (tree.parent / "rwcheck.log").write_text("Independent rwcheck exceeded 120 seconds.\n")
        return result
    (tree.parent / "rwcheck.log").write_text(proc.stdout + proc.stderr)
    result["build" if name == "extra" else "xml"] = proc.returncode == 0 and "UNCHECKED" not in proc.stdout
    if not changed:
        return result

    original = git("show", f"{base}:{expected}")
    modified = modified_path.read_text()
    if name == "masonry":
        def parse(xml):
            return etree.fromstring(xml.encode(), etree.XMLParser(remove_blank_text=True))
        wanted = parse(original)
        # Find by the full source XPath, then compare the entire patch to the expected result.
        xpath = '/Defs/ExpandedMaterialsMasonry.DiggableTerrainDef[defName="EM_DiggableSoil"]/midLayerYields'
        nodes = wanted.xpath(".//Operation[xpath=$path]/value/EM_Coal", path=xpath)
        assert len(nodes) == 1 and nodes[0].text == "2"
        nodes[0].text = "5"
        try:
            result["accepted"] = result["xml"] and etree.tostring(wanted) == etree.tostring(parse(modified))
        except etree.XMLSyntaxError:
            pass
    else:
        annotation = r"typeof\(Need_Sex\),\s*nameof\(Need_Sex\.NeedInterval\)"
        overload = r",\s*new\s+(?:System\.)?Type\[\s*\]\s*\{\s*\}"
        restored, count = re.subn(f"({annotation}){overload}", r"\1", modified)
        result["accepted"] = result["build"] and count == 1 and restored == original
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="OpenCode provider/model")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--seconds", type=int, default=180)
    args = parser.parse_args()
    if args.seconds <= 0 or not args.profile.is_file():
        parser.error("use a positive budget and an existing profile")
    env = {**os.environ, "RIMWORLD_MODSCONFIG": str(args.profile.resolve())}
    base = git("rev-parse", "HEAD").strip()
    runs = KIT / "bench/.runs"
    runs.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="architecture-", dir=runs))
    print(f"Artifacts: {out}", flush=True)
    results = []
    for name, (target, term, prompt, expected) in TASKS.items():
        task = (f"Target mod: {target}. {prompt} Edit only in the current checkout. "
                "Read at most 80 lines per lookup. Use the evidence you have and finish once the task is done.")
        for mode in ("baseline", "grounded"):
            folder = out / name / mode
            folder.mkdir(parents=True)
            tree = folder / "checkout"
            git("worktree", "add", "--detach", str(tree), base)
            common = ["--pure", "--format", "json", "--agent", "rimmod", "--model", args.model]
            invocation = ["patch", target, term, task, *common] if mode == "grounded" else [
                "run", *common, task]
            cmd = [str(KIT / "bin/rimcode"), *invocation]
            (folder / "request.json").write_text(json.dumps({
                "argv": cmd, "profile": env["RIMWORLD_MODSCONFIG"], "base": base,
                "timeout_s": args.seconds}, indent=2))
            timed_out = False
            start = time.monotonic()
            with (folder / "events.jsonl").open("w") as events, (folder / "stderr.log").open("w") as err:
                proc = subprocess.Popen(cmd, cwd=tree, env=env, stdin=subprocess.DEVNULL,
                                        stdout=events, stderr=err, start_new_session=True)
                try:
                    proc.wait(timeout=args.seconds)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            wall = round(time.monotonic() - start, 1)
            diff = git("diff", "HEAD", "--", cwd=tree)
            added = git("ls-files", "--others", "--exclude-standard", cwd=tree).splitlines()
            for path in added:
                patch = subprocess.run(["git", "diff", "--no-index", "--", "/dev/null", path],
                                       cwd=tree, capture_output=True, text=True)
                diff += patch.stdout
            (folder / "diff.patch").write_text(diff)
            changed = sorted(set(git("diff", "--name-only", "HEAD", cwd=tree).splitlines() + added))
            events = []
            for line in (folder / "events.jsonl").read_text().splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
            answers = "\n".join(e["part"]["text"] for e in events if e.get("type") == "text")
            verdict = independent_checks(name, changed, expected, tree, answers, env, base)
            verdict.update(task=name, mode=mode, elapsed_s=wall, timeout=timed_out,
                           execution_code=proc.returncode,
                           edit_calls=sum(e.get("part", {}).get("tool") in {"edit", "apply_patch", "write"}
                                          for e in events if e.get("type") == "tool_use"))
            results.append(verdict)
            (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
            print(verdict, flush=True)


if __name__ == "__main__":
    main()
