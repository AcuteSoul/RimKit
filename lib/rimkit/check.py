"""rimkit check: mechanical checks for RimWorld 1.6 mod code. Exit 0 = pass, 1 = fail.

  rimkit check cs <file.cs|dir> [--with-source PKG]  compile against Assembly-CSharp, Unity, Harmony
                                      (+ DLLs of the installed mod PKG)
  rimkit check def <file.xml>         Defs file: well-formed, fields exist on the Def class (DLL
                                      metadata, base chain, nested types), ParentName/refs exist
  rimkit check patch <file.xml>       Check common operations and XPath against raw Def XML
  rimkit check csproj <x.csproj>      build an existing mod project
  rimkit check mod <ModDir>           About.xml, LoadFolders, duplicate defNames, texPaths, XML well-formed

  rimkit check conflicts [--mod DIR] [--profile PATH]  inspect cross-mod patch overlaps
  rimkit check harmony DIR             inspect declared patch signatures and overloads
  rimkit check saves DIR [OLD_DIR]     inspect Scribe keys and possible migrations

Default XML corpus: Core + DLCs + source packages (lib/rimkit/sources.py; none by default). Set RIMWORLD_MODSCONFIG (or use
--profile PATH before the subcommand) to check the installed mods in that load
order. Use --json for structured diagnostics and evidence. For patch history
across a selected profile, add --history to replay installed patch files before
the input. This models supported operations on raw Defs before inheritance; an
XPath that only matches after ParentName inheritance is reported with the parent
to patch instead. Without .NET or the game DLL, `def` falls back to checking tags
against the corpus and does not claim references_valid.
"""
import glob, os, re, subprocess, sys, tempfile, shutil
import contextlib
from collections import ChainMap, defaultdict
from dataclasses import dataclass
import io
import json
from copy import deepcopy
from pathlib import Path

from lxml import etree
from rimkit.modprofile import Mod, Profile, mod_assembly, read_xml, xml_requirements
from rimkit import env as rwenv
from rimkit import sources as rwsources
from rimkit import defschema as rwschema
from rimkit import typeindex as rwtypeindex
from rimkit.report import emit, envelope, error, file_hash, profile_provenance, provenance, sha256, with_evidence, with_levels

ENV = rwenv.environment()
GAME = str(ENV.game)
MANAGED = str(ENV.managed_dir)
HARMONY_PACKAGE = "brrainz.harmony"
DOTNET = rwenv.dotnet()

CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net472</TargetFramework><LangVersion>latest</LangVersion>
    <OutputPath>out/</OutputPath><AppendTargetFrameworkToOutputPath>false</AppendTargetFrameworkToOutputPath>
    <DebugType>none</DebugType><ImplicitUsings>disable</ImplicitUsings><NoWarn>CS0649;CS0169;CS0414;CS8981</NoWarn>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NETFramework.ReferenceAssemblies" Version="1.0.3" PrivateAssets="all" />
    <Reference Include="Assembly-CSharp"><HintPath>{m}/Assembly-CSharp.dll</HintPath></Reference>
    <Reference Include="UnityEngine.CoreModule"><HintPath>{m}/UnityEngine.CoreModule.dll</HintPath></Reference>
    <Reference Include="UnityEngine.IMGUIModule"><HintPath>{m}/UnityEngine.IMGUIModule.dll</HintPath></Reference>
    <Reference Include="UnityEngine.TextRenderingModule"><HintPath>{m}/UnityEngine.TextRenderingModule.dll</HintPath></Reference>
    {harmony}
    {extra}
  </ItemGroup>
</Project>
"""

json_output = False
source_config = None  # --profile or RIMWORLD_MODSCONFIG; source packages resolve against it
json_operation = None
selected_profile = None


class CheckFailure(ValueError):
    def __init__(self, message, status, code):
        super().__init__(message)
        self.status = status
        self.code = code


def fail(msg, status="invalid_input", code=1, repair=None):
    if json_output:
        failure = CheckFailure(msg, status, code)
        failure.repair = repair
        raise failure
    print("FAIL " + msg)
    if repair:
        print("Review " + json.dumps(repair, ensure_ascii=False))
    sys.exit(code)


DIAGNOSTIC = re.compile(r"^(.*?)\s*:\s*(warning|error)\s+(\w+):\s*(.*?)\s*$")
POSITION = re.compile(r"^(.*?)\((\d+)(?:,(\d+)(?:,\d+,\d+)?)?\)$")


def report_build(proc, success, inputs, source_paths=None, dll_hashes=None, hint=None):
    diagnostics = []
    seen = set()
    output = proc.stdout + proc.stderr
    for line in output.splitlines():
        match = DIAGNOSTIC.match(line.strip())
        if not match:
            continue
        origin, severity, code, message = match.groups()
        line_number = column = None
        if position := POSITION.match(origin):
            origin, line_number, column = position.groups()
        if source_paths:
            origin = source_paths.get(os.path.basename(origin), origin)
        message = re.sub(r"\s+\[[^\[\]]+\.csproj\]$", "", message)
        row = (severity, code, origin, line_number, column, message)
        if row in seen:
            continue
        seen.add(row)
        diagnostics.append(dict(severity=severity, code=code, file=origin,
                                line=int(line_number) if line_number else None,
                                column=int(column) if column else None, message=message))
    if proc.returncode and diagnostics:
        from rimkit.diagnostics import compiler_advice
        try:
            compiler_advice(diagnostics, dll_hashes or {})
        except (KeyError, TypeError, AttributeError, ValueError, IndexError):
            # Malformed optional metadata must never hide the compiler error.
            compiler_advice(diagnostics, {})
    if json_output:
        passed = []
        if proc.returncode == 0:
            passed.extend(("syntax_valid", "compiled"))
            if not any(d["code"] in {"MSB3243", "MSB3245", "MSB3268", "MSB3277"}
                       for d in diagnostics):
                passed.append("references_valid")
        evidence_rows = [with_evidence(
            {"check": "compiler", "exit_code": proc.returncode, "checked_dlls": dll_hashes or {}},
            origin) for origin in inputs]
        source_provenance = {origin["input_path"]: origin for origin in inputs}
        for index, diagnostic in enumerate(diagnostics):
            origin = source_provenance.get(str(Path(diagnostic["file"]).resolve()))
            if origin is not None:
                line = diagnostic["line"]
                diagnostics[index] = with_evidence(
                    diagnostic, {**origin, **({"line": line} if line is not None else {})})
        ids = [row["evidence_id"] for row in evidence_rows + diagnostics if "evidence_id" in row]
        result = with_levels(envelope(
            json_operation, "compiled" if proc.returncode == 0 else "tool_failure",
            results=diagnostics, evidence=ids,
            compiler_evidence=evidence_rows, dll_hashes=dll_hashes or {},
            exit_code=proc.returncode, diagnostics=diagnostics,
            **{name: name in passed for name in ("syntax_valid", "references_valid", "compiled")}),
            *passed)
        if proc.returncode and not diagnostics:
            result["output_tail"] = output[-1000:]
        return emit(result, int(proc.returncode != 0))
    elif proc.returncode == 0:
        print(success)
    else:
        for d in diagnostics[:15]:
            where = d["file"]
            if d["line"] is not None:
                where += f':{d["line"]}'
                if d["column"] is not None:
                    where += f':{d["column"]}'
            print(f'{where} {d["code"]} {d["message"]}')
            if d.get("repair"):
                print("Review " + json.dumps(d["repair"], ensure_ascii=False))
        if not diagnostics:
            print(output[-1000:])
        print("FAIL build failed")
        if hint and any(d["code"] in ("CS0246", "CS0103") for d in diagnostics):
            print(hint)
    if proc.returncode:
        sys.exit(1)


def harmony_dll():
    """0Harmony.dll of brrainz.harmony from the active profile, wherever it is installed."""
    config = Path(os.environ.get("RIMWORLD_MODSCONFIG") or ENV.mods_config)
    selected = None
    if config.is_file():
        try:
            selected = Profile(config)
        except (OSError, ValueError, etree.XMLSyntaxError):
            selected = None
    if selected is not None and HARMONY_PACKAGE in selected.active:
        found = mod_assembly(HARMONY_PACKAGE, "0Harmony.dll", profile=selected)
        if found:
            return found
    return mod_assembly(HARMONY_PACKAGE, "0Harmony.dll", env=ENV)


def package_references(explicit):
    """DLLs of the explicitly requested source packages, minus ones RimKit pins itself."""
    pinned = {"assembly-csharp.dll", "0harmony.dll"}
    refs = []
    for name in explicit:
        if "/" in name or "\\" in name:
            fail(f"--with-source takes the packageId of an installed mod, not a path ({name}); "
                 "for your own mod's types check its whole project folder: rimkit check cs Source/NAME",
                 "invalid_input")
    for package in rwsources.resolve(explicit, config=source_config, include_defaults=False):
        if not package.found:
            fail(f"source package {package.id} is not installed", "source_missing")
        for warning in package.warnings:
            print(f"warning: {warning}", file=sys.stderr)
        dlls = [path for path in package.assemblies if path.name.casefold() not in pinned]
        if not dlls:
            fail(f"source package {package.id} has no assemblies for this profile", "source_missing")
        refs.extend(dlls)
    return refs


_VANILLA_TEXTURES = None


def vanilla_texture(path):
    """True when a Core/DLC Def uses this texPath: 1.6 packs vanilla textures in asset
    bundles, so there are no loose files to look for."""
    global _VANILLA_TEXTURES
    if _VANILLA_TEXTURES is None:
        _VANILLA_TEXTURES = set()
        pattern = re.compile(rb"<texPath>\s*([^<]+?)\s*</texPath>")
        for f in glob.glob(GAME + "/Data/*/Defs/**/*.xml", recursive=True):
            try:
                raw = open(f, "rb").read()
            except OSError:
                continue
            _VANILLA_TEXTURES.update(m.decode("utf-8", "replace").replace("\\", "/")
                                     for m in pattern.findall(raw))
    path = path.replace("\\", "/")
    return path in _VANILLA_TEXTURES or any(t.startswith(path + "/") for t in _VANILLA_TEXTURES)


def project_folder(path):
    """The folder of the nearest .csproj above PATH, else the file's own folder."""
    path = Path(path).resolve()
    for folder in path.parents:
        if any(folder.glob("*.csproj")):
            return folder
        if (folder / "About" / "About.xml").is_file():
            break
    return path.parent


def cmd_cs(args):
    try:
        args, explicit = rwsources.split_args(args)
    except ValueError as exc:
        fail(str(exc))
    src = [a for a in args if not a.startswith("--")]
    if not src: fail("no file")
    if json_output and any(arg.startswith("--") for arg in args):
        fail("unknown cs option")
    files = []
    for s in src:
        if os.path.isdir(s):
            files += sorted(f for f in glob.glob(s + "/**/*.cs", recursive=True)
                            if not {"obj", "bin"} & set(Path(f).relative_to(s).parts[:-1]))
        else:
            files.append(s)
    for f in files:
        if not os.path.isfile(f): fail(f"file not found: {f} (create it first)")
    if not files: fail("no .cs files found")
    dll_hashes = {}
    if json_output:
        refs = [Path(MANAGED) / f"{name}.dll" for name in (
            "Assembly-CSharp", "UnityEngine.CoreModule", "UnityEngine.IMGUIModule",
            "UnityEngine.TextRenderingModule")]
        harmony = harmony_dll()
        refs.append(harmony or Path(f"{HARMONY_PACKAGE} (not installed)/0Harmony.dll"))
        refs.extend(package_refs := package_references(explicit))
        if missing := [str(path) for path in refs if not path.is_file()]:
            fail(f"missing compiler references: {', '.join(missing)}", "source_missing")
        dll_hashes = {str(path.resolve()): file_hash(path) for path in refs}
    else:
        harmony = harmony_dll()
        package_refs = package_references(explicit)
    d = tempfile.mkdtemp(prefix="rwcheck-")
    try:
        ref = "\n    ".join(f'<Reference Include="{path.stem}"><HintPath>{path}</HintPath></Reference>'
                            for path in package_refs)
        harmony_ref = f'<Reference Include="0Harmony"><HintPath>{harmony}</HintPath></Reference>' if harmony else ""
        open(d + "/t.csproj", "w", encoding="utf-8").write(CSPROJ.format(m=MANAGED, harmony=harmony_ref, extra=ref))
        source_paths, inputs = {}, []
        for i, f in enumerate(files):
            name = f"{i}_{os.path.basename(f)}"
            source_paths[name] = f
            staged = shutil.copy(f, f"{d}/{name}")
            if json_output:
                inputs.append(provenance(json_operation, "csharp_source", f, file_hash(staged)))
        p = subprocess.run([DOTNET, "build", "-nologo", "-v", "q", "-clp:NoSummary"], cwd=d,
                           capture_output=True, text=True, timeout=300,
                           env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if any(file_hash(path) != digest for path, digest in dll_hashes.items()):
            fail("a compiler reference changed during build", "stale_index")
        hint = None
        if len(files) == 1:
            hint = (f"next: if the type is in another file of the mod, check the whole folder: "
                    f"rimkit check cs {project_folder(files[0])}")
        return report_build(p, "OK compiled", inputs, source_paths, dll_hashes, hint)
    finally:
        shutil.rmtree(d, ignore_errors=True)

def cmd_csproj(args):
    inputs = []
    options = []
    if json_output:
        path = Path(args[0])
        if not path.is_file() or path.suffix.casefold() != ".csproj":
            fail(f"expected a .csproj file: {path}")
        inputs.append(provenance(json_operation, "csharp_project", path, file_hash(path)))
        options.append("--no-incremental")
    p = subprocess.run([DOTNET, "build", "-nologo", "-v", "q", "-clp:NoSummary",
                        *options, args[0]], capture_output=True, text=True, timeout=600,
                       env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if inputs and file_hash(args[0]) != inputs[0]["input_sha256"]:
        fail("project file changed during build", "stale_index")
    return report_build(p, "OK built", inputs)


_data = {}
profile = None


def def_key(element):
    return (element.tag, (element.findtext("defName") or element.get("Name") or "").strip())


def game_data(input_path=None, *, replay_only=False):
    # One check process handles one input (or one mod batch). Include the
    # checked mod's local Defs even when it is not installed or active.
    if _data and not replay_only: return _data
    merged = etree.Element("Defs")
    own = input_mod(input_path) if input_path else None
    active = profile.active | ({own.id} if own else set()) if profile is not None else None
    if profile is not None:
        profile.assert_complete()
        mods = [own if own and pid == own.id else profile.resolve(pid) for pid in profile.order]
        files = [f for m in mods for f in m.files("Defs", "*.xml", profile.release, active)]
    else:
        mods = []
        roots = glob.glob(GAME + "/Data/*/Defs") + [
            str(path) for package in rwsources.resolve(config=source_config) for path in package.defs]
        files = [f for root in roots for f in sorted(glob.glob(root + "/**/*.xml", recursive=True))]
    own_files = []
    if own is not None:
        release = profile.release if profile is not None else rwenv.GAME_VERSION
        own_files = [str(f.resolve()) for f in own.files("Defs", "*.xml", release, active or {own.id})]
    # Retain profile order, including for a local copy replacing an installed mod.
    files = list(dict.fromkeys([str(Path(f).resolve()) for f in files] + own_files))
    own_files = set(own_files)
    trusted_tags, corpus_fields = set(), set()
    read_files = []
    own_defs = set()
    origins = {}
    for f in files:
        try:
            tree = read_xml(f)
            read_files.append(str(Path(f).resolve()))
        except (OSError, etree.XMLSyntaxError):
            if profile is not None or replay_only or f in own_files:
                raise
            continue
        if replay_only and tree.tag != "Defs":
            raise ValueError(f"{f}: expected a Defs root")
        for el in list(tree):
            if not isinstance(el.tag, str):
                continue
            merged.append(el)
            if replay_only:
                origins[el] = f
                if f in own_files:
                    own_defs.add(def_key(el))
            if not replay_only and f not in own_files:
                for node in el.iter():
                    if isinstance(node.tag, str):
                        trusted_tags.add(node.tag)
                corpus_fields.update((node.get("Class") or node.tag, child.tag)
                                     for node in el.iter() if isinstance(node.tag, str)
                                     for child in node if isinstance(child.tag, str))
    mod_names = {m.about.findtext("name", "").strip().casefold() for m in mods}
    if own is not None:
        mod_names.add(own.about.findtext("name", "").strip().casefold())
    if replay_only:
        return dict(merged=merged, mod_names=mod_names, active=active, own_defs=own_defs,
                    origins=origins, checked_sources=read_files)
    all_tags = {el.tag for el in merged.iter() if isinstance(el.tag, str)}
    abstract_names = {el.get("Name") for el in merged if el.get("Name")}
    def_names = {el.findtext("defName").strip() for el in merged
                 if el.findtext("defName") and el.findtext("defName").strip()}
    _data.update(merged=merged, corpus_fields=corpus_fields, tags=trusted_tags, all_tags=all_tags,
                 names=abstract_names, abstract_names=abstract_names, def_names=def_names, mod_names=mod_names,
                 checked_sources=read_files, active=active)
    return _data

def parse(path):
    try: return read_xml(path)
    except Exception as e: fail(f"xml not well-formed: {str(e)[:100]}")

_schema = []
def_unknowns = []
def_schema_source = None
def_partial = False
def input_mod(path):
    """Mod (rwprofile.Mod) whose folder holds PATH, or None."""
    for folder in Path(path).resolve().parents:
        if (folder / "About/About.xml").is_file():
            try:
                return Mod.read(folder)
            except (ValueError, OSError, etree.XMLSyntaxError):
                return None
    return None

def def_schema(input_path=None):
    """rwschema.DefSchema over Assembly-CSharp, the input's mod, the profile's mods and
    source packages, or None."""
    global def_partial
    if _schema:
        return _schema[0]
    skip = {"0harmony.dll", "assembly-csharp.dll"}
    dlls = [ENV.managed_dir / "Assembly-CSharp.dll"]
    own = input_mod(input_path) if input_path else None
    if own is not None:
        release = profile.release if profile is not None else rwenv.GAME_VERSION
        active = (profile.active if profile is not None else set()) | {own.id}
        dlls += own.files("Assemblies", "*.dll", release, active)
    if profile is not None:
        for pid in profile.order:
            dlls += profile.resolve(pid).files("Assemblies", "*.dll", profile.release, profile.active)
    dlls += [path for package in rwsources.resolve(config=source_config) for path in package.assemblies]
    indexes, seen = [], set()
    for dll in dlls:
        key = os.path.realpath(dll)
        if key in seen or (indexes and Path(dll).name.casefold() in skip):
            continue
        seen.add(key)
        try:
            indexes.append(rwtypeindex.load(dll))
        except rwtypeindex.IndexUnavailable as exc:
            if not indexes:  # no game metadata: the schema check is not possible
                def_unknowns.append(f"Def fields not checked against DLL metadata ({exc}); "
                                    "corpus tag heuristic used")
                _schema.append(None)
                return None
            def_partial = True
            def_unknowns.append(f"not indexed, its Def classes and fields are unknown: {exc}")
    _schema.append(rwschema.DefSchema(rwtypeindex.TypeIndex(indexes)))
    return _schema[0]

def cmd_def(args):
    global def_schema_source
    root = parse(args[0])
    if root.tag != "Defs": fail("root element must be <Defs>")
    g = game_data(args[0]); errs = []
    if json_output and not g["checked_sources"]:
        fail("no Def XML corpus was available", "source_missing")
    schema = def_schema(args[0])
    def_schema_source = "pe_metadata" if schema is not None else "corpus_tags"
    if schema is None:
        local_only = set()
        for el in root.iter():
            if not isinstance(el.tag, str) or el.tag == "Defs":
                continue
            if el.tag not in g["all_tags"]:
                errs.append(f"unknown tag <{el.tag}> (never seen in game or source-package defs)")
            elif el.tag not in g["tags"]:
                local_only.add(el.tag)
        if local_only:
            note = f"{len(local_only)} tag(s) seen only in the input mod, unverified: " + ", ".join(sorted(local_only)[:6])
            def_unknowns.append(note)
            print("warn " + note)
    corpus_fields = g["corpus_fields"] if schema is not None else set()
    # Deep checks validate many files before replaying any patches. Index
    # their shared raw Def corpus once, with the current file taking priority.
    if "parents" not in g:
        g["parents"] = {el.get("Name"): el for el in g["merged"] if el.get("Name")}
    parents = ChainMap({el.get("Name"): el for el in root if el.get("Name")}, g["parents"])
    if schema is not None and "references" not in g:
        refs = defaultdict(set)
        for ref_def in g["merged"]:
            def_name = (ref_def.findtext("defName") or "").strip()
            if def_name:
                refs[ref_def.get("Class") or ref_def.tag].add(def_name)
        g["references"] = refs
    references = g.get("references")
    for el in root:
        if not isinstance(el.tag, str): continue
        if schema is not None:
            problems, unknown = schema.check(el, corpus_fields, g["tags"], def_partial, references)
            errs += problems
            def_unknowns.extend(unknown)
        seen, current = [], el
        while current is not None and current.get("ParentName"):
            name = current.get("ParentName")
            if name in seen:
                errs.append(f"{rwschema.describe(el)}: ParentName cycle {' -> '.join([*seen, name])}")
                break
            seen.append(name)
            current = parents.get(name)
            if current is None:
                errs.append(f"{rwschema.describe(el)}: ParentName '{name}' not found")
                break
            if current.tag != el.tag and not (current.get("Class") or el.get("Class")):
                print(f"warn {rwschema.describe(el)}: parent {name!r} is <{current.tag}>, not <{el.tag}>")
        if el.tag.endswith("Def") and el.get("Abstract") != "True" and el.find("defName") is None:
            errs.append(f"<{el.tag}> without defName")
    for e in dict.fromkeys(errs): print(e)
    if errs:
        fail(f"{len(errs)} problem(s). Look up real fields: rimkit find ThingDef.part"
             if schema is not None else
             f"{len(errs)} problem(s). Look up real tags: rg '<tagname>' in Data/Core/Defs")
    print(f"OK defs ({'fields checked against DLL metadata' if schema is not None else 'tags checked against corpus only'})")

class CheckIncomplete(ValueError):
    pass


XPATH_TOKENS = re.compile(r"""'[^']*'|"[^"]*"|[A-Za-z_][\w.:-]*|\d+(?:\.\d+)?|[^\s]""")
HISTORY_VALUE_LIMIT = 1024
HISTORY_NODE_LIMIT = 50


def normalized_xpath(xpath):
    # Tokenization respects literal boundaries and significant whitespace inside
    # a literal. This is a candidate key, not an XPath equivalence proof.
    return tuple(('literal', token[1:-1]) if token.startswith(("'", '"')) else ('syntax', token)
                 for token in XPATH_TOKENS.findall(xpath))


def xml_value(nodes):
    raw = b"".join(etree.tostring(node, encoding="utf-8", with_tail=False) for node in nodes)
    value = {"xml": raw[:HISTORY_VALUE_LIMIT].decode("utf-8", errors="ignore"), "sha256": sha256(raw)}
    if len(raw) > HISTORY_VALUE_LIMIT:
        value["truncation"] = {"truncated": True, "reason": "XML value byte limit",
                               "found": len(raw), "returned": len(raw[:HISTORY_VALUE_LIMIT].decode(
                                   "utf-8", errors="ignore").encode("utf-8"))}
    return value


@dataclass(frozen=True)
class PatchSource:
    path: Path
    digest: str
    package: str | None
    load_order: int | None
    candidate: bool


class PatchHistory:
    def __init__(self, tree, limit):
        self.tree = tree
        self.limit = limit
        self.rows = []
        self.lineage = {}
        self.last = {}
        self.live = {}
        self.input_xpath_count = 0
        self.by_node = defaultdict(list)
        self.by_xpath = defaultdict(list)
        self.hotspots = []
        self.uncertain = False
        self.observed = {}
        self.def_targets = defaultdict(set)

    def begin(self, operation, source, kind, xpath, nodes):
        selected = {}
        root_defs = None
        for node in nodes or []:
            if isinstance(node, etree._Element) and isinstance(node.tag, str):
                address = self.tree.getroottree().getpath(node)
                definition = node
                while definition.getparent() is not None and definition.getparent() is not self.tree:
                    definition = definition.getparent()
                if definition is self.tree:
                    root_defs = set(self.tree)
                elif source.package:
                    self.def_targets[source.package].add(def_key(definition))
                label = definition.findtext("defName") or definition.get("Name")
                if node not in self.lineage:
                    self.lineage[node] = f"N{len(self.lineage) + 1}"
                identity = self.lineage[node]
                self.live[identity] = node
                attr = operation.findtext("attribute") if kind.startswith("PatchOperationAttribute") else None
                selected[identity] = (node, address, label, xml_value([node]), node.get(attr) if attr else None)
        minimum = None
        if xpath is not None and kind.removeprefix("PatchOperation") in (
                "Add", "Insert", "Replace", "Remove", "AddModExtension",
                "AttributeAdd", "AttributeRemove", "AttributeSet", "Test", "Conditional"):
            minimum = 0 if kind == "PatchOperationConditional" else 1
        exact = None
        if source.candidate and xpath is not None and nodes is not None:
            self.input_xpath_count += 1
            exact = expected_patch_matches
        row = {
            "index": len(self.rows) + 1, "package": source.package, "source_file": str(source.path),
            "load_order": source.load_order, "input_operation": source.candidate,
            "source_line": operation.sourceline, "operation_type": kind, "xpath": xpath,
            "actual_matches": len(nodes) if nodes is not None else None,
            "expected_matches": ({"exact": exact} if exact is not None
                                 else {"minimum": minimum} if minimum is not None else None),
            "attribute": operation.findtext("attribute") if kind.startswith("PatchOperationAttribute") else None,
            "status": None, "changed": None, "warnings": [], "unknowns": [],
        }
        self.rows.append(row)
        return row, selected, root_defs

    def finish(self, source, state, replacements, issue=None, *, skipped=False, warnings=()):
        row, selected, root_defs = state
        outcome = "unchecked" if isinstance(issue, CheckIncomplete) else "failed" if issue else (
            "skipped" if skipped else "checked")
        row["warnings"].extend(warnings)
        if issue:
            row["warnings"].append(str(issue))
        uncertain = self.uncertain
        if issue:
            self.uncertain = True
        if outcome == "unchecked" or (uncertain and not skipped):
            row["unknowns"].append("state after an unsupported or failed operation is unchecked")
        captured = []
        changes = {}
        for node_id, (node, address, label, before, attr_before) in selected.items():
            resulting = replacements.get(node, [node])
            if source.package:
                self.def_targets[source.package].update(def_key(el) for el in resulting
                                                        if el.getparent() is self.tree and isinstance(el.tag, str))
            after = xml_value(resulting)
            changed = before["sha256"] != after["sha256"]
            # Preserve identity across a same-key one-for-one replacement.
            # An insertion retains its original anchor. Other replacements end it.
            if node in replacements and node not in resulting:
                self.live.pop(node_id, None)
                if (len(resulting) == 1 and resulting[0].tag == node.tag
                        and resulting[0].get("Name") == node.get("Name")
                        and resulting[0].findtext("defName") == node.findtext("defName")):
                    self.lineage[resulting[0]] = node_id
                    self.live[node_id] = resulting[0]
            captured.append({"id": node_id, "path": address, "def_name_or_abstract": label,
                             "before": before, "after": after,
                             "changed": changed})
            attr = row["attribute"]
            comparison = (attr_before, node.get(attr)) if attr else (before["sha256"], after["sha256"])
            changes[node_id] = (*comparison, changed)
            if row["operation_type"] not in {"PatchOperationConditional", "PatchOperationTest"}:
                self.last[node_id] = {"value": after, "operation": None, "unchecked": uncertain or issue is not None}
        row["status"] = outcome
        if skipped:
            row["changed"] = False
        elif not issue and row["actual_matches"] is not None:
            row["changed"] = any(item[2] for item in changes.values())
        row["selected_nodes"] = captured[:HISTORY_NODE_LIMIT]
        row["selection_found"] = len(captured)
        if source.package and root_defs is not None:
            self.def_targets[source.package].update(def_key(el) for el in root_defs ^ set(self.tree)
                                                    if isinstance(el.tag, str))
        if len(captured) != (row["actual_matches"] or 0):
            row["unknowns"].append("non-element selections have no structural node identity")
        if len(captured) > HISTORY_NODE_LIMIT:
            row["selection_truncation"] = {"truncated": True, "reason": "selected XML node limit",
                                           "found": len(captured), "returned": HISTORY_NODE_LIMIT}
        origin = provenance("rwcheck.patch", "patch_operation", source.path, source.digest,
                            line=row["source_line"], **({"profile": selected_profile} if selected_profile else {}))
        evidence = with_evidence(row, origin)
        row.update(evidence)
        if not skipped and row["xpath"] and row["operation_type"] not in {
                "PatchOperationConditional", "PatchOperationTest"}:
            self.intersections(row, changes, uncertain)
            for node_id in changes:
                self.last[node_id]["operation"] = row["evidence_id"]

    def intersections(self, row, changes, uncertain):
        key = normalized_xpath(row["xpath"])
        candidates = set(self.by_xpath[key])
        for node_id in changes:
            candidates.update(self.by_node[node_id])
        for index in sorted(candidates):
            prior, previous, prior_uncertain = self.observed[index]
            if prior["package"] is None or row["package"] is None or prior["package"] == row["package"]:
                continue
            shared = sorted(changes.keys() & previous.keys())
            if not shared and prior["xpath"] != row["xpath"] and normalized_xpath(prior["xpath"]) != key:
                continue
            types = defaultdict(list)
            if (uncertain or prior_uncertain or row["status"] != "checked" or prior["status"] != "checked"
                    or prior["selection_found"] != prior["actual_matches"]
                    or row["selection_found"] != row["actual_matches"]):
                types["unchecked"].extend(shared)
            elif not shared:
                types["different_target"] = []
            else:
                for node_id in shared:
                    prior_attr, attr = prior["attribute"], row["attribute"]
                    if prior_attr and attr and prior_attr != attr:
                        continue
                    baseline, old, old_changed = previous[node_id]
                    before, after, changed = changes[node_id]
                    if bool(prior_attr) != bool(attr):
                        if changed and old_changed:
                            # An element-level change can intersect an attribute
                            # without establishing that its attribute was touched.
                            types["unchecked"].append(node_id)
                    elif old == after:
                        if changed or old_changed:
                            types["same_result"].append(node_id)
                    elif changed and old_changed:
                        # Continuous changes overwrite. Reversions and divergent
                        # transitions express incompatible results on this slot.
                        kind = ("overwrite" if old == before and baseline != after else "conflicting_result")
                        types[kind].append(node_id)
            for kind, nodes in types.items():
                self.hotspots.append({"kind": kind, "operations": [prior["evidence_id"], row["evidence_id"]],
                                      "packages": [prior["package"], row["package"]],
                                      "node_ids": nodes[:HISTORY_NODE_LIMIT],
                                      **({"truncation": {"truncated": True, "reason": "hotspot node limit",
                                                         "found": len(nodes), "returned": HISTORY_NODE_LIMIT}}
                                         if len(nodes) > HISTORY_NODE_LIMIT else {})})
        index = row["index"]
        self.observed[index] = (row, changes, uncertain)
        self.by_xpath[key].append(index)
        for node_id in changes:
            self.by_node[node_id].append(index)

    def report(self):
        ordered = sorted(self.rows, key=lambda row: row["index"])
        unchecked = [row for row in ordered if row["unknowns"] and row["status"] != "failed"]
        last = {}
        for identity, record in self.last.items():
            node = self.live.get(identity)
            value = record["value"]
            if node is not None:
                # A child operation may have changed a previously observed parent.
                # If an ancestor was removed, the previously selected node is gone.
                value = xml_value([node] if node is self.tree or any(parent is self.tree for parent in node.iterancestors()) else [])
            last[identity] = {**record, "value": value, "unchecked": self.uncertain or record["unchecked"]}
        data = {"patch_history": ordered, "hotspots": self.hotspots,
                "last_values": last, "unchecked_operations": unchecked}
        limits = {}
        for name, records in data.items():
            if len(records) > self.limit:
                limits[name] = {"truncated": True, "reason": "patch history record limit",
                                "found": len(records), "returned": self.limit}
                data[name] = dict(list(records.items())[:self.limit]) if isinstance(records, dict) else records[:self.limit]
        return {**data, "history_truncation": limits,
                "truncated": bool(limits or any(row.get("selection_truncation")
                                               or any("truncation" in node[value]
                                                      for node in row["selected_nodes"] for value in ("before", "after"))
                                               for row in ordered)
                                  or any(item.get("truncation") for item in self.hotspots)
                                  or any("truncation" in item["value"] for item in last.values()))}


def apply_static(operation, data, visit, select, replacements):
    cls = operation.get("Class", "").removeprefix("Verse.")
    if operation.findtext("success", "Normal").strip() != "Normal":
        raise CheckIncomplete(f"{cls} with a success override needs the game loader")
    tree = data["merged"]
    if cls == "PatchOperationSequence":
        operations = operation.find("operations")
        if operations is None:
            raise ValueError("PatchOperationSequence requires operations/li")
        children = [child for child in operations if isinstance(child.tag, str)]
        for child in children:
            if child.tag != "li":
                raise CheckIncomplete(f"PatchOperationSequence expected <li>, found <{child.tag}>")
        for child in children:
            visit(child, sequence_item=True)
        return
    if cls == "PatchOperationFindMod":
        active = data.get("active")
        if active is None:
            raise CheckIncomplete("FindMod needs --profile PATH to select a branch")
        items = operation.findall("./mods/li")
        if not items:
            raise ValueError("PatchOperationFindMod requires mods/li")
        names = set()
        for item in items:
            required, alternatives = xml_requirements(item)
            if required <= active and (not alternatives or alternatives & active):
                if name := (item.text or "").strip().casefold():
                    names.add(name)
        matched = bool(names & data["mod_names"])
    else:
        kind = cls.removeprefix("PatchOperation")
        supported = {"Add", "Insert", "Replace", "Remove", "AddModExtension",
                     "AttributeAdd", "AttributeRemove", "AttributeSet", "Conditional", "Test"}
        if not cls.startswith("PatchOperation") or kind not in supported:
            raise CheckIncomplete(f"{cls or 'missing Class'} requires the game loader")
        xpath = operation.findtext("xpath", "").strip()
        if not xpath:
            raise ValueError(f"{cls} requires xpath")
        nodes = tree.xpath(xpath)
        if not isinstance(nodes, list):
            raise ValueError(f"XPath must select nodes: {xpath}")
        select(nodes)
        matched = bool(nodes)
        if kind != "Conditional":
            if not matched:
                hint = rwschema.inherited_hint(tree, xpath, replacing=kind == "Replace")
                from rimkit.diagnostics import patch_advice
                failure = ValueError(f"XPath matches nothing in raw Defs: {xpath}"
                                     + (f"; {hint}" if hint else ""))
                failure.repair = patch_advice(tree, operation, xpath, hint)
                raise failure
            if kind != "Test":
                mutate_static(kind, operation, nodes, replacements)
            return
    branch = operation.find("match" if matched else "nomatch")
    if branch is not None:
        visit(branch)


def mutate_static(kind, operation, nodes, replacements):
    if any(not isinstance(node, etree._Element) or not isinstance(node.tag, str) for node in nodes):
        raise CheckIncomplete(f"{kind} on non-element XPath targets needs the game loader")
    value = operation.find("value")
    order = operation.findtext("order", "Prepend" if kind == "Insert" else "Append")
    values = list(value) if value is not None else []
    if kind in ("Add", "Insert") and order not in ("Append", "Prepend"):
        raise ValueError(f"invalid {kind} order {order!r}")
    attribute = operation.findtext("attribute")
    if kind.startswith("Attribute"):
        if not attribute:
            raise ValueError(f"{kind} requires attribute")
        if kind == "AttributeAdd" and all(attribute in node.attrib for node in nodes):
            raise ValueError(f"attribute {attribute!r} already present on all targets")
        if kind == "AttributeRemove" and all(attribute not in node.attrib for node in nodes):
            raise ValueError(f"attribute {attribute!r} absent on all targets")
    if kind in ("Add", "Insert", "Replace", "AddModExtension"):
        if value is None:
            raise ValueError(f"{kind} requires value")
        if (value.text or "").strip() or any((child.tail or "").strip() for child in values):
            raise CheckIncomplete(f"{kind} with raw text needs the game loader")
    for node in nodes:
        children = [deepcopy(child) for child in values]
        if kind == "Add":
            if order == "Prepend":
                for child in reversed(children):
                    node.insert(0, child)
            else:
                node.extend(children)
        elif kind == "AddModExtension":
            extensions = node.find("modExtensions")
            if extensions is None:
                extensions = etree.SubElement(node, "modExtensions")
            extensions.extend(children)
        elif kind in ("Replace", "Remove", "Insert"):
            parent = node.getparent()
            if parent is None:
                raise CheckIncomplete(f"{kind} of the Def document root needs the game loader")
            index = parent.index(node) + (kind == "Insert" and order == "Append")
            if kind != "Insert":
                parent.remove(node)
                replacements[node] = children
            for offset, child in enumerate(reversed(children) if kind == "Insert" and order == "Append" else children):
                parent.insert(index + offset, child)
            if kind == "Insert":
                replacements[node] = sorted([node, *children], key=parent.index)
        else:
            if kind == "AttributeRemove":
                node.attrib.pop(attribute, None)
            elif kind == "AttributeSet" or attribute not in node.attrib:
                node.set(attribute, operation.findtext("value", ""))


def check_operation(operation, data, history, source, *, sequence_item=False):
    cls = operation.get("Class", "").removeprefix("Verse.")
    xpath = operation.findtext("xpath", "").strip() or None
    state = None
    replacements = {}
    issue = None
    skipped = False
    warnings = []

    def select(nodes):
        nonlocal state
        if state is None and history is not None:
            state = history.begin(operation, source, cls, xpath, nodes)
            if nodes is not None and source.candidate and expected_patch_matches is not None:
                if len(nodes) != expected_patch_matches:
                    raise ValueError(f"XPath match count: expected {expected_patch_matches}, found {len(nodes)}: {xpath}")

    def visit(child, *, sequence_item=False):
        select(None)
        check_operation(child, data, history, source, sequence_item=sequence_item)

    try:
        required, alternatives = xml_requirements(operation)
        if required or alternatives:
            if sequence_item:
                active = data.get("active")
                if active is None:
                    raise CheckIncomplete("conditional sequence item needs --profile PATH")
                skipped = not required <= active or bool(alternatives and not alternatives & active)
            else:
                warnings.append(f"line {operation.sourceline}: MayRequire/MayRequireAnyOf ignored on <{operation.tag}>")
        container = operation.find("operations") if cls == "PatchOperationSequence" else None
        if not skipped and container is not None and any(xml_requirements(container)):
            warnings.append(f"line {container.sourceline}: MayRequire/MayRequireAnyOf ignored on <operations>")
        if not skipped:
            apply_static(operation, data, visit, select, replacements)
    except (ValueError, etree.XPathError) as exc:
        issue = exc
        if str(exc).startswith("line "):
            raise
        located = type(exc)(f"line {operation.sourceline}: {exc}")
        located.repair = getattr(exc, "repair", None)
        raise located from exc
    finally:
        select(None)
        if state is not None:
            history.finish(source, state, replacements, issue, skipped=skipped, warnings=warnings)
        elif warnings:
            for warning in warnings:
                print("warn " + warning)


def patch_operations(root):
    if root.tag != "Patch":
        raise ValueError("root element must be <Patch> with <Operation> children")
    ops = [child for child in root if isinstance(child.tag, str)]
    if not ops or any(child.tag != "Operation" for child in ops):
        raise ValueError("expected one or more top-level <Operation> elements")
    return ops


def patch_inputs(path):
    if history_replay:
        for index, package in enumerate(profile.order, 1):
            mod = profile.resolve(package)
            for source in mod.files("Patches", "*.xml", profile.release, profile.active):
                candidate = source.resolve() == path
                yield source.resolve(), package, index, candidate
                if candidate:
                    return
    yield path, patch_package, len(profile.order) + 1 if history_replay else None, True


def cmd_patch(args):
    global patch_history
    path = Path(args[0]).resolve()
    data = game_data(args[0])
    patch_history = PatchHistory(data["merged"], history_limit) if json_output else None
    prior_unchecked = False
    for filepath, package, order, candidate in patch_inputs(path):
        digest = file_hash(filepath)
        source = PatchSource(filepath, digest, package, order, candidate)
        try:
            root = read_xml(filepath)
            ops = patch_operations(root)
            if file_hash(filepath) != digest:
                fail(f"patch source changed during check: {filepath}", "stale_index")
        except (ValueError, etree.XMLSyntaxError) as exc:
            if candidate:
                fail(str(exc))
            state = patch_history.begin(etree.Element("Operation"), source, "file", None, None)
            patch_history.finish(source, state, {}, CheckIncomplete(str(exc)))
            prior_unchecked = True
            continue
        for operation in ops:
            try:
                check_operation(operation, data, patch_history, source)
            except (ValueError, etree.XPathError) as exc:
                if not candidate:
                    continue
                if isinstance(exc, CheckIncomplete):
                    if json_output:
                        fail(str(exc), "unchecked", 2)
                    print(f"UNCHECKED {exc}")
                    sys.exit(2)
                if patch_history is not None and prior_unchecked:
                    fail(f"cannot verify input after incomplete profile replay: {exc}", "unchecked", 2)
                fail(str(exc), repair=getattr(exc, "repair", None))
        if candidate:
            break
        prior_unchecked = patch_history.uncertain
    if json_output and not data["checked_sources"]:
        fail("no Def XML corpus was available", "source_missing")
    if patch_history is not None and patch_history.uncertain:
        fail("profile patch replay was incomplete", "unchecked", 2)
    if expected_patch_matches is not None and patch_history.input_xpath_count != 1:
        fail("--expect-matches requires exactly one input XPath operation")
    print(f"OK patch ({len(ops)} top-level operations; checked against raw Defs)")


def cmd_mod(args):
    """About.xml, LoadFolders, duplicate defNames, texPath existence, patch/def well-formedness. Ideas from RimWorldForge validator."""
    deep = "--deep" in args[1:]
    d = args[0].rstrip("/"); errs, warns = [], []
    ab = d + "/About/About.xml"
    if not os.path.isfile(ab): fail("About/About.xml missing")
    try: r = etree.parse(ab).getroot()
    except Exception as e: fail(f"About.xml not well-formed: {str(e)[:100]}")
    for t in ("name", "author", "packageId", "description"):
        if not (r.findtext(t) or "").strip(): errs.append(f"About.xml: empty <{t}>")
    pid = (r.findtext("packageId") or "").strip()
    if pid and (not re.match(r"^[A-Za-z0-9_.-]+$", pid) or "." not in pid): errs.append("About.xml: packageId must be dot-qualified, e.g. author.modname")
    vers = [(li.text or "").strip() for li in r.findall("./supportedVersions/li")]
    if "1.6" not in vers: warns.append("About.xml: supportedVersions has no 1.6")
    lf = d + "/LoadFolders.xml"
    folders = [d]
    if os.path.isfile(lf):
        try:
            lr = etree.parse(lf).getroot()
            blocks = {n.tag.lstrip("vV") for n in lr if isinstance(n.tag, str)}
            if "1.6" in vers and "1.6" not in blocks: warns.append("LoadFolders.xml: no <v1.6> block")
            for li in lr.iter("li"):
                t = (li.text or "").strip()
                if t and not os.path.isdir(os.path.normpath(d + "/" + t)): warns.append(f"LoadFolders.xml: folder missing: {t}")
            mod = Mod.read(Path(d))
            active = (profile.active if profile is not None else set()) | {mod.id}
            folders = [str(folder) for folder in mod.folders("1.6", active)] or [d]
        except Exception as e: errs.append(f"LoadFolders.xml not well-formed: {str(e)[:80]}")
    else:
        try:
            mod = Mod.read(Path(d))
            active = (profile.active if profile is not None else set()) | {mod.id}
            folders = [str(folder) for folder in mod.folders("1.6", active)] or [d]
        except Exception:
            folders = [x for x in (d + "/1.6", d) if os.path.isdir(x)][:1] or [d]
    names, seen_tex = {}, set()
    def_files, patch_files = [], []
    try:
        mod = Mod.read(Path(d))
        active = (profile.active if profile is not None else set()) | {mod.id}
        release = profile.release if profile is not None else rwenv.GAME_VERSION
        def_files = mod.files("Defs", "*.xml", release, active)
        patch_files = mod.files("Patches", "*.xml", release, active)
    except Exception:
        def_files = [f for fo in folders for f in sorted(glob.glob(fo + "/Defs/**/*.xml", recursive=True))]
        patch_files = [f for fo in folders for f in sorted(glob.glob(fo + "/Patches/**/*.xml", recursive=True))]
    for f in def_files:
            fo = str(next((folder for folder in folders if Path(f).is_relative_to(Path(folder))), Path(d)))
            try: tr = etree.parse(f).getroot()
            except Exception as e: errs.append(f"{os.path.relpath(f, d)}: not well-formed: {str(e)[:70]}"); continue
            if tr.tag != "Defs": errs.append(f"{os.path.relpath(f, d)}: root must be <Defs>"); continue
            for el in tr:
                if not isinstance(el.tag, str): continue
                dn = (el.findtext("defName") or "").strip()
                if dn:
                    k = (el.tag, dn)
                    if k in names: errs.append(f"duplicate {el.tag} defName {dn} (also in {names[k]})")
                    else: names[k] = os.path.relpath(f, d)
            for tp in tr.iter("texPath"):
                t = (tp.text or "").strip()
                if not t or t in seen_tex: continue
                seen_tex.add(t)
                base = os.path.join(fo, "Textures", t.replace("\\", "/"))
                par = os.path.dirname(base)
                ok = any(os.path.isfile(base + e) for e in (".png", ".dds", ".jpg", ".tga")) or (
                    os.path.isdir(par) and any(x.lower().startswith(os.path.basename(base).lower() + "_") for x in os.listdir(par)))
                if (not ok and not os.path.isdir(base) and not glob.glob(GAME + "/Data/*/Textures/" + t + "*")
                        and not vanilla_texture(t)):
                    warns.append(f"texPath '{t}': no local texture and no Core/DLC Def uses it")
    for f in patch_files:
        try:
            if etree.parse(f).getroot().tag != "Patch": warns.append(f"{os.path.relpath(f, d)}: root should be <Patch>")
        except Exception as e: errs.append(f"{os.path.relpath(f, d)}: not well-formed: {str(e)[:70]}")
    # Run every real Def and patch check in this process. game_data() is cached
    # across them, so the active game/profile and the mod's uninstalled sibling
    # Defs form one consistent corpus without rescanning the game for each file.
    has_live_corpus = any(Path(root).is_dir() for root in glob.glob(GAME + "/Data/*/Defs"))
    if deep and (def_files or patch_files) and not (has_live_corpus or profile is not None):
        def_unknowns.append("no game corpus: Def fields and patch targets unchecked")
    if deep and (def_files or patch_files) and (has_live_corpus or profile is not None):
        # About.xml identifies the owning mod even when the folder is not installed.
        game_data(str(Path(d) / "About" / "About.xml"))
        for kind, paths in (("def", def_files), ("patch", patch_files)):
            for path in paths:
                capture = io.StringIO()
                try:
                    with contextlib.redirect_stdout(capture):
                        if kind == "patch":
                            cmd_patch([str(path)])
                        else:
                            cmd_def([str(path)])
                except CheckFailure as exc:
                    problem = capture.getvalue().strip().splitlines()
                    detail = next((msg for msg in problem if not msg.startswith("warn ")), str(exc))
                    if getattr(exc, "repair", None):
                        detail += " Review " + json.dumps(exc.repair, ensure_ascii=False)
                    errs.append(f"{os.path.relpath(path, d)}: {detail}")
                except SystemExit as exc:
                    detail = capture.getvalue().strip().splitlines()
                    errs.append(f"{os.path.relpath(path, d)}: " + (detail[-1] if detail else "check failed"))
    for w in warns: print("warn " + w)
    for e in errs: print(e)
    if errs: fail(f"{len(errs)} problem(s)")
    print(f"OK mod ({len(names)} defs, {len(warns)} warning(s)). Next: rimkit test {d}")

def json_static_check(command, args):
    source = Path(args[0]) if command != "mod" else Path(args[0]) / "About/About.xml"
    digest = file_hash(source) if source.is_file() else None
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output):
            commands[command](args)
    except CheckFailure as exc:
        payload = error(json_operation, exc.status, str(exc), exit_code=None, diagnostics=[],
                        error=str(exc))
        payload["warnings"].extend(output.getvalue().splitlines())
        if getattr(exc, "repair", None):
            payload["repair"] = exc.repair
        if command == "def":
            payload["unknowns"] = list(dict.fromkeys(def_unknowns))
            payload["schema_source"] = def_schema_source
        if command == "patch" and patch_history is not None:
            history = patch_history.report()
            payload.update(history)
            payload["evidence"] = [row["evidence_id"] for row in history["patch_history"]]
        return emit(with_levels(payload), exc.code)
    if digest is not None and file_hash(source) != digest:
        fail(f"XML input changed during check: {source}", "stale_index")
    origin = provenance(
        json_operation, "mod_metadata" if command == "mod" else "xml", source, digest,
        **({"profile": selected_profile} if selected_profile else {}))
    row = with_evidence({"output": output.getvalue()}, origin)
    refs = command in {"def", "patch"}
    levels = ["syntax_valid"]
    if refs and not (command == "def" and (def_schema_source != "pe_metadata" or def_partial or
            any("not in the indexed" in u or "reference" in u or "not indexed" in u for u in def_unknowns))):
        levels.append("references_valid")
    history = patch_history.report() if command == "patch" else {}
    ids = [row["evidence_id"], *(item["evidence_id"] for item in history.get("patch_history", []))]
    return emit(with_levels(envelope(
        json_operation, "checked", results=[row], evidence=ids,
        warnings=[line for line in output.getvalue().splitlines() if line.startswith("warn ")],
        unknowns=list(dict.fromkeys(def_unknowns)),
        **({"schema_source": def_schema_source} if command == "def" else {}),
        syntax_valid=True, references_valid=True if "references_valid" in levels else None, compiled=None,
        checked_sources=_data.get("checked_sources", []), **history), *levels))


commands = {"cs": cmd_cs, "def": cmd_def, "patch": cmd_patch, "csproj": cmd_csproj, "mod": cmd_mod}


def main():
    global json_output, json_operation, profile, selected_profile, patch_history
    global history_replay, history_limit, patch_package, expected_patch_matches
    patch_history = None
    expected_patch_matches = None
    history_limit = 200
    patch_package = None
    args = sys.argv[1:]
    json_output = "--json" in args
    history_replay = "--history" in args
    args = [arg for arg in args if arg not in ("--json", "--history")]
    config = os.environ.get("RIMWORLD_MODSCONFIG") or (str(ENV.mods_config) if ENV.mods_config.is_file() else None)
    if args[:1] == ["--profile"] and len(args) >= 2:
        config, args = args[1], args[2:]
    global source_config
    source_config = config
    if len(args) < 2 or args[0] not in commands:
        if json_output:
            return emit(with_levels(error("rwcheck", "invalid_input", "expected a check and its input")), 2)
        print(__doc__)
        return 2
    command = args[0]
    json_operation = f"rwcheck.{command}"
    try:
        if history_replay and (not json_output or command != "patch" or not config):
            fail("--history requires --json, patch and a selected --profile")
        if json_output and command == "patch":
            options = args[2:]
            args = args[:2]
            while options:
                if len(options) < 2:
                    fail("patch history options require a value")
                option, value, *options = options
                if option == "--package" and re.fullmatch(r"[a-zA-Z0-9_.-]+", value):
                    patch_package = value.lower()
                elif option == "--history-limit" and value.isdecimal() and 0 < int(value) <= 10000:
                    history_limit = int(value)
                elif option == "--expect-matches" and value.isdecimal():
                    expected_patch_matches = int(value)
                else:
                    fail(f"invalid patch history option: {option}")
        if json_output and command != "cs" and len(args) != 2 and not (
                command == "mod" and len(args) == 3 and args[2] == "--deep"):
            fail(f"{command} expects exactly one input")
        if config and (command in ("def", "patch") or command == "mod" and "--deep" in args):
            if json_output:
                try:
                    digest = file_hash(config)
                    profile = Profile(config)
                    profile.assert_complete()
                    if profile.version != "1.6":
                        raise ValueError(f"unsupported profile version {profile.version}")
                except (ValueError, OSError, etree.XMLSyntaxError) as exc:
                    fail(str(exc), "profile_missing")
                if file_hash(config) != digest:
                    fail(f"profile changed during check: {config}", "stale_index")
                selected_profile = profile_provenance(profile, digest)
            else:
                profile = Profile(config)
        if json_output and command in ("def", "patch", "mod"):
            return json_static_check(command, args[1:])
        return commands[command](args[1:])
    except (ValueError, OSError, etree.XMLSyntaxError, subprocess.TimeoutExpired) as exc:
        if json_output:
            status = getattr(exc, "status", "tool_failure")
            return emit(with_levels(error(json_operation, status, str(exc),
                                          exit_code=None, diagnostics=[], error=str(exc))),
                        getattr(exc, "code", 1))
        fail(str(exc))


if __name__ == "__main__":
    sys.exit(main())
