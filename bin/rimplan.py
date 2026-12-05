#!/usr/bin/env python3
"""Validate typed Def/XML and staged file-change plans."""

import argparse
import base64
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from rimallow import (Policy, Refusal, artifact_path, check_name, input_path, json_object,
                      lexical_path, read_regular, reserved_paths, save_artifact, schema_one,
                      string, strings, workspace_path)
from rwjson import FAILURE_STATUSES, JsonArgumentParser, emit, envelope, is_sha256, sha256
from rwprofile import version_key


OPERATIONS = {"add", "replace", "remove", "set", "insert"}
INPUT_ERRORS = (OSError, ValueError, RuntimeError, etree.LxmlError)
PLAN_FIELDS = {"target", "operation", "xpath", "expected_matches"}


class XPathMismatch(ValueError):
    pass


def plan_digest(plan):
    return sha256(json.dumps({key: value for key, value in plan.items() if key != "validation"},
                             sort_keys=True, separators=(",", ":")).encode())


def hash_or_absent(value, label):
    if value is not None and not is_sha256(value):
        raise ValueError(f"{label} must be a SHA-256 digest or null")
    return value


def xml(raw):
    root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError("DOCTYPE is not supported in plan XML")
    return root


def xml_intent(data):
    target = data.get("target")
    if not isinstance(target, dict):
        raise ValueError("plan target.source is required")
    source = string(target.get("source"), "target.source")
    operation = string(data.get("operation"), "operation")
    if operation not in OPERATIONS:
        raise ValueError("unsupported plan operation")
    expected = data.get("expected_matches")
    if type(expected) is not int or expected < 0:
        raise ValueError("expected_matches must be a non-negative integer")
    xpath = string(data.get("xpath"), "xpath")
    return source, operation, xpath, expected, etree.XPath(xpath)


def inspect_xpath(intent, path, raw):
    _, operation, xpath, expected, query = intent
    if path.suffix.casefold() != ".xml":
        raise ValueError("typed target.source must be XML")
    matches = query(xml(raw) if raw is not None else etree.Element("rimkit_empty"))
    if not isinstance(matches, list):
        raise ValueError("XPath must return a node set")
    return {"source": str(path), "operation": operation, "xpath": xpath,
            "expected_matches": expected, "actual_matches": len(matches) if raw is not None else 0}


def choice(value, override, base, label):
    configured = input_path(value, base) if value is not None else None
    explicit = input_path(override) if override else None
    if configured and explicit and configured != explicit:
        raise ValueError(f"{label} differs between plan and command line")
    return configured or explicit


def load_ownership(path, workspace):
    raw = read_regular(path)
    manifest = json_object(raw)
    if "schema" in manifest or "workspace" in manifest:
        if not schema_one(manifest.get("schema")):
            raise ValueError("ownership manifest schema must be 1")
        if input_path(manifest.get("workspace"), path.parent) != workspace:
            raise ValueError("ownership workspace differs from the selected workspace")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("ownership manifest files must be an object")
    records = {}
    for value, record in files.items():
        relative = lexical_path(value, workspace)
        if relative == workspace or not relative.is_relative_to(workspace):
            raise ValueError(f"invalid ownership path: {value}")
        name = relative.relative_to(workspace).as_posix()
        if name in records:
            raise ValueError(f"duplicate ownership path: {name}")
        if isinstance(record, str):
            record = {"owner": string(record, "ownership owner")}
        elif isinstance(record, dict):
            if "owner" in record:
                string(record["owner"], "ownership owner")
            if "sha256" in record:
                hash_or_absent(record["sha256"], "ownership sha256")
            elif record.get("owner"):
                raise ValueError(f"ownership sha256 is required for {name}")
        else:
            raise ValueError(f"invalid ownership entry for {name}")
        records[name] = record
    return records, sha256(raw)


def ownership_error(records, relative, owner, actual):
    entry = records.get(relative, {})
    if not entry.get("owner"):
        return f"missing owner for {relative}"
    if entry["owner"] != owner:
        return f"ownership conflict for {relative}: {entry['owner']}"
    if "sha256" in entry and entry["sha256"] != actual:
        return f"ownership source hash mismatch for {relative}"
    return None


def required_declarations(plan, base):
    checks = plan.get("required_checks", [])
    if not isinstance(checks, list):
        raise ValueError("plan required_checks must be an array")
    result = {}
    for item in checks:
        if not isinstance(item, dict):
            raise ValueError("each required check must be an object")
        name = check_name(item.get("name"))
        if name in result:
            raise ValueError(f"duplicate required check: {name}")
        path = input_path(item.get("report"), base) if "report" in item else None
        statuses = strings(item.get("accepted_statuses"), "accepted_statuses", nonempty=True)
        result[name] = (path, statuses)
    return result


def matches_check(name, operation):
    return operation == name or ("." not in name and operation.startswith(name + "."))


@dataclass(frozen=True)
class Change:
    relative: str
    new: bytes
    old_hash: str | None
    new_hash: str

    def public(self, owner):
        return {"path": self.relative, "owner": owner, "exists": self.old_hash is not None,
                "old_sha256": self.old_hash, "new_sha256": self.new_hash}


class PlanAudit:
    def __init__(self, path):
        # Keep the lexical path as well, so an input alias cannot be used as an output.
        self.input = Path(path).expanduser().absolute()
        self.path = self.input
        self.raw = None
        self.plan = {}
        self.workspace = None
        self.policy = None
        self.policy_workspace = None
        self.policy_path = self.ownership_path = None
        self.policy_hash = self.ownership_hash = None
        self.owner = None
        self.owners = {}
        self.violations = []
        self.unknowns = []
        self.expected = {}
        self.actual = {}
        self.ownership_hashes = {}
        self.check_reports = []
        self.changes = []
        self.xml_results = []
        self.inputs = {self.input}
        self.targets = set()
        self.pins = {}

    def read(self, args):
        self.path = self.input.resolve()
        self.inputs.add(self.path)
        self.raw = read_regular(self.path)
        self.plan = json_object(self.raw)
        base = self.path.parent
        for field in ("workspace", "allowlist", "ownership_manifest"):
            if field in self.plan:
                string(self.plan[field], f"plan {field}")
        self.workspace = choice(self.plan.get("workspace"), getattr(args, "workspace", None),
                                base, "workspace")
        self.policy_path = choice(self.plan.get("allowlist"), args.allowlist, base, "allowlist")
        self.ownership_path = choice(self.plan.get("ownership_manifest"), args.ownership,
                                     base, "ownership manifest")
        self.inputs.update(path for path in (self.policy_path, self.ownership_path) if path)

    def inputs_hashes(self):
        for attr in ("policy", "ownership"):
            path = getattr(self, attr + "_path")
            if path and getattr(self, attr + "_hash") is None:
                try:
                    setattr(self, attr + "_hash", sha256(read_regular(path)))
                except INPUT_ERRORS:
                    self.unknowns.append(f"{attr} hash unavailable: {path}")
        if self.policy is None and self.policy_path and self.policy_hash:
            try:
                raw = read_regular(self.policy_path)
                self.policy_workspace = input_path(json_object(raw).get("workspace"),
                                                   self.policy_path.parent)
                self.policy = Policy.load(self.policy_path, self.workspace, legacy=True, raw=raw)
            except INPUT_ERRORS:
                pass

    def schema(self):
        plan = self.plan
        if not schema_one(plan.get("schema")):
            raise ValueError("plan schema must be 1")
        top_intent = xml_intent(plan) if PLAN_FIELDS & plan.keys() or "files" not in plan else None
        files = plan.get("files", [])
        if not isinstance(files, list) or ("files" in plan and not files):
            raise ValueError("plan files must be a non-empty array")
        file_intents = {}
        for item in files:
            if not isinstance(item, dict):
                raise ValueError("each file change must be an object")
            name = string(item.get("path"), "file path")
            if name in self.expected:
                raise ValueError(f"duplicate plan path: {name}")
            if "expected_sha256" not in item:
                raise ValueError(f"expected_sha256 is required for {name}")
            self.expected[name] = hash_or_absent(item["expected_sha256"], "expected_sha256")
            content = {"content", "content_base64", "source"} & item.keys()
            if len(content) != 1:
                raise ValueError(f"{name} needs exactly one of content, content_base64 or source")
            value = item[next(iter(content))]
            if not isinstance(value, str):
                raise ValueError(f"file content or source must be a string for {name}")
            if PLAN_FIELDS & item.keys():
                file_intents[name] = xml_intent(item)
        if "validation" in plan and not isinstance(plan["validation"], dict):
            raise ValueError("plan validation must be an object")
        owner = plan.get("owner")
        if owner is not None:
            self.owner = string(owner, "plan owner")
        for field in ("version", "game_version"):
            if field in plan and plan[field] != "1.6":
                raise ValueError(f"unsupported RimWorld {field}: {plan[field]}")
        strings(plan.get("evidence"), "plan evidence IDs", nonempty=True)
        if "profile" in plan:
            self.profile(plan["profile"])
        checks = required_declarations(plan, self.path.parent)
        self.inputs.update(path for path, _ in checks.values() if path)
        return top_intent, files, file_intents, checks

    def profile(self, record):
        if (not isinstance(record, dict) or record.get("game_version") != "1.6"
                or not is_sha256(record.get("sha256"))):
            raise ValueError("profile must carry path, sha256 and game_version 1.6")
        path = input_path(record.get("path"), self.path.parent)
        self.inputs.add(path)
        raw = read_regular(path)
        if sha256(raw) != record["sha256"]:
            raise Refusal(f"profile hash mismatch: {path}")
        config = xml(raw)
        version = config.findtext("version", "").strip().split()
        if config.tag != "ModsConfigData" or not version or version_key(version[0])[:2] != (1, 6):
            raise ValueError(f"profile does not declare RimWorld 1.6: {path}")
        self.pins[path] = record["sha256"]

    def paths(self, files, intent, file_intents, *, legacy):
        entries = [(item["path"], item, file_intents.get(item["path"])) for item in files]
        if intent:
            entries.append((intent[0], None, intent))
        for value, _, specification in entries:
            for name in (value, specification[0] if specification else value):
                try:
                    self.targets.add(lexical_path(name, self.workspace))
                except Refusal:
                    continue
        paths, xml_specs, seen = [], {}, set()
        for value, item, specification in entries:
            try:
                if self.policy:
                    path, relative = self.policy.check(value)
                elif legacy:
                    path = input_path(value)
                    relative = value
                else:
                    raise Refusal("external allowlist policy is required")
                if path in self.inputs:
                    raise Refusal(f"workflow input cannot be a change target: {relative}")
                if specification:
                    source_value = specification[0]
                    source, _ = self.policy.check(source_value) if self.policy else (path, relative)
                    if source != path:
                        raise ValueError(f"file XML target.source must match its change path: {relative}")
                    if path in xml_specs:
                        raise ValueError(f"duplicate XML intent for {relative}")
                    xml_specs[path] = specification
                if item:
                    if relative in seen:
                        raise ValueError(f"duplicate normalized plan path: {relative}")
                    seen.add(relative)
                    paths.append((path, relative, item))
            except Refusal as exc:
                if str(exc) not in self.violations:
                    self.violations.append(str(exc))
        if self.violations:
            for path, relative, item in paths:
                try:
                    old = read_optional(path)
                    self.expected[relative] = item["expected_sha256"]
                    self.actual[relative] = sha256(old) if old is not None else None
                except OSError as exc:
                    self.unknowns.append(f"current hash unavailable for {relative}: {exc}")
            self.unknowns.append("current hashes were not read for rejected target paths")
            raise Refusal(self.violations[0])
        if files and any(path not in {entry[0] for entry in paths} for path in xml_specs):
            raise ValueError("XML target.source must identify a file change in the plan")
        return paths, xml_specs

    def reports(self, checks):
        for required in self.policy.checks:
            name = check_name(required)
            if not any(matches_check(name, declaration) for declaration in checks):
                raise Refusal(f"missing required check declaration: {required}")
        for name, (path, accepted) in checks.items():
            if path is None or not path.is_file():
                raise Refusal(f"missing required check report: {name}")
            raw = read_regular(path)
            try:
                report = json_object(raw)
                if not schema_one(report.get("schema")):
                    raise ValueError("expected schema 1")
                operation = string(report.get("operation"), "report operation")
                status = string(report.get("status"), "report status")
                if "ok" in report and type(report["ok"]) is not bool:
                    raise ValueError("report ok must be boolean")
                if "command_exit_code" in report and type(report["command_exit_code"]) is not int:
                    raise ValueError("report command_exit_code must be an integer")
            except ValueError as exc:
                raise ValueError(f"invalid required check report {name}: {exc}") from exc
            digest = sha256(raw)
            self.check_reports.append({"name": name, "path": str(path), "sha256": digest,
                                       "report": report})
            if not matches_check(name, operation):
                raise Refusal(f"required check operation mismatch: {name} != {operation}")
            if (status not in accepted or status in FAILURE_STATUSES
                    or status.lower() in {"fail", "failed", "blocked", "error"}
                    or report.get("ok") is False or report.get("command_exit_code", 0) != 0):
                raise Refusal(f"required check did not pass: {name} ({status})")
            self.pins[path] = digest

    def check_xpath(self, spec, path, raw):
        result = inspect_xpath(spec, path, raw)
        self.xml_results.append(result)
        if result["actual_matches"] != result["expected_matches"]:
            raise XPathMismatch(
                f"XPath match count for {path}: expected {result['expected_matches']}, "
                f"found {result['actual_matches']}")

    def inspect(self, args, *, allow_legacy=False, require_files=False):
        self.read(args)
        legacy = (allow_legacy and "files" not in self.plan and not self.ownership_path
                  and "owner" not in self.plan and not args.output)
        intent, files, file_intents, checks = self.schema()
        if require_files and not files:
            raise ValueError("apply plan files must be a non-empty array")
        ids = self.plan["evidence"]
        canonical_ids = all(item.startswith("ev-") and is_sha256(item[3:]) for item in ids)
        if not legacy and not canonical_ids:
            raise ValueError("plan evidence IDs must be Phase 4 ev-<sha256> IDs")
        if self.policy_path:
            raw_policy = read_regular(self.policy_path)
            self.policy_hash = sha256(raw_policy)
            self.policy = Policy.load(self.policy_path, self.workspace, legacy=legacy, raw=raw_policy)
            self.workspace = self.policy.workspace
            self.pins[self.policy_path] = self.policy_hash
            legacy = legacy and not self.policy.versioned
        if not legacy and not canonical_ids:
            raise ValueError("plan evidence IDs must be Phase 4 ev-<sha256> IDs")
        self.workspace = self.workspace or Path.cwd().resolve()
        paths, specs = self.paths(files, intent, file_intents, legacy=legacy)
        if legacy:
            if checks:
                raise ValueError("required checks need an owned plan and a schema 1 policy")
            for path, spec in specs.items():
                self.check_xpath(spec, path, read_regular(path))
            self.unknowns.append("read-only XPath inspection; no write validation issued")
            return

        if not self.owner:
            raise Refusal("plan owner is required")
        if not self.ownership_path:
            raise Refusal("ownership manifest is required")
        if not self.ownership_path.is_file():
            raise Refusal(f"ownership manifest is missing: {self.ownership_path}")
        self.owners, self.ownership_hash = load_ownership(self.ownership_path, self.workspace)
        self.pins[self.ownership_path] = self.ownership_hash
        if not files:
            path, relative = self.policy.check(intent[0])
            target = self.plan["target"]
            entry = self.owners.get(relative, {})
            if "expected_sha256" not in target and "sha256" not in entry:
                raise Refusal(f"expected source hash is required for {relative}")
            paths = [(path, relative, {"expected_sha256": hash_or_absent(
                target.get("expected_sha256", entry.get("sha256")), "expected_sha256")})]

        snapshots = []
        for path, relative, item in paths:
            raw = read_optional(path)
            actual = sha256(raw) if raw is not None else None
            self.actual[relative] = actual
            expected = item["expected_sha256"]
            self.expected.pop(item.get("path"), None)
            self.expected[relative] = expected
            entry = self.owners.get(relative, {})
            if "sha256" in entry:
                self.ownership_hashes[relative] = entry["sha256"]
            issue = ownership_error(self.owners, relative, self.owner, actual)
            if issue:
                self.violations.append(issue)
            if expected != actual:
                self.violations.append(f"source hash mismatch for {relative}")
            snapshots.append((path, relative, item, raw, actual))
        if self.violations:
            raise Refusal(self.violations[0])

        for path, relative, item, raw, actual in snapshots:
            if path in specs:
                self.check_xpath(specs[path], path, raw)
            elif path.suffix.casefold() == ".xml":
                raise ValueError(f"XML change requires target, operation, XPath and expected_matches: {relative}")
            if files:
                data = self.proposed(item)
                if path in specs:
                    xml(data)
                self.changes.append(Change(relative, data, actual, sha256(data)))
        self.reports(checks)
        self.pins[self.path] = sha256(self.raw)

    def proposed(self, item):
        if "content" in item:
            return item["content"].encode()
        if "content_base64" in item:
            return base64.b64decode(item["content_base64"], validate=True)
        source, _ = workspace_path(item["source"], self.workspace)
        if self.policy.is_forbidden(source):
            raise Refusal(f"forbidden staged source: {source}")
        if source in self.targets:
            raise Refusal(f"staged source is also a change target: {source}")
        raw = read_regular(source)
        self.inputs.add(source)
        self.pins[source] = sha256(raw)
        return raw

    def validation(self, plan=None):
        return {"status": "validated", "plan_sha256": plan_digest(self.plan if plan is None else plan),
                "workspace": str(self.workspace), "policy_path": str(self.policy_path),
                "policy_sha256": self.policy_hash, "ownership_path": str(self.ownership_path),
                "ownership_sha256": self.ownership_hash,
                "required_checks": {item["name"]: item["sha256"] for item in self.check_reports},
                "new_hashes": {item.relative: item.new_hash for item in self.changes}}

    def reserved(self):
        names = set(self.targets) | self.inputs
        base = self.workspace or self.policy_workspace or self.path.parent
        if self.policy:
            names.update(reserved_paths(self.policy.allowed | self.owners.keys(), self.policy.workspace))
        values = self.plan.get("files")
        candidate_paths = ([item.get("path") for item in values if isinstance(item, dict)]
                           if isinstance(values, list) else [])
        target = self.plan.get("target")
        if isinstance(target, dict):
            candidate_paths.append(target.get("source"))
        if self.policy_workspace and self.policy_workspace != base:
            names.update(reserved_paths(candidate_paths, self.policy_workspace))
        return names | reserved_paths(candidate_paths, base)

    def payload(self, operation, status, code, *, backup=None, changed_files=(), extra=None):
        files = [item.public(self.owner) for item in self.changes]
        result = {"plan": self.plan, "files": files, "owner": self.owner,
                  "backup_location": str(backup) if backup else None, "status": status,
                  "required_checks": self.check_reports, "xml": self.xml_results, **(extra or {})}
        if len(self.xml_results) == 1:
            result.update(self.xml_results[0], evidence=self.plan["evidence"])
        return envelope(
            operation, status, results=[result], evidence=self.plan.get("evidence") if isinstance(
                self.plan.get("evidence"), list) and all(isinstance(item, str) for item in self.plan["evidence"]) else [],
            warnings=self.violations, unknowns=self.unknowns, command_exit_code=code,
            plan_hash=sha256(self.raw) if self.raw is not None else None,
            plan_path=str(self.path), policy_path=str(self.policy_path) if self.policy_path else None,
            policy_hash=self.policy_hash, ownership_path=str(self.ownership_path) if self.ownership_path else None,
            ownership_hash=self.ownership_hash, violations=self.violations, changed_files=list(changed_files),
            expected_hashes=self.expected, actual_hashes=self.actual,
            ownership_expected_hashes=self.ownership_hashes, diff_artifact=None,
            required_checks=self.check_reports)

    def retain(self, report_dir, payload):
        if not report_dir:
            return
        changes = self.plan.get("files")
        if not isinstance(changes, list):
            changes = [self.plan] if self.plan else []
        if not payload["ok"] and self.workspace:
            changes = [self.proposal(item) for item in changes]
        save_artifact(report_dir, payload, raw_plan=self.raw, changes=changes, policy=self.policy,
                      reserved=self.reserved())

    def proposal(self, item):
        if not isinstance(item, dict):
            return item
        result = dict(item)
        if "path" in item:
            try:
                path = lexical_path(item["path"], self.workspace)
                if path.is_relative_to(self.workspace):
                    result["path"] = path.relative_to(self.workspace).as_posix()
            except ValueError:
                pass
        if "source" in item and self.policy:
            try:
                computed = next((change for change in self.changes if change.relative == result.get("path")), None)
                data = computed.new if computed else self.proposed(item)
                result.update(proposed_sha256=sha256(data),
                              proposed_base64=base64.b64encode(data).decode("ascii"))
            except INPUT_ERRORS as exc:
                self.unknowns.append(f"could not retain staged bytes for {item.get('path')}: {exc}")
        return result

    def failure(self, operation, exc, *, backup=None, changed_files=()):
        self.inputs_hashes()
        status, code = ("approval_required", 1) if isinstance(exc, Refusal) else ("invalid_input", 2)
        if isinstance(exc, XPathMismatch) and operation == "rimplan.validate":
            code = 1
        if str(exc) not in self.violations:
            self.violations.append(str(exc))
        if self.expected.keys() - self.actual.keys():
            self.unknowns.append("actual source hashes are unavailable for some proposed targets")
        return self.payload(operation, status, code, backup=backup, changed_files=changed_files)


def read_optional(path):
    try:
        return read_regular(path)
    except FileNotFoundError:
        return None


def write_validation(audit, destination):
    # The existing in-place plan command can write only its own metadata.
    location = Path(destination).expanduser().absolute()
    reserved = audit.reserved()
    if location == audit.path:
        if (audit.input != audit.path or location in audit.targets
                or location in {audit.policy_path, audit.ownership_path}
                or location in audit.pins.keys() - {audit.path}
                or location.is_relative_to(audit.workspace)
                and location.relative_to(audit.workspace).as_posix() in audit.policy.allowed | audit.owners.keys()):
            raise Refusal(f"plan output overlaps an owned path or workflow input: {location}")
        reserved.remove(audit.path)
    location = artifact_path(str(location), policy=audit.policy, reserved=reserved)
    if any(entry.is_relative_to(location) for entry in reserved):
        raise Refusal(f"plan output overlaps an owned path or workflow input: {location}")
    validated = {**audit.plan, "workspace": str(audit.workspace), "allowlist": str(audit.policy_path),
                 "ownership_manifest": str(audit.ownership_path)}
    if "profile" in validated:
        profile = validated["profile"]
        validated["profile"] = {**profile, "path": str(input_path(profile["path"], audit.path.parent))}
    if "required_checks" in validated:
        validated["required_checks"] = [
            {**item, "report": str(input_path(item["report"], audit.path.parent))}
            for item in validated["required_checks"]
        ]
    validated["validation"] = audit.validation(validated)
    data = (json.dumps(validated, indent=2) + "\n").encode()
    if location == audit.path:
        with tempfile.NamedTemporaryFile(dir=location.parent, delete=False) as pending:
            temporary = Path(pending.name)
            try:
                pending.write(data)
                pending.close()
                if read_regular(location) != audit.raw:
                    raise Refusal("plan changed before validation could be saved")
                os.replace(temporary, location)
            finally:
                temporary.unlink(missing_ok=True)
    else:
        with location.open("xb") as output:
            output.write(data)
    audit.plan = validated


def main():
    parser = JsonArgumentParser("rimplan.validate", description=__doc__)
    parser.add_argument("command", choices=("validate",))
    parser.add_argument("plan")
    parser.add_argument("--allowlist")
    parser.add_argument("--ownership")
    parser.add_argument("--output", help="write a validated file-change plan")
    parser.add_argument("--report-dir")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    audit = PlanAudit(args.plan)
    operation = "rimplan.validate"
    try:
        audit.inspect(args, allow_legacy=True, require_files=bool(args.output))
        if args.output:
            write_validation(audit, args.output)
        payload = audit.payload(operation, "validated" if args.output else "found", 0)
    except INPUT_ERRORS as exc:
        payload = audit.failure(operation, exc)
    audit.retain(args.report_dir, payload)
    return emit(payload, payload["command_exit_code"])


if __name__ == "__main__":
    sys.exit(main())
