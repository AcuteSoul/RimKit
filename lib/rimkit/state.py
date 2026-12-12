"""Read-only local C# state and RimWorld mechanics inspection."""
from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess
import sys

from lxml import etree

from rimkit import env
from rimkit.mechanics import files
from rimkit.modprofile import Mod, Profile
from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256, with_evidence

PROJECT = env.ROOT / "analysis"


def run_helper(snapshot, field, owner):
    """Build only RimKit's trusted helper, using Roslyn from the installed SDK."""
    dotnet = env.dotnet()
    def run(*args, data=None, timeout=90):
        proc = subprocess.run([dotnet, *args], input=data, capture_output=True, timeout=timeout, cwd=PROJECT)
        if proc.returncode:
            raise ValueError((proc.stderr or proc.stdout).decode("utf-8", "replace")[-600:])
        return proc.stdout
    sdk = run("--version", timeout=15).decode().strip()
    version = sdk.splitlines()[-1].split(".")[0] if sdk else ""
    if not version.isdigit() or int(version) < 8:
        raise ValueError("Install .NET SDK 8 or later to inspect C# source")
    output = PROJECT / "bin/Release" / f"net{version}.0"
    binary = output / "RimKit.Analysis.dll"
    with env.file_lock(PROJECT / "obj/.build.lock"):
        inputs = [*PROJECT.glob("*.cs"), *PROJECT.glob("*.csproj")]
        if not binary.is_file() or any(p.stat().st_mtime_ns > binary.stat().st_mtime_ns for p in inputs):
            run("build", "-c", "Release", "-v:q", "--nologo", timeout=180)
    data = json.dumps(dict(Files=snapshot, Field=field, Owner=owner), ensure_ascii=False).encode()
    return json.loads(run(str(binary), data=data))


def scope(target):
    path = Path(target).expanduser()
    if not path.is_dir():
        profile = Profile()
        mod = profile.resolve(target)
        return mod.path.resolve(), mod, profile.release, profile.active | {mod.id}
    root = path.resolve()
    mod = Mod.read(root) if (root / "About/About.xml").is_file() else None
    return root, mod, "1.6", {mod.id} if mod else set()


def xml_risks(root, mod, release, active, report, hashes, issues):
    """Correlate unambiguous local XML with C# sites. Do not replay patches here."""
    from rimkit.defschema import Inheritance
    from rimkit.effective import _descendants

    def documents(category):
        paths = mod.files(category, "*.xml", release, active) if mod else sorted((root / category).rglob("*.xml"))
        for path in paths:
            name = path.relative_to(root).as_posix()
            try:
                if not path.resolve().is_relative_to(root):
                    raise ValueError("external symlink")
                raw = path.read_bytes()
                hashes[name] = sha256(raw)
                doc = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
                yield name, doc
            except (OSError, etree.XMLSyntaxError, ValueError) as exc:
                issues.append(f"{name}: {exc}")

    tree = etree.Element("Defs")
    sources = {}
    for path, doc in documents("Defs"):
        if doc.tag != "Defs":
            issues.append(f"{path}: expected Defs")
            continue
        for node in list(doc):
            if isinstance(node.tag, str):
                sources[node] = path
                tree.append(node)

    def site(node):
        return dict(file=sources[node], line=node.sourceline)

    def resolve(mapping, key):
        if not key:
            return []
        return [v for k, v in mapping.items() if k == key or ("." not in key and k.endswith("." + key))]

    hooks, props = defaultdict(list), defaultdict(list)
    for row in report.get("tickers", []):
        hooks[row["type"]].append(row)
    for row in report.get("components", []):
        props[row["type"]].append(row)
    inheritance = Inheritance(tree)
    modes = {"Normal": "CompTick", "Rare": "CompTickRare", "Long": "CompTickLong", "Never": None}
    parents = defaultdict(list)
    for node in tree:
        if node.get("Name"):
            parents[node.get("Name")].append(node)
    for node in tree if hooks else ():
        if node.tag != "ThingDef" or not node.findtext("defName"):
            continue
        # A missing Core parent may supply tickerType. Never assume a default.
        parent, chain = node.get("ParentName"), set()
        while parent and parent not in chain and len(parents[parent]) == 1:
            chain.add(parent)
            parent = parents[parent][0].get("ParentName")
        if parent:
            if node.find("comps") is not None:
                issues.append(f"{sources[node]}:{node.sourceline} unresolved local parent, checking explicit fields only")
            resolved = node
        else:
            resolved = inheritance.get(node)
        ticker = (resolved.findtext("tickerType") or "").strip()
        if ticker not in modes:
            continue
        for comp in resolved.findall("comps/li"):
            target = comp.findtext("compClass")
            prop = resolve(props, comp.get("Class"))
            if not target and len(prop) == 1 and len(prop[0]) == 1:
                target = prop[0][0]["target"]
            classes = resolve(hooks, target.strip() if target else None)
            if len(classes) != 1:
                continue
            callbacks = classes[0]
            if any(c["name"] == modes[ticker] for c in callbacks):
                continue
            hook = callbacks[0]
            yield dict(code="ticker_mismatch", site=site(node), related=hook["site"],
                       message=f"{node.findtext('defName')} uses {ticker}, but {hook['type']} declares "
                               f"{hook['name']}. Verify the effective ticker and dispatch.")

    for path, doc in documents("Patches"):
        if doc.tag != "Patch":
            issues.append(f"{path}: expected Patch")
            continue
        for op in doc.findall("Operation"):
            if op.get("Class") not in {"PatchOperationReplace", "PatchOperationRemove"}:
                continue
            xpath = (op.findtext("xpath") or "").strip()
            match = re.fullmatch(r"""/?Defs/(\w+)\[@Name=(['"])([\w.]+)\2\](?:/\w+)+""", xpath)
            if not match:
                continue
            targets = parents[match[3]]
            if len(targets) != 1 or targets[0].tag != match[1]:
                continue
            field = xpath.split("]/", 1)[1]
            children = [n for n in _descendants(tree, [match[3]]) if n.findtext("defName")]
            if len(children) > 1:
                overrides = [n.findtext("defName") for n in children if n.find(field) is not None]
                detail = ""
                if overrides:
                    detail = f" Local {field} override on {', '.join(overrides[:3])}."
                yield dict(code="shared_parent_patch", site=dict(file=path, line=op.sourceline),
                           related=site(targets[0]), message=f"{match[3]} has {len(children)} local descendants."
                           f"{detail} Compare effective values before assuming all change.")


def state_filter(rows, writes, reads, save_key):
    if not (writes or reads or save_key is not None):
        return rows
    kinds = {"ref", "read_write"} if writes or reads else set()
    if writes:
        kinds.update({"write", "out", "caller", "repeat_risk"})
    if reads:
        kinds.add("read")
    return [r for r in rows if r.get("access", r["kind"]) in kinds
            or (writes and r["kind"] == "declaration" and r.get("value") is not None)
            or (save_key is not None and r["kind"] == "scribe" and
                (save_key is True or r.get("value") == save_key))]


def inspect(target, field=None, owner=None, limit=20, *, writes=False, reads=False, save_key=None):
    operation = "rimkit.state" if field is not None else "rimkit.check.mechanics"
    if field is not None and not field.isidentifier():
        return error(operation, "invalid_input", "Use a field or property name and qualify the owner with --type.")
    try:
        root, mod, release, active = scope(target)
        roots = [root]
        if mod:
            from rimkit.sources import source_dirs
            roots = source_dirs(root, mod.folders(release, active)) or roots
        paths = sorted({p for folder in roots for p in files(folder, {".cs"})})
    except (OSError, ValueError, RuntimeError, etree.XMLSyntaxError) as exc:
        return error(operation, "source_missing", str(exc))
    hashes, snapshot, issues = {}, {}, []
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            if not path.resolve().is_relative_to(root):
                raise ValueError("external symlink")
            raw = path.read_bytes()
            hashes[name] = sha256(raw)
            snapshot[name] = raw.decode("utf-8-sig")
        except (ValueError, OSError, RuntimeError) as exc:
            issues.append(f"{name}: {exc}")
    if not snapshot and field:
        return error(operation, "source_missing", issues[0] if issues else "No C# sources in the selected directory")
    report = {}
    if snapshot:
        try:
            parsed = run_helper(snapshot, field, owner)
            report = parsed["report"]
            issues.extend(parsed["errors"])
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            return error(operation, "tool_failure", f"Roslyn analysis requires .NET SDK 8+. {exc}")
    rows = report.get("results", [])
    extra = {}
    if field:
        owners = report["owners"]
        extra.update(field=field, owners=owners, unresolved=report["unresolved"])
        if report["storage"]:
            extra["storage"] = report["storage"]
        if report["unresolved"]:
            issues.append(f"{report['unresolved']} unbound same-name references omitted")
        rows = state_filter(rows, writes, reads, save_key)
        status = "ambiguous" if len(owners) > 1 else "found" if rows else "not_found"
    else:
        try:
            rows.extend(xml_risks(root, mod, release, active, report, hashes, issues))
        except (OSError, ValueError, RecursionError, etree.XMLSyntaxError) as exc:
            issues.append(str(exc))
        if not hashes:
            return error(operation, "source_missing", issues[0] if issues else "No local C# or Def/patch XML found")
        status = "unchecked" if rows else "checked"
    if issues and status != "ambiguous":
        status = "unchecked"
    results = []
    for row in rows[:limit]:
        site = row["site"]
        path = site["file"]
        for key in ("related", "guard_site"):
            if row.get(key):
                row[key]["sha256"] = hashes[row[key]["file"]]
        results.append(with_evidence({k: v for k, v in row.items() if v is not None},
            provenance(operation, "source_text" if path.lower().endswith(".cs") else "mod_xml",
                       root / path, hashes[path], line=site["line"])))
    return envelope(operation, status, results=results, root=str(root), available=len(rows),
                    truncated=len(rows) > limit or len(issues) > 5, warnings=issues[:5],
                    evidence=[r["evidence_id"] for r in results], inputs=hashes, **extra,
                    unknowns=["Local source only. No game assemblies, project defines, patch replay or runtime verification."])


def describe(row):
    if row.get("message"):
        return row["message"]
    kind, member = row["kind"], row.get("member")
    if kind == "property_backing":
        verb = "reads" if row["access"] == "read" else "writes"
        return f"{member} {verb} {row['backing_field']} ({row['storage']})"
    if kind == "caller":
        return f"{member} calls {row['transition']}"
    if kind == "scribe":
        key = json.dumps(row["value"], ensure_ascii=False) if "value" in row else "unresolved"
        return f"Scribe key {key} in {member}"
    if kind == "declaration":
        return "declaration" + (f" = {row['value']}" if "value" in row else "")
    access = row.get("transition") or kind
    return f"{member}  {access}" if member else access


def main():
    state = sys.argv[0] == "rimkit state"
    operation = "rimkit.state" if state else "rimkit.check.mechanics"
    parser = JsonArgumentParser(operation, description=__doc__)
    parser.add_argument("mod", help="source directory or installed package ID")
    if state:
        parser.add_argument("field", help="field or property name")
        parser.add_argument("--type", dest="owner", help="fully qualified declaring type")
        parser.add_argument("--writes", action="store_true", help="write sites and related local caller evidence")
        parser.add_argument("--reads", action="store_true", help="read sites and related property evidence")
        parser.add_argument("--save-key", nargs="?", const=True, metavar="KEY",
                            help="Scribe bindings, optionally matching an exact key")
    parser.add_argument("--limit", type=int, choices=range(1, 101), default=20, metavar="1..100")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    filters = dict(writes=args.writes, reads=args.reads, save_key=args.save_key) if state else {}
    report = inspect(args.mod, getattr(args, "field", None), getattr(args, "owner", None), args.limit, **filters)
    code = 2 if report["status"] == "invalid_input" else int(not report["ok"])
    if args.json:
        return emit(report, code)
    print(f"{report['status']} [local source only] {report.get('root', args.mod)}")
    if report.get("owners"):
        suffix = " (select --type)" if report["status"] == "ambiguous" else f" [{report['storage']}]"
        print("Owner " + ", ".join(report["owners"]) + suffix)
    for issue in report["warnings"]:
        print("? " + issue)
    for row in report["results"]:
        site = row["site"]
        detail = describe(row)
        if row.get("guard"):
            detail += " [guard " + row["guard"] + "]"
        lifecycle = " / ".join(row[k] for k in ("lifecycle", "phase") if k in row)
        if lifecycle:
            label = " / reset candidate" if row.get("reset_candidate") else ""
            detail += f" [{lifecycle}{label}]"
        if row.get("related"):
            detail += f" (see {row['related']['file']}:{row['related']['line']})"
        print(f"{site['file']}:{site['line']}  {detail}")
    if report["truncated"]:
        print(f"Partial report. {report['available']} total sites. See --json.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
