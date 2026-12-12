"""rimkit find: look up REAL RimWorld 1.6 API and defs (game + source packages). Never guess a name; ask this first.

  rimkit find Type              declaration, base chain, public/protected members from DLL metadata (capped)
  rimkit find Type.part         only members whose name contains 'part' (also searches base classes)
  rimkit find --all Type.part   include private and internal members
  rimkit find -s 'text'         grep game C# + source-package C#, 30 hits max (file:line:text)
  rimkit find -d defName        show the Def XML (Core, DLCs, source packages) for a defName
  rimkit find -d NAME --effective [--mod DIR] [--profile PATH]   inherited XML after static patch replay
  rimkit find -d NAME --impact [--mod DIR] [--profile PATH]      descendants, references and patches
  rimkit find -d NAME --field PATH [--compare-runtime FILE]    follow one value and its owner
  rimkit find -d NAME --parents|--children|--references         select one relationship
  rimkit find Type.Member --callers|--callees|--overrides|--implementations [--index FILE]
  rimkit find -t tagName        show 5 real usages of an XML tag (learn the correct shape)
  rimkit find -f 'substr'       list type names containing substr

  rimkit find --context MOD     loaded folders, assemblies, source roots and entry files
  rimkit find --in MOD -s TERM  find existing C# and XML usage in one installed mod or checkout
  rimkit find --in MOD -d NAME  find a Def or abstract parent in that mod's loaded XML
  rimkit find --dll DLL TYPE [MEMBER]  inspect a fully qualified type in an actual assembly
  rimkit find --signature DLL TYPE MEMBER [--params TYPE ...]  exact PE metadata, including private methods

MOD is a packageId or a path to a folder with About/About.xml. Set
RIMWORLD_MODSCONFIG to point at an alternate ModsConfig.xml.

Type lookups read PE metadata of Assembly-CSharp.dll and the source packages'
DLLs (bin/rwtypeindex.py, cached by SHA-256). Without .NET or the DLL they fall
back to the decompiled text and say so ("lookup": "source_text").

Source packages (bin/rwsources.py): mods whose Source/, Defs/ and DLLs are read
like the game's. None by default; RIMKIT_SOURCE_PACKAGES sets the list
(comma separated); --with-source PKG adds one for a single call.

Decompiled game source: `rimkit decomp` writes it to decomp/Assembly-CSharp (or RIMKIT_DECOMP).
"""
import base64
import glob, json, os, re, subprocess, sys
from pathlib import Path

from lxml import etree
from rimkit.modprofile import CONFIG, WORKSHOP, Profile, read_xml
from rimkit import env as rwenv
from rimkit import sources as rwsources
from rimkit import typeindex as rwtypeindex
from rimkit.report import emit, envelope, error, file_hash, profile_provenance, provenance, sha256, with_evidence

HOME = os.path.expanduser("~")  # only shortens displayed paths
ENV = rwenv.environment()
GAME = str(ENV.game)
KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
DECOMP = str(rwenv.decomp_dir())
# Filled by configure_sources() from rwsources: the decompiled game plus the
# Source/ and Defs/ folders of the configured source packages (none by default).
PACKAGES = []
CS_ROOTS = [DECOMP]
DEF_ROOTS = glob.glob(GAME + "/Data/*/Defs")
CAP = 90
ILSPY = rwenv.ilspycmd()
ILSPY_ENV = rwenv.ilspy_env()
SIGNATURE_HELPER = Path(KIT) / "metadata/bin/Release/net8.0/Signatures.dll"
json_output = False
show_all = False  # --all: include private and internal members
_type_index = None
index_problems = []

def rg(*a):
    p = subprocess.run(["rg", "--sort", "path", "--no-heading", "-n", *a], capture_output=True, text=True)
    return p.stdout.splitlines()


def rg_rows(*args):
    proc = subprocess.run(["rg", "--sort", "path", "--json", *args], capture_output=True, text=True)
    if proc.returncode not in (0, 1):
        raise LookupFailure("tool_failure", proc.stderr.strip() or "rg failed")
    for event in map(json.loads, proc.stdout.splitlines()):
        if event["type"] == "match":
            match = event["data"]
            yield (rg_text(match["path"], filename=True), match["line_number"],
                   rg_text(match["lines"]).rstrip("\r\n"),
                   [rg_text(item["match"]) for item in match["submatches"]])


def rg_text(value, filename=False):
    if "text" in value:
        return value["text"]
    raw = base64.b64decode(value["bytes"])
    return os.fsdecode(raw) if filename else raw.decode(errors="replace")

DECL = r"^\s*(?:public |internal |protected |private )*(?:static |abstract |sealed |partial |unsafe )*(class|struct|enum|interface) %s\b"

def find_type(name):
    hits = []
    for root in cs_roots():
        args = ("-g", "*.cs", "-e", DECL % re.escape(name), root)
        if json_output:
            hits.extend((file, line, text.strip()) for file, line, text, _ in rg_rows(*args))
        else:
            for hit in rg(*args):
                file, line, text = hit.split(":", 2)
                hits.append((file, int(line), text.strip()))
    return hits


def member_lines(path, start, lines=None):
    out = []
    if lines is None:
        lines = Path(path).read_text(errors="ignore").splitlines()
    for i in range(start, len(lines)):
        l = lines[i]
        if i > start and re.match(r"^(public|internal|class|struct|enum|interface|abstract|sealed|static)\b", l): break
        m = re.match(r"^\t(public|protected|internal protected|protected internal)\s+(.*)$", l)
        if not m: continue
        s = m.group(0).strip()
        if "(" in s:  # method/ctor/property-with-call: keep through the closing paren, defaults included
            s = re.split(r"\)\s*(?:\{|=>|where |:)", s + " {")[0].rstrip(" ;{")
            if s.count("(") > s.count(")"): s += ")"
        else:
            s = re.split(r"\s*(\{|=>| = )", s)[0].rstrip(";").strip()
        if s: out.append((i + 1, s))
    return out

def decl_info(txt):
    m = re.search(r"(?:class|struct|interface)\s+\w+(?:<[^>]*>)?\s*:\s*([^{]+)", txt)
    base = m.group(1).strip() if m else ""
    return [b.strip() for b in base.split(",")] if base else []

def chain(name, seen=None):
    seen = seen or set(); out = []
    cur = name
    while cur and cur not in seen:
        seen.add(cur)
        h = find_type(cur.split("<")[0])
        if not h: break
        bases = decl_info(h[0][2])
        out.append((cur, h[0]))
        cur = bases[0] if bases and not bases[0].startswith("I") else (bases[1] if len(bases) > 1 else None)
    return out

def cmd_type_text(arg):
    name, _, part = arg.partition(".")
    ch = chain(name)
    if not ch:
        names = fuzzy(name) or index_suggestions(name)
        print(f"NOT FOUND: type '{name}' in the "
              + ("metadata index or " if type_index().indexes else "") + "configured C# source trees." + (f" Similar: {', '.join(names[:10])}" if names else ""))
        print(f"next: rimkit find -f {name[:6]} lists type names; rimkit find -s '{name}' finds it in C# text")
        sys.exit(1)
    top = ch[0][1]
    ns = ""
    for l in open(top[0], encoding="utf-8", errors="ignore"):
        m = re.match(r"namespace ([\w.]+)", l)
        if m: ns = m.group(1); break
    print(f"{ns}.{name}  ({top[0].replace(HOME, '~')}:{top[1]})")
    print("decl: " + top[2])
    print("chain: " + " > ".join(c[0] for c in ch))
    shown = 0
    for tname, (f, ln, _) in (ch if part else ch[:1]):
        ms = member_lines(f, ln - 1)
        if part: ms = [m for m in ms if part.lower() in m[1].lower()]
        if not ms: continue
        print(f"-- {tname}")
        for n, s in ms:
            print(f"{n}: {s}"); shown += 1
            if shown >= CAP:
                print(f"... capped at {CAP}. Narrow with: rimkit find {name}.<part>"); return
    if part and shown == 0: print(f"no member containing '{part}' in {name} or its bases")


# ---- Type lookup from PE metadata (P4) --------------------------------------

def index_assemblies():
    """Assembly-CSharp.dll, then every DLL of the configured source packages."""
    pinned = {"0harmony.dll", "assembly-csharp.dll"}
    return [ENV.managed_dir / "Assembly-CSharp.dll", *(
        path for package in PACKAGES for path in package.assemblies
        if path.name.casefold() not in pinned)]


def type_index():
    global _type_index
    if _type_index is None:
        indexes = []
        for dll in index_assemblies():
            try:
                index = rwtypeindex.load(dll)
            except rwtypeindex.IndexUnavailable as exc:
                index_problems.append(str(exc))
                continue
            if package := rwsources.owner(dll, PACKAGES):
                index["package"] = package
            indexes.append(index)
        _type_index = rwtypeindex.TypeIndex(indexes)
    return _type_index


def fallback_note(name):
    """Why a type lookup is answered from decompiled text, or None."""
    if index_problems and not type_index().indexes:
        return "metadata index unavailable (" + "; ".join(index_problems[:2]) + \
               "); answered from decompiled text, not verified against the DLL"
    where = ", ".join(Path(index["assembly"]).name for index in type_index().indexes)
    extra = f"; also failed: {'; '.join(index_problems[:2])}" if index_problems else ""
    return f"type {name!r} is not in the metadata of {where}{extra}; text match only, not verified against a DLL"


def decomp_file(record):
    namespace = record.get("namespace") or ""
    outer = rwtypeindex.short(record.get("declaring_type") or record["name"]).split("+")[0]
    if record.get("declaring_type"):
        top = rwtypeindex.plain(record["declaring_type"]).split("+")[0]
        namespace, outer = (top.rsplit(".", 1) + [""])[:2] if "." in top else ("", top)
    for folder in (namespace, namespace.replace(".", "/")):
        path = Path(DECOMP) / folder / f"{outer}.cs"
        if namespace and path.is_file():
            return path
    return None


def indexed(arg):
    """(types, part, chain rows, member rows, hidden count) for ARG, or None."""
    index = type_index()
    found, part = index.split(arg)
    if not found:
        return None
    found.sort(key=lambda item: (item[0], item[1]["name"]))
    order, record = found[0]
    chain = index.chain(order, record)
    rows, hidden = [], 0
    for link_order, link in (chain if part else chain[:1]):
        if link_order is None:
            continue
        everything = rwtypeindex.members(link, include_all=True)
        shown = rwtypeindex.members(link, include_all=show_all)
        if part:
            needle = part.casefold()
            everything = [m for m in everything if needle in m["name"].casefold()]
            shown = [m for m in shown if needle in m["name"].casefold()]
        hidden += len(everything) - len(shown)
        rows.extend((link_order, link, member) for member in shown)
    return found, part, chain, rows, hidden


def chain_names(chain):
    return [rwtypeindex.plain(item["name"]) if order is not None else item for order, item in chain]


def cmd_type(arg):
    result = indexed(arg)
    if result is None:
        note = fallback_note(arg)
        print(f"note: {note}", file=sys.stderr)
        return cmd_type_text(arg)
    found, part, chain, rows, hidden = result
    index = type_index()
    order, record = found[0]
    dll, digest = index.assembly(order)
    package = index.indexes[order].get("package")
    print(f"{rwtypeindex.plain(record['name'])}  ({Path(dll).name}{f' from {package}' if package else ''}, "
          f"sha256 {digest[:12]})")
    print("decl: " + rwtypeindex.type_declaration(record))
    print("chain: " + " > ".join(chain_names(chain)))
    if source := decomp_file(record):
        print(f"source: {str(source).replace(HOME, '~')}  (method bodies; rimkit find --dll for the exact DLL)")
    if len(found) > 1:
        print("also: " + ", ".join(
            f"{rwtypeindex.plain(r['name'])} ({Path(index.assembly(o)[0]).name})" for o, r in found[1:6]))
    current = None
    for shown, (link_order, link, member) in enumerate(rows):
        if shown >= CAP:
            print(f"... capped at {CAP}. Narrow with: rimkit find {arg.split('.')[0]}.<part>")
            break
        if link is not current:
            current = link
            print(f"-- {rwtypeindex.plain(link['name'])}")
        print(member["signature"])
    if part and not rows:
        print(f"no member containing '{part}' in {rwtypeindex.plain(record['name'])} or its bases")
    if hidden and not show_all:
        print(f"({hidden} private/internal member(s) hidden; add --all to show them)")


def index_suggestions(name):
    import difflib
    index = type_index()
    if not index.indexes:
        return []
    names = index.names(name.split(".")[0]) or difflib.get_close_matches(
        name.split(".")[0], list(index.by_short), n=10, cutoff=0.6)
    return names[:10]


def json_index_names(term, operation):
    index = type_index()
    names = index.names(term)
    matches = []
    for name in names[:40]:
        order, record = index.locate(name)
        dll, digest = index.assembly(order)
        matches.append(with_evidence(
            {"type": rwtypeindex.plain(record["name"]), "assembly": dll, "source_kind": "pe_metadata"},
            provenance(operation, "pe_metadata", dll, digest, assembly_path=dll, assembly_sha256=digest,
                       metadata_token=record.get("metadata_token"))))
    report = envelope(operation, "found" if names else "not_found",
                      results=names[:40], matches=matches, truncated=len(names) > 40,
                      evidence=[item["evidence_id"] for item in matches],
                      unknowns=[] if names else ["no type name matched the substring"],
                      **search_scope(term, [i["assembly"] for i in index.indexes]))
    report["lookup"] = "pe_metadata"
    return report


def json_type(arg):
    result = indexed(arg)
    if result is None:
        report = json_type_text(arg)
        if type_index().indexes and report["status"] in ("source_missing", "not_found"):
            operation = report["operation"]
            report = lookup_report(operation, [], {
                **search_scope(arg, [i["assembly"] for i in type_index().indexes], [
                    *[i["assembly"] for i in type_index().indexes], *CS_ROOTS]),
                "suggestions": index_suggestions(arg) or report.get("suggestions", [])})
        report["lookup"] = "source_text"
        report["unknowns"] = [*report.get("unknowns", []), fallback_note(arg)]
        return report
    found, part, chain, rows, hidden = result
    index = type_index()
    operation = "rwfind.member" if part else "rwfind.type"
    order, record = found[0]
    sources = [index_["assembly"] for index_ in index.indexes]
    scope = search_scope(arg, sources)
    unknowns = ["metadata shows declarations only; read method bodies with rimkit find --dll or the decompiled source"]
    if index_problems:
        unknowns.append("some assemblies were not indexed: " + "; ".join(index_problems[:3]))

    def origin(item_order, token):
        dll, digest = index.assembly(item_order)
        fields = {"assembly_path": dll, "assembly_sha256": digest, "metadata_token": token}
        if package := index.indexes[item_order].get("package"):
            fields["package"] = package
        return dll, provenance(operation, "pe_metadata", dll, digest, **fields)

    out = []
    if part:
        for link_order, link, member in rows:
            dll, prov = origin(link_order, member["metadata_token"])
            out.append(with_evidence({
                "type": rwtypeindex.plain(link["name"]), "member": member["name"],
                "member_kind": member["kind"], "signature": member["signature"],
                "access": member["access"], "static": member["static"],
                "assembly": dll, "source_kind": "pe_metadata",
                **({"package": prov["package"]} if "package" in prov else {}),
            }, prov))
    else:
        dll, prov = origin(order, record.get("metadata_token"))
        source = decomp_file(record)
        out.append(with_evidence({
            "type": rwtypeindex.plain(record["name"]), "member": None, "signature": None,
            "kind": record.get("kind"), "declaration": rwtypeindex.type_declaration(record),
            "chain": chain_names(chain), "assembly": dll, "source_kind": "pe_metadata",
            "members": [m["signature"] for _, _, m in rows[:CAP]],
            **({"source_file": str(source)} if source else {}),
            **({"package": prov["package"]} if "package" in prov else {}),
        }, prov))
    if not out:
        scope["suggestions"] = [m["name"] for m in rwtypeindex.members(record, True)][:10]
    report = lookup_report(operation, out[:CAP], scope, truncated=len(out) > CAP or (
        not part and len(rows) > CAP), unknowns=unknowns)
    report["lookup"] = "pe_metadata"
    report["hidden_members"] = hidden
    if len(found) > 1:
        report["alternatives"] = [rwtypeindex.plain(r["name"]) for _, r in found[1:10]]
    return report


class LookupFailure(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def cs_roots():
    return [root for root in CS_ROOTS if os.path.isdir(root)] if json_output else CS_ROOTS


def search_scope(query, roots, configured=None, **extra):
    return {
        "query": query, "checked_sources": [str(Path(root).resolve()) for root in roots],
        "configured_sources": [str(Path(root).resolve()) for root in
                               (roots if configured is None else configured)],
        "suggestions": [], **extra,
    }


def lookup_report(operation, rows, scope, *, truncated=False, unknowns=()):
    if not rows:
        unknowns = [*unknowns, "the query found no match in the checked sources"]
    return envelope(operation, "found" if rows else "not_found",
                    results=rows, evidence=[row["evidence_id"] for row in rows
                                           if isinstance(row, dict)],
                    truncated=truncated, unknowns=list(unknowns), **scope)


def source_results(operation, rows, profile=None):
    snapshots = {}
    results = []
    for row in rows:
        path = row["file"]
        if path not in snapshots:
            raw = Path(path).read_bytes()
            snapshots[path] = sha256(raw), raw.decode(errors="replace").splitlines()
        digest, lines = snapshots[path]
        fields = {"profile": profile} if profile is not None else {}
        if row.get("line") is not None:
            number = row["line"]
            expected = row.pop("_matched_line", None)
            if expected is not None and (number > len(lines) or lines[number - 1] != expected):
                raise LookupFailure("stale_index", f"source changed during lookup: {path}")
            fields["line"] = number
        row.update(package_fields(path))
        results.append(with_evidence(row, provenance(
            operation, row.get("source_kind", source_kind(path)), path, digest, **fields)))
    return results


def json_type_text(arg):
    name, _, part = arg.partition(".")
    operation = "rwfind.member" if part else "rwfind.type"
    roots = cs_roots()
    scope = search_scope(arg, roots, CS_ROOTS)
    unknowns = ["source lookup does not resolve private members or confirm installed DLL signatures"]
    if not roots:
        return error(operation, "source_missing", "no configured C# source tree exists",
                     unknowns=unknowns, **scope)
    ch = chain(name)
    if not ch:
        return lookup_report(operation, [], {**scope, "suggestions": fuzzy(name)},
                             unknowns=unknowns)

    rows = []
    for type_name, (path, line, declaration) in (ch if part else ch[:1]):
        raw = Path(path).read_bytes()
        lines = raw.decode(errors="replace").splitlines()
        if line > len(lines) or lines[line - 1].strip() != declaration:
            raise LookupFailure("stale_index", f"source changed during lookup: {path}")
        kind = source_kind(path)
        if part:
            matches = [
                (number, {"type": type_name, "member": signature.split("(", 1)[0].split()[-1],
                          "signature": signature})
                for number, signature in member_lines(path, line - 1, lines)
                if part.lower() in signature.lower()
            ]
        else:
            matches = [(line, {"type": name, "member": None, "signature": None,
                               "declaration": declaration, "chain": [item[0] for item in ch]})]
        digest = sha256(raw)
        rows.extend(with_evidence(
            {**row, "file": path, "line": number, "source_kind": kind, **package_fields(path)},
            provenance(operation, kind, path, digest, line=number))
            for number, row in matches)
    if not rows:
        scope["suggestions"] = fuzzy(part)
    return lookup_report(operation, rows[:CAP], scope, truncated=len(rows) > CAP,
                         unknowns=unknowns)


def fuzzy(sub, locations=None):
    names = set()
    pattern = r"(?:class|struct|enum|interface) \w*%s\w*" % re.escape(sub)
    for root in cs_roots():
        args = ("-i", "-o", "-g", "*.cs", "-e", pattern, root)
        if json_output:
            for path, number, line, matches in rg_rows(*args):
                for match in matches:
                    name = match.split()[-1]
                    names.add(name)
                    if locations is not None:
                        candidate = (path, number, line)
                        locations[name] = min(locations.get(name, candidate), candidate)
        else:
            names.update(hit.split()[-1] for hit in rg(*args))
    return sorted(names, key=lambda name: (len(name), name))


def configure_sources(explicit=()):
    """Add the Source/ and Defs/ folders of the configured source packages."""
    global PACKAGES, CS_ROOTS, DEF_ROOTS
    PACKAGES = rwsources.resolve(explicit)
    CS_ROOTS = [DECOMP, *(str(p) for package in PACKAGES for p in package.sources)]
    DEF_ROOTS = glob.glob(GAME + "/Data/*/Defs") + [
        str(p) for package in PACKAGES for p in package.defs]
    return [warning for package in PACKAGES for warning in package.warnings]


def source_kind(path):
    resolved = os.path.realpath(path)
    decomp = os.path.realpath(DECOMP)
    if resolved == decomp or resolved.startswith(decomp + os.sep):
        return "decomp"
    if rwsources.owner(path, PACKAGES):
        return "package_source"
    return "source"


def package_fields(path):
    package = rwsources.owner(path, PACKAGES)
    return {"package": package} if package else {}


def load_profile():
    path = CONFIG.expanduser()
    try:
        digest = file_hash(path)
        profile = Profile(path)
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        raise LookupFailure("profile_missing", str(exc)) from exc
    if profile.version != "1.6":
        raise LookupFailure("profile_missing", f"unsupported profile version {profile.version}")
    if file_hash(path) != digest:
        raise LookupFailure("stale_index", f"profile changed during lookup: {path}")
    return profile, profile_provenance(profile, digest)


def cmd_search(text):
    n = 0
    for root in cs_roots():
        for l in rg("-F", "-g", "*.cs", text, root):
            f, ln, t = l.split(":", 2)
            print(f"{f.replace(HOME, '~')}:{ln}:{t.strip()[:150]}"); n += 1
            if n >= 30: print("... capped at 30"); return
    if n == 0: print("no hits")

def cmd_def(name):
    n = 0
    for r in DEF_ROOTS:
        for l in rg("-l", "-F", f"<defName>{name}</defName>", r):
            lines = open(l, encoding="utf-8", errors="ignore").read().splitlines()
            i = next(k for k, x in enumerate(lines) if f"<defName>{name}</defName>" in x)
            a = i
            while a > 0 and not re.match(r"^(\t| {1,2})<(?!!--)\w+[\s>]", lines[a]): a -= 1
            tag = re.match(r"^\s*<(\w+)", lines[a]).group(1)
            b = i
            while b < len(lines) - 1 and not re.match(r"^(\t| {1,2})</%s>" % tag, lines[b]): b += 1
            m = type("M", (), {"group": lambda self, _: "\n".join(lines[a:b + 1])})()
            print(f"# {l.replace(HOME, '~')}")
            print(m.group(0)[:2500] if m else "(open the file)"); n += 1
            if n >= 2: return
    if n == 0:
        print(f"NOT FOUND: no def with defName '{name}'")
        print(f"next: a mod's Def: rimkit find --in MOD -d {name}; similar names: rimkit find -s '{name[:8]}'")

def cmd_tag(tag):
    n = 0
    for r in DEF_ROOTS:
        for l in rg("-F", "-m", "1", f"<{tag}", r):
            f, ln, t = l.split(":", 2)
            print(f"{f.replace(HOME, '~')}:{ln}: {t.strip()[:150]}"); n += 1
            if n >= 5: return
    if n == 0:
        print(f"NOT FOUND: tag <{tag}> is not used in any game or source-package def")
        print("next: rimkit find DefClass shows the real fields; rimkit check def FILE suggests the closest one")


def source_dirs(mod, folders):
    return rwsources.source_dirs(mod.path, folders)


def scoped(args):
    if args[0] == "--context" and len(args) != 2:
        raise ValueError("use --context MOD")
    operation = scoped_operation(args)
    if json_output:
        profile, selected_profile = load_profile()
        try:
            mod = profile.resolve(args[1])
        except ValueError as exc:
            status = ("not_found" if "package not found" in str(exc) else
                      "ambiguous" if "ambiguous install" in str(exc) else "invalid_input")
            return error(operation, status, str(exc), unknowns=["target mod was not resolved"],
                         **search_scope(args[1:], tuple(ENV.mod_roots),
                                        profile=selected_profile))
    else:
        profile = Profile()
        target = Path(args[1]).expanduser()
        if target.is_dir() and not (target / "About" / "About.xml").is_file():
            raise ValueError(f"{target} is not a mod folder (no About/About.xml); "
                             "pass a mod folder such as mods/NAME, or a packageId")
        try:
            mod = profile.resolve(args[1])
        except ValueError as exc:
            if "package not found" in str(exc):
                raise ValueError(f"{exc}; a mod that is not installed: pass its folder, "
                                 f"e.g. rimkit find {args[0]} mods/NAME") from exc
            raise
    folders = mod.folders(profile.release, profile.active | {mod.id})
    active = profile.active | {mod.id}
    defs = mod.files("Defs", "*.xml", profile.release, active)
    patches = mod.files("Patches", "*.xml", profile.release, active)
    sources = source_dirs(mod, folders)
    if args[0] == "--context":
        if json_output:
            assemblies = mod.files("Assemblies", "*.dll", profile.release, active)
            result = {
                "mod": mod.id,
                "profile": str(profile.config),
                "build": profile.build,
                "active": mod.id in profile.active,
                "root": str(mod.path),
                "load_folders": [str(p.relative_to(mod.path)) for p in folders],
                "dependencies": list(mod.about.xpath("./modDependencies/li/packageId/text()")),
                "defs": len(defs),
                "patches": len(patches),
                "assemblies": [str(path) for path in assemblies[:8]],
                "sources": [str(path) for path in sources],
                "entry_files": [str(mod.path / name) for name in
                                ("AGENTS.md", "README.md", "About/About.xml", "LoadFolders.xml")
                                if (mod.path / name).is_file()],
            }
            about = mod.path / "About/About.xml"
            config = next((p for p in mod.path.iterdir() if p.name.lower() == "loadfolders.xml"), None)
            inputs = {"load_folders_input": provenance(
                operation, "mod_metadata", config, file_hash(config))} if config else {}
            row = with_evidence(result, provenance(
                operation, "mod_metadata", about, file_hash(about), profile=selected_profile, **inputs))
            return lookup_report(operation, [row], search_scope(
                args[1], [about, *([config] if config else []), *folders], profile=selected_profile),
                truncated=len(assemblies) > 8)
        print(f"{mod.id} | {profile.build} | {'active packageId' if mod.id in profile.active else 'inactive packageId'}")
        print(f"profile: {profile.config}")
        print(f"root: {mod.path}")
        print("load folders (highest priority first): " + ", ".join(str(p.relative_to(mod.path)) for p in folders))
        print("dependencies: " + (", ".join(mod.about.xpath("./modDependencies/li/packageId/text()")) or "(none declared)"))
        print(f"Defs: {len(defs)} files; Patches: {len(patches)} files")
        for path in mod.files("Assemblies", "*.dll", profile.release, active)[:8]:
            print(f"DLL: {path}")
        dependency_dlls = []
        for pid in mod.metadata("modDependencies", profile.version, "li/packageId/text()"):
            copies = profile.installed.get(pid, ())
            if len(copies) == 1:
                dependency_dlls.extend((pid, path) for path in
                                       copies[0].files("Assemblies", "*.dll", profile.release, active)[:4])
        for pid, path in dependency_dlls[:8]:
            print(f"dependency DLL ({pid}): {path}")
        for path in sources:
            print(f"source: {path}")
        for name in ("AGENTS.md", "README.md", "About/About.xml", "LoadFolders.xml"):
            if (path := mod.path / name).is_file():
                print(f"read: {path}")
        return
    if len(args) < 4 or args[2] not in ("-s", "-d"):
        raise ValueError("use --in MOD -s TERM or --in MOD -d NAME")
    term = " ".join(args[3:])
    if args[2] == "-s":
        paths = [*sources, *defs, *patches]
        if json_output:
            scope = search_scope(term, paths, profile=selected_profile, mod=mod.id)
            if not paths:
                return error(operation, "source_missing", f"no source or XML paths in {mod.id}",
                             unknowns=["mod content could not be searched"], **scope)
            rows = [{
                "file": file, "line": line, "text": text[:300], "_matched_line": text,
                "source_kind": "mod_source" if file.endswith(".cs") else "mod_xml",
            } for file, line, text, _ in rg_rows(
                "-F", "-g", "!obj", "-g", "!bin", "-g", "*.{cs,xml}", "--",
                term, *map(str, paths))]
            return lookup_report(operation, source_results(operation, rows[:30], selected_profile),
                                 scope, truncated=len(rows) > 30)
        if paths:
            proc = subprocess.Popen(["rg", "--sort", "path", "--no-heading", "--with-filename", "-n", "-F", "-g", "!obj", "-g", "!bin",
                                     "-g", "*.{cs,xml}", "--", term, *map(str, paths)],
                                    stdout=subprocess.PIPE, text=True)
            with proc.stdout:
                for number, line in enumerate(proc.stdout):
                    if number == 30:
                        print("... capped at 30; narrow the search.")
                        break
                    print(line.rstrip()[:300])
            proc.wait()
            if proc.returncode in (0, -13):
                return
        raise ValueError(f"no matching C# or XML in {mod.path} for {term!r}; "
                         f"next: a shorter term, or rimkit find -s {term!r} for the game")
    found = 0
    if json_output:
        scope = search_scope(term, defs, profile=selected_profile, mod=mod.id)
        results = []
        for path in defs:
            raw = path.read_bytes()
            for node in etree.fromstring(raw, parser=etree.XMLParser(
                    resolve_entities=False, no_network=True), base_url=str(path)):
                if not isinstance(node.tag, str) or term not in (node.get("Name"), node.findtext("defName")):
                    continue
                results.append(with_evidence({
                    "file": str(path),
                    "line": node.sourceline,
                    "tag": node.tag,
                    "name": node.get("Name"),
                    "defName": node.findtext("defName"),
                    "xml": etree.tostring(node, encoding="unicode", with_tail=False)[:2000],
                }, provenance(operation, "mod_xml", path, sha256(raw),
                              line=node.sourceline, profile=selected_profile)))
        return lookup_report(operation, results[:4], scope, truncated=len(results) > 4)
    for path in defs:
        for node in read_xml(path):
            if not isinstance(node.tag, str) or term not in (node.get("Name"), node.findtext("defName")):
                continue
            print(f"# {path}:{node.sourceline}")
            print(etree.tostring(node, encoding="unicode", with_tail=False)[:2000])
            found += 1
            if found >= 4:
                return
    if not found:
        raise ValueError(f"no Def or Name {term!r} in selected folders of {mod.id}; "
                         f"next: rimkit find -d {term} for Core, DLCs and source packages")


def assembly_type(args, dll):
    game_managed = ENV.managed_dir
    refs = dll.parent if dll.parent == game_managed else game_managed
    result = subprocess.run([str(ILSPY), "--disable-updatecheck", "-r", str(refs), "-t", args[2], str(dll)],
                            capture_output=True, text=True, timeout=90, env=ILSPY_ENV)
    if result.returncode:
        message = (result.stderr or result.stdout).strip()[:1000]
        status = "not_found" if "Could not find type definition" in message else "tool_failure"
        raise LookupFailure(status, message or "ILSpy failed")
    lines = result.stdout.splitlines()
    if len(args) == 4:
        pattern = re.compile(r"\b" + re.escape(args[3]) + r"\b")
        matches = [(i + 1, line.strip()) for i, line in enumerate(lines) if pattern.search(line)]
        if not matches:
            if not json_output:
                print(f"# {dll} | {args[2]} | ILSpy C#")
                print(f"sha256: {file_hash(dll)}")
            raise LookupFailure("not_found", f"{args[3]!r} not shown in that type; verify the declaring type")
        return [f"{number}: {line}" for number, line in matches[:24]], len(matches) > 24
    body = lines[:100]
    if len(lines) > 100:
        body.append("... capped at 100 lines; supply a member name to filter.")
    return body, len(lines) > 100


def assembly_signature(args, dll):
    helper = Path(KIT) / "metadata"
    project = helper / "Signatures.csproj"
    binary = SIGNATURE_HELPER
    dotnet = rwenv.dotnet()
    (helper / "obj").mkdir(exist_ok=True)
    with rwenv.file_lock(helper / "obj/.rwfind.lock"):
        if not binary.is_file() or binary.stat().st_mtime_ns < max(
            path.stat().st_mtime_ns for path in (project, helper / "Program.cs")
        ):
            # Both helper projects share a directory. Compile only the signature
            # entry point here, leaving the index project's build inputs alone.
            build = subprocess.run(
                [str(dotnet), "build", str(project), "-c", "Release", "-v", "q", "--nologo",
                 "-p:DefaultItemExcludesInProjectFolder=IndexProgram.cs"],
                capture_output=True, text=True, timeout=90)
            if build.returncode:
                raise LookupFailure("tool_failure", (build.stderr or build.stdout).strip()[:1000])
        query = subprocess.run([str(dotnet), str(binary), str(dll), *args[2:]],
                               capture_output=True, text=True, timeout=30)
    if query.returncode:
        missing = query.returncode == 1 and not query.stderr.strip()
        raise LookupFailure("not_found" if missing else "tool_failure",
                            query.stderr.strip()[:1000] or "no matching method declared in that type")
    return query.stdout


def ilspy_version():
    try:
        version = subprocess.run([str(ILSPY), "--disable-updatecheck", "--version"],
                                 capture_output=True, text=True, timeout=5, env=ILSPY_ENV)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if version.returncode == 0:
        match = re.search(r"^ilspycmd: ([\w.+-]+)$", version.stdout, re.MULTILINE)
        return match[1] if match else None
    return None


def assembly(args, signature=False):
    if signature:
        if len(args) < 4 or (len(args) > 4 and args[4] != "--params"):
            raise LookupFailure("invalid_input", "use --signature DLL Namespace.Type Member [--params TYPE ...]")
    elif not 3 <= len(args) <= 4:
        raise LookupFailure("invalid_input", "use --dll DLL Namespace.Type [Member]")
    dll = Path(args[1]).expanduser().resolve()
    if not dll.is_file():
        raise LookupFailure("source_missing", f"no assembly file: {dll}")
    operation = "rwfind.signature" if signature else "rwfind.dll"
    digest = file_hash(dll) if json_output else None
    origin = provenance(operation, "pe_metadata" if signature else "ilspy_csharp",
                        dll, digest, assembly_path=str(dll), assembly_sha256=digest)
    scope = search_scope(args[1:], [dll], provenance=origin)
    try:
        if signature:
            output = assembly_signature(args, dll)
            lines, truncated = output.splitlines(), False
        else:
            lines, truncated = assembly_type(args, dll)
            output = "\n".join(lines) + "\n"
    except (LookupFailure, OSError, subprocess.TimeoutExpired) as exc:
        if not json_output:
            raise
        if not dll.is_file() or file_hash(dll) != digest:
            return error(operation, "stale_index", f"assembly changed during lookup: {dll}", **scope)
        return error(operation, getattr(exc, "status", "tool_failure"), str(exc), **scope,
                     unknowns=["no exact assembly match was established"])
    if json_output:
        if not dll.is_file() or file_hash(dll) != digest:
            return error(operation, "stale_index", f"assembly changed during lookup: {dll}", **scope)
        if signature and SIGNATURE_HELPER.is_file():
            origin["tool_sha256"] = file_hash(SIGNATURE_HELPER)
        elif not signature:
            if version := ilspy_version():
                origin["tool_version"] = version
            if len(args) == 4:
                numbers = [int(line.partition(":")[0]) for line in lines]
                origin["line_range"] = [numbers[0], numbers[-1]]
            elif lines:
                origin["line_range"] = [1, len(lines) - int(truncated)]
        row = with_evidence({
            "dll": str(dll), "assembly_sha256": digest, "type": args[2],
            "member": args[3] if len(args) > 3 else None, "lines": lines,
        }, origin)
        return lookup_report(operation, [row], scope, truncated=truncated)
    print(f"# {dll} | {args[2]} | {'PE metadata' if signature else 'ILSpy C#'}")
    print(f"sha256: {file_hash(dll)}")
    print(output, end="")


def scoped_operation(args):
    if args[0] == "--context":
        return "rwfind.context"
    return "rwfind.scoped_def" if args[2:3] == ["-d"] else "rwfind.scoped"


def json_lookup(args, operation):
    mode = args[0]
    if mode in ("--context", "--in"):
        if (mode == "--context" and len(args) != 2 or
                mode == "--in" and (len(args) < 4 or args[2] not in ("-s", "-d"))):
            raise LookupFailure("invalid_input", "use --context MOD or --in MOD -s TERM / -d NAME")
        return scoped(args)
    if mode in ("--dll", "--signature"):
        return assembly(args, signature=mode == "--signature")
    if mode == "-s":
        raise LookupFailure("invalid_input", "JSON search requires --in MOD -s TERM")
    if mode in ("-d", "-t", "-f"):
        if len(args) != 2 or not args[1].strip():
            raise LookupFailure("invalid_input", f"{mode} requires exactly one argument")
        term = args[1]
        if mode == "-f" and type_index().indexes:
            return json_index_names(term, operation)
        configured = CS_ROOTS if mode == "-f" else DEF_ROOTS
        roots = [root for root in configured if os.path.isdir(root)]
        scope = search_scope(term, roots, configured)
        if not roots:
            return error(operation, "source_missing", "no configured source tree exists",
                         unknowns=["source contents could not be searched"], **scope)
        if mode == "-f":
            locations = {}
            names = fuzzy(term, locations)
            matches = source_results(operation, [
                {"type": name, "file": locations[name][0], "line": locations[name][1],
                 "_matched_line": locations[name][2]}
                for name in names[:40]
            ])
            return envelope(operation, "found" if names else "not_found",
                            results=names[:40], matches=matches, truncated=len(names) > 40,
                            evidence=[item["evidence_id"] for item in matches],
                            unknowns=[] if names else ["no type name matched the substring"], **scope)
        rows = []
        needle = f"<defName>{term}</defName>" if mode == "-d" else f"<{term}"
        for root in roots:
            for path, number, line, _ in rg_rows("-F", "-m", "1", needle, root):
                row = {"file": path, "line": number, "source_kind": "def_xml", "_matched_line": line}
                if mode == "-d":
                    row["defName"] = term
                else:
                    row["text"] = line.strip()[:300]
                rows.append(row)
        cap = 2 if mode == "-d" else 5
        return lookup_report(operation, source_results(operation, rows[:cap]), scope,
                             truncated=len(rows) > cap)
    if mode.startswith("-") or len(args) != 1 or not mode.strip():
        raise LookupFailure("invalid_input", "type lookup accepts exactly one argument")
    return json_type(mode)


def main():
    global json_output
    a = sys.argv[1:]
    json_output = "--json" in a
    if json_output:
        a = [arg for arg in a if arg != "--json"]
    try:
        a, explicit = rwsources.split_args(a)
    except ValueError as exc:
        if json_output:
            return emit(error("rwfind", "invalid_input", str(exc)), 2)
        sys.exit(f"FAIL {exc}")
    warnings = configure_sources(explicit)
    global show_all
    show_all = "--all" in a
    a = [arg for arg in a if arg != "--all"]
    if "--in" in a[1:] and a[0] in ("-d", "-s"):
        # `-d NAME --in MOD` means the same as `--in MOD -d NAME`.
        at = a.index("--in")
        if at + 1 < len(a):
            a = ["--in", a[at + 1], a[0], *a[1:at], *a[at + 2:]]
    if not json_output:
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
    if a in (["--help"], ["-h"]) or not a and not json_output:
        print(__doc__)
        return 0 if a else 2
    if json_output:
        if not a:
            return emit(error("rwfind", "invalid_input", "lookup argument required"), 2)
        mode = a[0]
        if mode in ("--context", "--in"):
            operation = scoped_operation(a)
        else:
            kind = {"--dll": "dll", "--signature": "signature", "-d": "def",
                    "-t": "tag", "-f": "fuzzy", "-s": "search"}.get(
                        mode, "member" if mode.partition(".")[2] else "type")
            operation = f"rwfind.{kind}"
        try:
            payload = json_lookup(a, operation)
        except (ValueError, OSError, etree.XMLSyntaxError, subprocess.TimeoutExpired) as exc:
            fields = search_scope(a, [])
            if mode in ("--context", "--in"):
                fields["requested_profile"] = str(CONFIG.expanduser().resolve())
            elif mode in ("--dll", "--signature") and len(a) > 1:
                fields["input_path"] = str(Path(a[1]).expanduser().resolve())
            payload = error(operation, getattr(exc, "status", "tool_failure"), str(exc),
                            unknowns=["lookup did not establish a result"], **fields)
        if warnings:
            payload["warnings"] = [*payload.get("warnings", []), *warnings]
        payload["source_packages"] = [package.id for package in PACKAGES if package.found]
        return emit(payload)
    if a[0] in ("--context", "--in", "--dll", "--signature"):
        try:
            if len(a) < 2:
                raise ValueError(f"{a[0]} requires a target")
            if a[0] in ("--dll", "--signature"):
                assembly(a, signature=a[0] == "--signature")
            else:
                scoped(a)
        except (ValueError, OSError, etree.XMLSyntaxError, subprocess.TimeoutExpired) as exc:
            sys.exit(f"FAIL {exc}")
        return
    if a[0] == "-s" and not os.path.isdir(DECOMP):
        print(f"Game C# cache missing: {DECOMP}. Run `rimkit decomp` or set RIMKIT_DECOMP.", file=sys.stderr)
    if a[0] == "-s" and len(a) > 1: cmd_search(" ".join(a[1:]))
    elif a[0] == "-d" and len(a) > 1: cmd_def(a[1])
    elif a[0] == "-t" and len(a) > 1: cmd_tag(a[1])
    elif a[0] == "-f" and len(a) > 1:
        names = type_index().names(a[1]) if type_index().indexes else fuzzy(a[1])
        print("\n".join(names[:40]))
    else: cmd_type(a[0])

if __name__ == "__main__":
    sys.exit(main())
