"""Read an optional RimWorld 1.6 RuntimeProbe snapshot without starting the game."""

import json
from pathlib import Path
import re
import sys

from rimkit.report import JsonArgumentParser, emit, envelope, error, provenance, sha256


OPERATION = "runtime.snapshot"
SOURCE = "rimkit.runtime_probe"
DEF_TYPES = ("ThingDef", "JobDef")
GAME_VERSION = re.compile(r"1\.6\.\d+(?: rev\d+)?")
MAX_BYTES = 8 * 1024 * 1024
LIMITS = {"defs": 16, "fields": 16, "components": 64, "active_mods": 2048,
          "assemblies": 512, "registrations": 1024}


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate key in runtime snapshot")
    return value


def _invalid_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def _rows(container, name):
    rows = container.get(name)
    if not isinstance(rows, list) or len(rows) > LIMITS[name]:
        raise ValueError(f"invalid {name} list in runtime snapshot")
    return rows


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rows_have_text(rows, *keys):
    return all(isinstance(row, dict) and all(_text(row.get(key)) for key in keys) for row in rows)


def _validate_defs(rows):
    if not _rows_have_text(rows, "def_type", "def_name", "status"):
        raise ValueError("invalid Def record in runtime snapshot")
    identities = {(row["def_type"], row["def_name"]) for row in rows}
    if len(identities) != len(rows):
        raise ValueError("duplicate Def in runtime snapshot")
    for row in rows:
        if row["def_type"] not in DEF_TYPES or row["status"] not in {"observed", "missing"}:
            raise ValueError("invalid Def type or status in runtime snapshot")
        fields = _rows(row, "fields")
        components = _rows(row, "components")
        if row["status"] == "missing" and (fields or components):
            raise ValueError("missing Def has values in runtime snapshot")
        if not _rows_have_text(fields, "field") or len({field["field"] for field in fields}) != len(fields):
            raise ValueError("invalid or duplicate field in runtime snapshot")
        if any("value" not in field or type(field["value"]) not in (str, bool, int, type(None))
               for field in fields):
            raise ValueError("invalid field value in runtime snapshot")
        if not _rows_have_text(components, "properties_class"):
            raise ValueError("invalid component declaration in runtime snapshot")
        if any(comp.get("component_class") is not None and not _text(comp["component_class"])
               for comp in components) or type(row.get("components_truncated")) is not bool:
            raise ValueError("invalid component metadata in runtime snapshot")


def read_snapshot(path):
    """Return the bounded snapshot and evidence identifying the exact input bytes."""
    try:
        path = Path(path).expanduser().resolve()
    except RuntimeError as exc:
        raise ValueError(f"cannot resolve runtime snapshot path: {exc}") from exc
    if not path.is_file():
        raise ValueError(f"runtime snapshot must be a regular file: {path}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("runtime snapshot exceeds 8 MiB")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError(f"invalid runtime snapshot JSON: {exc}") from exc
    if (not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("source") != SOURCE or data.get("phase") != "post_def_load"):
        raise ValueError("expected a RuntimeProbe post_def_load snapshot with schema 1")
    if (not _text(data.get("run_id")) or not re.fullmatch(r"[a-f0-9]{32}", data["run_id"])
            or type(data.get("process_id")) is not int or data["process_id"] < 1
            or not _text(data.get("game_version")) or not GAME_VERSION.fullmatch(data["game_version"])
            or any(not _text(data.get(key)) for key in ("captured_at_utc", "platform", "clr_version"))
            or type(data.get("map_loaded")) is not bool
            or type(data.get("ticks_game")) is not int or data["ticks_game"] < 0):
        raise ValueError("invalid run metadata in runtime snapshot")
    order = _rows(data, "active_mods")
    if not order or not all(_text(pid) for pid in order) or len(order) != len(set(_normalized_order(order))):
        raise ValueError("invalid active mod order in runtime snapshot")
    _validate_defs(_rows(data, "defs"))
    if not _rows_have_text(_rows(data, "assemblies"), "name", "version", "mvid") or type(data.get("assemblies_truncated")) is not bool:
        raise ValueError("invalid assembly metadata in runtime snapshot")
    harmony = data.get("harmony")
    if (not isinstance(harmony, dict) or harmony.get("status") not in ("observed", "partial", "unavailable")
            or type(harmony.get("truncated")) is not bool
            or not _rows_have_text(_rows(harmony, "registrations"), "target", "kind", "owner", "patch_method")):
        raise ValueError("invalid Harmony metadata in runtime snapshot")
    identity = {key: data[key] for key in ("run_id", "process_id", "game_version", "captured_at_utc", "phase")}
    return data, provenance(OPERATION, SOURCE, path, sha256(raw), **identity)


def _normalized_order(order):
    return [pid.strip().lower() for pid in order]


def _profile_problem(profile, data):
    if profile is None:
        return "no static profile is available for comparison"
    release, *revision = data["game_version"].split()
    expected_release, *expected_revision = profile.build.split()
    parts = expected_release.count(".") + 1
    if expected_release != ".".join(release.split(".")[:parts]) or (expected_revision and revision != expected_revision):
        return f"snapshot game version {data['game_version']} differs from profile {profile.build}"
    if _normalized_order(data["active_mods"]) != list(profile.order):
        return "snapshot active mod order differs from the static profile"
    return None


def _static_scalar(value, observed, field):
    value = value.strip()
    if type(observed) is bool:
        return {"true": True, "false": False}[value.lower()]
    if type(observed) is int:
        if not re.fullmatch(r"[+-]?[0-9]+", value):
            raise ValueError("expected a decimal integer")
        return int(value)
    if field in {"thingClass", "driverClass"} and "." not in value and observed.endswith("." + value):
        raise ValueError("the XML class name is unqualified")
    return value


def compare_field(path, def_name, field, static_value, profile, *, def_type=None):
    """Compare a static XML field to a unique runtime observation from the same profile."""
    result = {"status": "unknown", "def_name": def_name, "field": field,
              "static_value": static_value, "observed_value": None, "evidence": None}
    try:
        data, evidence = read_snapshot(path)
    except (OSError, ValueError) as exc:
        return {**result, "reason": str(exc)}
    result["evidence"] = evidence
    defs = [row for row in data["defs"] if row["def_name"] == def_name and row["status"] == "observed"
            and (def_type is None or row["def_type"] == def_type)]
    if len(defs) != 1:
        return {**result, "reason": "Def is absent or ambiguous in the runtime snapshot"}
    selected = defs[0]
    result["def_type"] = selected["def_type"]
    observed = next((row["value"] for row in selected["fields"] if row["field"] == field), None)
    result["observed_value"] = observed
    if problem := _profile_problem(profile, data):
        return {**result, "reason": problem}
    if observed is None or static_value is None:
        return {**result, "reason": "runtime or static field value is unavailable"}
    try:
        expected = _static_scalar(static_value, observed, field)
    except (KeyError, ValueError) as exc:
        return {**result, "reason": f"cannot compare the XML field as a runtime scalar ({exc})"}
    if expected != observed:
        return {**result, "status": "mismatch", "reason": "runtime value differs from static XML"}
    return {**result, "status": "match"}


def _selection(data, args):
    if args.assemblies:
        return data["assemblies"], data["assemblies_truncated"], []
    if args.harmony:
        harmony = data["harmony"]
        unknowns = [] if harmony["status"] == "observed" else [f"Harmony capture is {harmony['status']}"]
        return harmony["registrations"], harmony["truncated"], unknowns
    defs = [row for row in data["defs"] if (args.name is None or row["def_name"] == args.name)
            and (args.def_type is None or row["def_type"] == args.def_type)]
    if args.field:
        return [{"def_name": row["def_name"], "def_type": row["def_type"], **field}
                for row in defs for field in row["fields"] if field["field"] == args.field], False, []
    return defs, any(row["components_truncated"] for row in defs), []


def main(argv=None):
    parser = JsonArgumentParser(OPERATION, prog="rimkit runtime", description=__doc__)
    parser.add_argument("file", help="runtime-snapshot.json written by the RuntimeProbe Pickle step")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--def", dest="name", metavar="NAME", help="select a recorded Def by exact name")
    mode.add_argument("--assemblies", action="store_true", help="list loaded managed assemblies")
    mode.add_argument("--harmony", action="store_true", help="list observed Harmony registrations")
    parser.add_argument("--type", dest="def_type", choices=DEF_TYPES, help="narrow --def to this Def type")
    parser.add_argument("--field", help="select a recorded scalar field of --def")
    parser.add_argument("--json", action="store_true", help="print a JSON evidence report")
    args = parser.parse_args(argv)
    if (args.field or args.def_type) and not args.name:
        parser.error("--field and --type require --def")
    try:
        data, evidence = read_snapshot(args.file)
    except (OSError, ValueError) as exc:
        if args.json:
            return emit(error(OPERATION, "invalid_input", str(exc)))
        print(f"FAIL {str(exc)!r}", file=sys.stderr)
        return 1
    rows, truncated, unknowns = _selection(data, args)
    status = "found"
    if args.harmony and not rows and unknowns:
        status = "unchecked"
    if args.name and not rows:
        status = "not_found"
        unknowns.append("selection was not recorded in this snapshot")
    summary = {key: data[key] for key in ("game_version", "run_id", "process_id", "captured_at_utc", "active_mods",
                                          "phase", "map_loaded", "ticks_game", "platform", "clr_version")}
    summary.update(assembly_count=len(data["assemblies"]), assemblies_truncated=data["assemblies_truncated"],
                   harmony_status=data["harmony"]["status"], harmony_problem=data["harmony"].get("problem"),
                   harmony_registration_count=len(data["harmony"]["registrations"]),
                   harmony_truncated=data["harmony"]["truncated"])
    report = envelope(OPERATION, status, results=rows, truncated=truncated,
                      evidence=[evidence], unknowns=unknowns, snapshot=summary)
    if args.json:
        return emit(report)
    print(f"RimWorld {data['game_version']} · {data['captured_at_utc']} · {len(data['active_mods'])} mods · "
          f"{summary['assembly_count']} assemblies · Harmony {summary['harmony_status']}")
    if not (args.assemblies or args.harmony or args.name):
        print("Load order: " + " → ".join(data["active_mods"]))
    for row in rows:
        if args.assemblies:
            print(f"{row['name']} {row['version']}  MVID {row['mvid']}  {row.get('path') or ''}")
        elif args.harmony:
            print(f"{row['target']}  [{row['kind']}] {row['owner']} → {row['patch_method']}")
        elif args.field:
            print(f"{row['def_type']}/{row['def_name']}.{row['field']} = {row['value']}")
        else:
            print(f"{row['def_type']}/{row['def_name']} [{row['status']}] {row.get('package_id') or ''}")
            for field in row["fields"]:
                print(f"  {field['field']} = {field['value']}")
            for comp in row["components"]:
                print(f"  {comp['properties_class']} → {comp.get('component_class') or '?'}")
    for note in unknowns:
        print(f"UNKNOWN {note}")
    if truncated:
        print("The snapshot limited this selection.")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
