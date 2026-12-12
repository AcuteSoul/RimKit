"""Find static call sites, overrides and interface implementations in PE indexes."""
import os
import re
import subprocess
import sys
from collections import defaultdict, deque

from rimkit.index import MAX_MATCHES, exact_index, load_index
from rimkit.report import JsonArgumentParser, emit, envelope, error, with_evidence
from rimkit.typeindex import ALIASES


OPERATION = "rimkit.find_relations"
KINDS = ("callers", "callees", "overrides", "implementations")
RUNTIME_UNKNOWN = "static metadata and IL leave runtime execution unverified"
ALIAS_TYPES = {name: full for full, name in ALIASES.items()}


def type_name(name):
    return name.split("<", 1)[0].replace("+", ".")


def parameters(text):
    """Split metadata or C# parameter lists, including generic types and arrays."""
    result = []
    part, depth = 0, 0
    for pos, char in enumerate(text):
        if char in "<[(":
            depth += 1
        elif char in ">])":
            depth -= 1
        elif char == "," and depth == 0:
            result.append(text[part:pos])
            part = pos + 1
    if text or result:
        result.append(text[part:])

    def normalize(value):
        value = value.strip()
        value = re.sub(r"^(ref|in|out)\s+(.+)$", r"\2&", value)
        return re.sub(r"(?<![.\w])\w+(?![.\w])",
                      lambda match: ALIAS_TYPES.get(match[0], match[0]),
                      re.sub(r"\s+", "", value).replace("+", "."))

    return tuple(map(normalize, result))


def signature_parts(signature):
    head, paren, args = signature.partition("(")
    args = parameters(args[:-1]) if paren and args.endswith(")") else None
    return head, args


def method_id(row):
    return {"type": row["type"], "member": row.get("member", row.get("name")),
            "signature": row["signature"], "metadata_token": row.get("metadata_token"),
            "assembly_name": row.get("assembly_name"), "assembly_sha256": row.get("assembly_sha256")}


def method_slot(row):
    _, args = signature_parts(row["signature"])
    return row.get("member", row.get("name")), args, row.get("generic_arity", 0)


def token(value):
    return int(value, 16) if isinstance(value, str) else value


def method_key(row):
    return (row.get("assembly_sha256"), row.get("assembly_name"), row["type"],
            token(row.get("metadata_token")), row["signature"])


class RelationGraph:
    """Resolve references within the validated assembly scope used by a query."""

    def __init__(self, index):
        self.types = {}
        self.methods = defaultdict(list)
        self.by_type = defaultdict(list)
        self.by_token = {}
        self.calls = []
        self.explicit = []
        trusted = {row["sha256"] for row in index["manifest"]}
        for row in index["records"]:
            digest = row.get("assembly_sha256")
            if row.get("source_kind") == "metadata_il":
                source, destination = row.get("from"), row.get("to")
                if not all(isinstance(endpoint, dict) and isinstance(endpoint.get("type"), str)
                           and isinstance(endpoint.get("signature"), str)
                           for endpoint in (source, destination)):
                    continue
                caller_digest = digest or source.get("assembly_sha256")
                if (caller_digest in trusted and row.get("status") in {"exact", "unresolved"}
                        and row.get("evidence_id")):
                    if row.get("kind") == "calls":
                        self.calls.append(row)
                    elif row.get("kind") == "overrides" and row["status"] == "exact":
                        self.explicit.append(row)
                continue
            if digest not in trusted or not row.get("type"):
                continue
            key = (digest, row["type"])
            if row.get("member_kind") == "type":
                self.types[key] = row
                self.by_type[type_name(row["type"])].append(key)
            elif row.get("member_kind") == "method" and row.get("signature"):
                if "member" not in row:
                    row = {**row, "member": row.get("name")}
                self.methods[key].append(row)
                self.by_token[digest, token(row.get("metadata_token"))] = row
        # Older graph files contain methods and calls but lack type declarations.
        for key in self.methods.keys() - self.types.keys():
            self.by_type[type_name(key[1])].append(key)
        self.bindings = None

    def lookup_type(self, name, scope=None):
        keys = self.by_type.get(type_name(name), ())
        if scope:
            keys = [key for key in keys if self.types.get(key, {}).get("assembly_name") == scope]
        return keys[0] if len(keys) == 1 else None

    def resolve(self, endpoint):
        """Return the indexed definition for a token or a unique full reference."""
        handle = token(endpoint.get("metadata_token"))
        digest = endpoint.get("assembly_sha256")
        if digest and isinstance(handle, int) and handle >> 24 == 6:
            row = self.by_token.get((digest, handle))
            if row and row["type"] == endpoint.get("type") and row["member"] == endpoint.get("member"):
                return row
        name = endpoint.get("type") or ""
        key = self.lookup_type(name, endpoint.get("assembly_name"))
        sig = endpoint.get("signature")
        if key and sig:
            candidates = [m for m in self.methods[key] if m["signature"] == sig]
            if len(candidates) == 1:
                return candidates[0]
        return None

    def method_binding(self, kind, body, declaration, source, receiver=None):
        row = {"kind": kind, "direction": "incoming", "status": "exact",
               "from": method_id(body), "to": method_id(declaration),
               "unknowns": [RUNTIME_UNKNOWN]}
        if receiver:
            row["receiver_type"] = receiver
        origin = source.get("provenance") or {
            "source_kind": "pe_metadata", "assembly_sha256": body.get("assembly_sha256"),
        }
        row["basis"] = [s["evidence_id"] for s in (source, body, declaration) if s.get("evidence_id")]
        return with_evidence(row, origin)

    def parents(self, key):
        seen = {key}
        while key in self.types:
            row = self.types[key]
            if not row.get("base_type") or "<" in row["base_type"]:
                break
            key = self.lookup_type(row["base_type"], row.get("base_assembly"))
            if not key or key in seen:
                break
            yield key
            seen.add(key)

    def interfaces(self, key):
        seen = set()
        todo = deque([key])
        while todo:
            current = self.types[todo.popleft()]
            scopes = current.get("interface_assemblies", [])
            for pos, iface in enumerate(current.get("interfaces", [])):
                if "<" in iface:
                    continue
                scope = scopes[pos] if pos < len(scopes) else None
                found = self.lookup_type(iface, scope)
                if found in self.types and found not in seen:
                    seen.add(found)
                    todo.append(found)
                    yield found

    def build_bindings(self):
        if self.bindings is not None:
            return self.bindings
        bindings, explicit_slots = {}, set()

        def add(kind, body, decl, source, receiver=None):
            key = (kind, method_key(method_id(body)), method_key(method_id(decl)))
            bindings.setdefault(key, self.method_binding(kind, body, decl, source, receiver))

        for edge in self.explicit:
            body, decl = self.resolve(edge["from"]), self.resolve(edge["to"])
            if body is None or decl is None:
                continue
            owner = self.types.get((decl["assembly_sha256"], decl["type"]), {})
            kind = "implements" if owner.get("kind") == "interface" else "overrides"
            add(kind, body, decl, edge)
            explicit_slots.add(((body["assembly_sha256"], body["type"]), method_key(method_id(decl))))

        for key, typ in self.types.items():
            parents = list(self.parents(key))
            for body in self.methods[key]:
                if not body.get("is_override"):
                    continue
                slot = method_slot(body)
                for parent in parents:
                    matches = [decl for decl in self.methods[parent]
                               if method_slot(decl) == slot and decl.get("is_virtual")]
                    if matches:
                        if len(matches) == 1 and body.get("return_type") == matches[0].get("return_type"):
                            add("overrides", body, matches[0], body)
                        break
            if typ.get("kind") == "interface":
                continue
            for iface in self.interfaces(key):
                for decl in self.methods[iface]:
                    if decl.get("static_member") or decl.get("access") == "private":
                        continue
                    decl_key = method_key(method_id(decl))
                    slot = method_slot(decl)
                    for owner in [key, *parents]:
                        if (owner, decl_key) in explicit_slots:
                            break
                        matches = [body for body in self.methods[owner]
                                   if method_slot(body) == slot and body.get("access") == "public"
                                   and not body.get("static_member")
                                   and body.get("return_type") == decl.get("return_type")]
                        if matches:
                            if len(matches) == 1:
                                add("implements", matches[0], decl, typ, typ["type"])
                            break
        self.bindings = list(bindings.values())
        return self.bindings

    def targets(self, query):
        head, args = signature_parts(query)
        generic = re.search(r"`([0-9]+)$", head)
        if generic:
            head = head[:generic.start()]
        matches = []
        for name, keys in self.by_type.items():
            names = (name, re.sub(r"`\d+", "", name))
            for prefix in (*names, *(name.rsplit(".", 1)[-1] for name in names)):
                if not head.startswith(prefix + "."):
                    continue
                member = head[len(prefix) + 1:]
                for key in keys:
                    matches.append((len(prefix), key, member))
        if not matches:
            return [], False
        length = max(match[0] for match in matches)
        chosen = {(key, member) for size, key, member in matches if size == length}
        if len(chosen) > 1:
            return sorted({key[1] for key, _ in chosen}), True
        key, member = chosen.pop()
        targets = [row for row in self.methods[key] if row["member"] == member
                   and (args is None or method_slot(row)[1] == args)
                   and (generic is None or method_slot(row)[2] == int(generic[1]))]
        return [method_id(row) for row in targets], False

    def follow(self, targets, kinds):
        requested = {method_key(target): target for target in targets}
        bindings = self.build_bindings()
        supers, derived = defaultdict(list), defaultdict(list)
        for edge in bindings:
            src, dst = method_key(edge["from"]), method_key(edge["to"])
            supers[src].append(edge)
            derived[dst].append(edge)

        def walk(links, start, endpoint, kinds):
            seen = set(start)
            todo = deque(start)
            while todo:
                for link in links[todo.popleft()]:
                    if link["kind"] not in kinds:
                        continue
                    yield link
                    key = method_key(link[endpoint])
                    if key not in seen:
                        seen.add(key)
                        todo.append(key)

        if "overrides" in kinds:
            yield from walk(derived, requested, "from", {"overrides"})
            for link in walk(supers, requested, "to", {"overrides"}):
                yield {**link, "direction": "outgoing"}
        if "implementations" in kinds:
            implementations = list(walk(derived, requested, "from", {"implements"}))
            yield from implementations
            for link in walk(supers, requested, "to", {"implements"}):
                yield {**link, "direction": "outgoing"}
            for implementation in implementations:
                for link in walk(derived, [method_key(implementation["from"])], "from", {"overrides"}):
                    yield self.possible(link, "implements", "incoming", implementation["to"], implementation)
        if not {"callees", "callers"} & set(kinds):
            return
        possible_callers = defaultdict(dict)
        if "callers" in kinds:
            for match, target in requested.items():
                for link in walk(supers, [match], "to", {"overrides", "implements"}):
                    possible_callers[method_key(link["to"])][match] = (target, link)

        for edge in self.calls:
            src = self.resolve(edge["from"])
            dst = self.resolve(edge["to"])
            source = method_id(src) if src else edge["from"]
            destination = method_id(dst) if dst else edge["to"]
            row = {**edge, "from": source, "to": destination}
            src_key, dst_key = method_key(source), method_key(destination)
            if "callees" in kinds and src_key in requested:
                yield {**row, "direction": "outgoing"}
                if edge.get("opcode") == "callvirt":
                    for link in walk(derived, [dst_key], "from", {"overrides", "implements"}):
                        yield self.possible(row, "calls", "outgoing", link["from"], link)
            if "callers" in kinds and dst_key in requested:
                yield {**row, "direction": "incoming"}
            if "callers" in kinds and edge.get("opcode") == "callvirt":
                for target, link in possible_callers.get(dst_key, {}).values():
                    yield self.possible(row, "calls", "incoming", target, link)

    def possible(self, row, kind, direction, target, binding):
        return with_evidence({
            **row, "kind": kind, "direction": direction, "status": "possible",
            "dispatch_target": target, "basis": [row["evidence_id"], binding["evidence_id"]],
            "unknowns": [RUNTIME_UNKNOWN, "receiver type and dynamic dispatch are unresolved"],
        }, row.get("provenance") or {"source_kind": "metadata_il"})


def find_relations(index, query, kinds=("callers", "callees"), *, limit=MAX_MATCHES):
    """Find relations in a hash-validated graph returned by load_index."""
    graph = RelationGraph(index)
    targets, ambiguous = graph.targets(query)
    if ambiguous:
        return error(OPERATION, "ambiguous", "multiple types match; specify the declaring type",
                     query=query, candidates=targets)
    unknowns = list(index.get("unknowns", []))
    if not graph.types:
        unknowns.append("index has no type hierarchy; rebuild to inspect virtual and interface dispatch")
    if len(targets) > 1:
        unknowns.append("multiple overloads matched; include the parameter types to select one")
    if targets:
        unknowns.append(RUNTIME_UNKNOWN)
        unknowns.append("Dispatch through unindexed types, constructed generic types, reflection and delegates may be unresolved.")
    else:
        unknowns.append("member declaration was not found in the indexed assemblies")
    selected = {}
    for row in graph.follow(targets, kinds) if targets else ():
        selected.setdefault((row["evidence_id"], row.get("direction")), row)
    rows = sorted(selected.values(), key=lambda row: (
        row["status"] != "exact", row["kind"], row["direction"],
        row["from"]["signature"], row["to"]["signature"], row.get("il_offset") or ""))
    if targets and not rows:
        unknowns.append("no matching relations in the indexed assemblies")
    visible = rows[:limit]
    return envelope(OPERATION, "found" if rows else "not_found", results=visible,
                    query=query, targets=targets, kinds=list(kinds),
                    evidence=list(dict.fromkeys(row["evidence_id"] for row in visible)),
                    available=len(rows), truncated=len(rows) > limit, unknowns=unknowns)


def main():
    parser = JsonArgumentParser(OPERATION, description=__doc__)
    parser.add_argument("query", help="Type.Member or Type.Member(System.Int32)")
    parser.add_argument("--index", help="exact graph file; defaults to RIMKIT_INDEX_FILE")
    parser.add_argument("--with-source", action="append", default=[], metavar="PACKAGE")
    parser.add_argument("--json", action="store_true")
    for kind in KINDS:
        parser.add_argument("--" + kind, action="store_true")
    args = parser.parse_args()
    kinds = tuple(kind for kind in KINDS if getattr(args, kind))
    if not kinds:
        parser.error("select at least one relation")
    selected = args.index or os.environ.get("RIMKIT_INDEX_FILE")
    try:
        if selected:
            index, status = load_index({"index": selected})
        else:
            from rimkit.find import configure_sources, index_assemblies
            warnings = configure_sources(args.with_source)
            status = exact_index({"assemblies": index_assemblies()}, allow_partial=True)
            index = status.get("index")
            status["unknowns"].extend(warnings)
        if index is None or status["status"] != "found":
            report = {**status, "operation": OPERATION}
            report.pop("index", None)
        else:
            report = find_relations(index, args.query, kinds)
            report["unknowns"] = list(dict.fromkeys([*report["unknowns"], *status["unknowns"]]))
            report["index_path"] = selected
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report = error(OPERATION, "tool_failure", str(exc))
    if args.json:
        return emit(report)
    for row in report["results"]:
        if "kind" not in row:
            continue
        target = row.get("dispatch_target")
        dispatch = f" -> {target['signature']}" if target else ""
        print(f"{row['from']['signature']} -> {row['to']['signature']}{dispatch} "
              f"[{row['kind']}, {row['status']}]")
    for message in (*report["warnings"], *report["unknowns"]):
        print(f"? {message}")
    if report["truncated"]:
        print(f"Showing {report['result_count']} of {report['available']} relations.")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
