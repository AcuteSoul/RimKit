"""Type index for rwfind: types and members read from PE metadata, keyed by SHA-256.

``metadata/IndexProgram.cs --types-only`` reads an assembly's metadata tables
(no IL edges) and the result is cached in
``$XDG_CACHE_HOME/rimkit/type-index/<sha256>.json``.  A cache entry is valid
only for the exact bytes of its assembly, so a game update or a changed mod DLL
rebuilds it.  Lookups answer with access, modifiers, every overload, the base
chain across assemblies and the declaring assembly; decompiled text is not
consulted.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from rimkit import env as rwenv
from rimkit.report import file_hash as file_sha256

KIT = Path(__file__).resolve().parents[2]
PROJECT = KIT / "metadata/Index.csproj"
BINARY = KIT / "metadata/bin/Release/net8.0/Index.dll"
TYPE_SCHEMA = 2
VISIBLE = ("public", "protected", "protected internal")
ALIASES = {
    "System.Void": "void", "System.Boolean": "bool", "System.Byte": "byte", "System.SByte": "sbyte",
    "System.Char": "char", "System.Int16": "short", "System.UInt16": "ushort", "System.Int32": "int",
    "System.UInt32": "uint", "System.Int64": "long", "System.UInt64": "ulong", "System.Single": "float",
    "System.Double": "double", "System.Decimal": "decimal", "System.String": "string",
    "System.Object": "object",
}


class IndexUnavailable(RuntimeError):
    """The type index could not be read or built for an assembly."""


def cache_dir():
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "rimkit/type-index"


def _helper():
    """Path of the compiled index helper, building it when sources are newer."""
    dotnet = rwenv.dotnet()
    if not Path(dotnet).exists():
        raise IndexUnavailable(f".NET host not found ({dotnet}); see docs/setup.md")
    (KIT / "metadata/obj").mkdir(exist_ok=True)
    with rwenv.file_lock(KIT / "metadata/obj/.rwtypeindex.lock"):
        sources = (PROJECT, KIT / "metadata/IndexProgram.cs")
        if not BINARY.is_file() or BINARY.stat().st_mtime_ns < max(p.stat().st_mtime_ns for p in sources):
            build = subprocess.run([dotnet, "build", str(PROJECT), "-c", "Release", "-v", "q", "--nologo"],
                                   capture_output=True, text=True, timeout=180)
            if build.returncode:
                raise IndexUnavailable("index helper build failed: "
                                       + (build.stderr or build.stdout).strip()[-500:])
    return dotnet


def extract_metadata(dll, digest, *, types_only=False):
    """Run the PE reader and check its input hash before exposing results."""
    argv = [_helper(), str(BINARY), str(dll)]
    if types_only:
        argv.append("--types-only")
    probe = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    if probe.returncode:
        raise IndexUnavailable(f"indexing {dll.name} failed: " + (probe.stderr or probe.stdout).strip()[-500:])
    try:
        body = json.loads(probe.stdout)
    except ValueError as exc:
        raise IndexUnavailable(f"index helper returned invalid JSON for {dll.name}") from exc
    if body.get("assembly_sha256") != digest or file_sha256(dll) != digest:
        raise IndexUnavailable(f"assembly changed while indexing: {dll}")
    return body


def write_index(path, data):
    """Publish a complete index in a single replacement."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load(dll):
    """Index dict for DLL (cached by SHA-256); raises IndexUnavailable."""
    dll = Path(dll).resolve()
    if not dll.is_file():
        raise IndexUnavailable(f"assembly not found: {dll}")
    digest = file_sha256(dll)
    cached = cache_dir() / f"{digest}.json"
    if cached.is_file():
        try:
            index = json.loads(cached.read_text(encoding="utf-8"))
            if (isinstance(index, dict) and index.get("type_schema") == TYPE_SCHEMA
                    and index.get("assembly_sha256") == digest and isinstance(index.get("types"), list)):
                index["assembly"] = str(dll)
                index["index_path"] = str(cached)
                return index
        except (OSError, ValueError):
            pass
    body = extract_metadata(dll, digest, types_only=True)
    index = {"type_schema": TYPE_SCHEMA, "assembly_sha256": digest, "assembly": str(dll),
             "types": body.get("types", [])}
    try:
        write_index(cached, index)
    except OSError:
        return index
    index["index_path"] = str(cached)
    return index


def plain(name):
    """'System.Collections.Generic.List`1<Verse.Thing>' -> 'System.Collections.Generic.List'."""
    return re.sub(r"`\d+", "", (name or "").split("<", 1)[0])


def short(name):
    return re.split(r"[.+]", plain(name))[-1]


class TypeIndex:
    """Types from several assemblies; earlier assemblies win name ties."""

    def __init__(self, indexes):
        self.indexes = indexes
        self.records = []
        for order, index in enumerate(indexes):
            for record in index.get("types", []):
                if isinstance(record, dict) and record.get("name") and "<" not in record.get("short_name", record["name"]):
                    self.records.append((order, record))
        self.by_full = {}
        self.by_short = {}
        self.by_dotted = {}
        for order, record in self.records:
            self.by_full.setdefault(plain(record["name"]), []).append((order, record))
            self.by_dotted.setdefault(plain(record["name"]).replace("+", "."), []).append((order, record))
            self.by_short.setdefault(short(record["name"]), []).append((order, record))

    def assembly(self, order):
        index = self.indexes[order]
        return index["assembly"], index["assembly_sha256"]

    def find(self, name):
        """Types named NAME: full name (Verse.Thing), nested (Outer.Inner) or short name."""
        name = plain(name.replace("+", "."))
        exact = self.by_dotted.get(name)
        if exact:
            return exact
        if "." in name:
            tail = name.rsplit(".", 1)[1]
            return [item for item in self.by_short.get(tail, [])
                    if plain(item[1]["name"]).replace("+", ".").endswith("." + name)]
        return list(self.by_short.get(name, []))

    def split(self, query):
        """('Verse.Thing.SpawnSetup') -> (types, 'SpawnSetup'); longest type prefix wins."""
        parts = query.split(".")
        for cut in range(len(parts), 0, -1):
            found = self.find(".".join(parts[:cut]))
            if found:
                return found, ".".join(parts[cut:])
        return [], ""

    def chain(self, order, record):
        """[(order, record) | (None, external name)] from RECORD up to System.Object."""
        out, seen = [(order, record)], {plain(record["name"])}
        current = record
        while current.get("base_type"):
            base = plain(current["base_type"])
            if base in seen:
                break
            seen.add(base)
            found = sorted(self.by_full.get(base, []), key=lambda item: item[0])
            if not found:
                out.append((None, current["base_type"]))
                break
            order, current = found[0]
            out.append((order, current))
        return out

    def names(self, substring):
        needle = substring.casefold()
        return sorted({short(record["name"]) for _, record in self.records
                       if needle in short(record["name"]).casefold()},
                      key=lambda name: (len(name), name))

    def locate(self, name):
        found = sorted(self.by_short.get(name, []), key=lambda item: item[0])
        return found[0] if found else None


def pretty(name, generic=()):
    """Readable C# spelling of a metadata type name."""
    if not name:
        return "?"
    text = name.replace("+", ".")
    text = re.sub(r"!!(\d+)", r"T\1", text)
    text = re.sub(r"!(\d+)", lambda m: generic[int(m[1])] if int(m[1]) < len(generic) else f"T{m[1]}", text)
    text = re.sub(r"`\d+", "", text)
    for full, alias in ALIASES.items():
        text = re.sub(rf"(?<![\w.]){re.escape(full)}(?![\w])", alias, text)
    return re.sub(r"\b(?:System\.Collections\.Generic|System|Verse|RimWorld)\.(?=[A-Z])", "", text)


def type_declaration(record):
    words = [record.get("access", "public")]
    kind = record.get("kind", "class")
    if kind == "class":
        if record.get("is_static"):
            words.append("static")
        elif record.get("is_abstract"):
            words.append("abstract")
        elif record.get("is_sealed"):
            words.append("sealed")
    words += [kind, re.sub(r"`\d+", "", short(record["name"]))]
    generic = record.get("generic_parameters") or []
    head = " ".join(words) + (f"<{', '.join(generic)}>" if generic else "")
    bases = [b for b in [record.get("base_type"), *record.get("interfaces", [])]
             if b and b not in ("System.Object", "System.ValueType", "System.Enum", "System.MulticastDelegate")]
    return head + (" : " + ", ".join(pretty(b, generic) for b in bases) if bases else "")


def parameter(type_name, name, generic):
    by_ref = type_name.endswith("&")
    text = ("ref " if by_ref else "") + pretty(type_name[:-1] if by_ref else type_name, generic)
    return f"{text} {name}" if name else text


def members(record, include_all=False):
    """Display rows of a type's members: dict(kind, name, access, static, signature, token)."""
    generic = record.get("generic_parameters") or []
    type_short = re.sub(r"`\d+", "", short(record["name"]))
    rows = []

    def visible(access):
        return include_all or access in VISIBLE

    for field in record.get("fields", []):
        name = field.get("name", "")
        if "<" in name or record.get("kind") == "enum" and name == "value__":
            continue
        if not visible(field.get("access")):
            continue
        words = [field.get("access", "")]
        if field.get("is_const"):
            words.append("const")
        else:
            words += [w for w, flag in (("static", field.get("static_member")),
                                        ("readonly", field.get("is_readonly"))) if flag]
        if record.get("kind") == "enum":
            signature = name
        else:
            signature = " ".join([*words, pretty(field.get("field_type"), generic), name])
        rows.append({"kind": "field", "name": name, "access": field.get("access"),
                     "static": bool(field.get("static_member")), "signature": signature,
                     "metadata_token": field.get("metadata_token")})
    for prop in record.get("properties", []):
        accessors = [a for a in (prop.get("getter"), prop.get("setter")) if a]
        access = next((a for a in ("public", "protected internal", "protected", "internal",
                                   "private protected", "private") if a in accessors), "private")
        if not visible(access):
            continue
        parts = []
        for verb, value in (("get", prop.get("getter")), ("set", prop.get("setter"))):
            if value:
                parts.append(verb if value == access else f"{value} {verb}")
        words = [access, *[w for w, flag in (("static", prop.get("static_member")),
                                             ("abstract", prop.get("is_abstract")),
                                             ("virtual", prop.get("is_virtual") and not prop.get("is_abstract")))
                           if flag]]
        indexer = prop.get("parameter_types") or []
        name = prop.get("name", "")
        shown = f"this[{', '.join(pretty(t, generic) for t in indexer)}]" if indexer else name
        rows.append({"kind": "property", "name": name, "access": access,
                     "static": bool(prop.get("static_member")),
                     "signature": f"{' '.join(words)} {pretty(prop.get('property_type'), generic)} {shown} {{ {'; '.join(parts)}; }}",
                     "metadata_token": prop.get("metadata_token")})
    for method in record.get("methods", []):
        name = method.get("name", "")
        constructor = name in (".ctor", ".cctor")
        if "<" in name or method.get("special_name") and not constructor and not name.startswith("op_"):
            continue
        access = method.get("access")
        if not visible(access):
            continue
        params = method.get("parameter_types", method.get("parameters", []))
        names_ = method.get("parameter_names") or []
        args = ", ".join(parameter(t, names_[i] if i < len(names_) else None, generic)
                         for i, t in enumerate(params))
        words = [access]
        if method.get("static_member"):
            words.append("static")
        elif method.get("is_abstract"):
            words.append("abstract")
        elif method.get("is_override") and not method.get("is_final"):
            words.append("override")
        elif method.get("is_virtual") and not method.get("is_final"):
            words.append("virtual")
        arity = method.get("generic_arity", 0)
        generic_suffix = "<" + ", ".join(f"T{i}" for i in range(arity)) + ">" if arity else ""
        if constructor:
            signature = f"{' '.join(words)} {type_short}({args})"
        else:
            signature = f"{' '.join(words)} {pretty(method.get('return_type'), generic)} {name}{generic_suffix}({args})"
        rows.append({"kind": "constructor" if constructor else "method", "name": name, "access": access,
                     "static": bool(method.get("static_member")), "signature": signature,
                     "metadata_token": method.get("metadata_token")})
    for event in record.get("events", []):
        if not visible(event.get("access")):
            continue
        rows.append({"kind": "event", "name": event.get("name", ""), "access": event.get("access"),
                     "static": False,
                     "signature": f"{event.get('access')} event {pretty(event.get('event_type'), generic)} {event.get('name', '')}",
                     "metadata_token": event.get("metadata_token")})
    return rows
