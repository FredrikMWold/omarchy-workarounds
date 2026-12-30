"""JSON interface for the Workarounds registry."""

import argparse
import json
import subprocess
import sys

import patches
import tracker


def details(data, entry):
    return {
        **entry,
        "threads": {ref: data["threads"].get(ref) for ref in entry["links"]},
        "failed": [ref for ref in entry["links"] if ref in data["failed"]],
        "versions": {name: data["versions"].get(name) for name in entry["packages"]},
        "lastCheck": data.get("lastCheck"),
        "error": data.get("error", ""),
        "drift": tracker.drift(entry["fix"]) if entry["stage"] == "active" else {},
    }


def review(data):
    for entry in data["entries"]:
        if entry["stage"] != "active":
            continue
        item = details(data, entry)
        signals = [ref for ref, thread in item["threads"].items()
                   if ref not in item["failed"] and thread and (thread["state"] == "MERGED" or (
                       thread["kind"] == "Issue" and thread["state"] == "CLOSED"
                       and thread.get("reason") not in ("NOT_PLANNED", "DUPLICATE")))]
        yield {**item, "signals": signals + entry.get("ready", [])}


def strings(values):
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() and "\n" not in v
                                                and "\r" not in v for v in values):
        raise tracker.Problem("Expected an array of single-line strings")
    return values


def save(data, entry, args, fields, captured):
    command = args.command
    allowed = {
        "add": {"title", "notes", "links", "packages"},
        "update": {"title", "notes", "links", "packages"},
        "fix": {"change", "targets", "rollback", "verify", "original"},
        "resolve": {"verification"},
    }
    if not isinstance(fields, dict) or not fields or fields.keys() - allowed[command]:
        raise tracker.Problem("Expected JSON fields: " + ", ".join(sorted(allowed[command])))
    for key, value in fields.items():
        if key not in ("links", "packages", "targets") and (
                not isinstance(value, str) or len(value) > 4000
                or (not value.strip() and key not in ("notes", "original"))):
            raise tracker.Problem(f"Invalid {key}")

    stage = entry.get("stage", "investigating")
    fix = entry.get("fix", {})
    if command == "fix":
        if stage == "resolved":
            raise tracker.Problem("Add a new investigation for a recurrence")
        stage = "active"
        fix = {**fields, "targets": list(dict.fromkeys(strings(fields.get("targets", [])) + list(captured)))}
    elif command == "resolve":
        if stage == "resolved":
            raise tracker.Problem("Already resolved")
        stage = "resolved"
    links = strings(fields.get("links", entry.get("links", [])))
    packages = fields.get("packages", entry.get("packages", {}))
    if not isinstance(packages, dict) or any(
        not isinstance(v, str) or not k or ">=" in k or any(c.isspace() for c in k + v)
        for k, v in packages.items()
    ) or any(any(c.isspace() for c in ref) for ref in links):
        raise tracker.Problem("Expected individual references and a package-to-version object")
    key = tracker.edit(data, {
        "id": entry.get("id"), "stage": stage,
        "title": fields.get("title", entry.get("title", "")),
        "notes": fields.get("notes", entry.get("notes", "")),
        "links": "\n".join(links),
        "packages": " ".join(k + (">=" + v if v else "") for k, v in packages.items()),
        "targets": "\n".join(strings(fix.get("targets", []))),
        **{name: fix.get(name, "") for name in ("change", "rollback", "verify")},
    })
    record = next(e for e in data["entries"] if e["id"] == key)
    if command == "fix":
        targets = record["fix"]["targets"]
        if not set(args.hash).issubset(targets):
            raise tracker.Problem("Each --hash must exactly match a target")
        if "original" in fields:
            record["fix"]["original"] = fields["original"]
        if args.hash:
            record["fix"].setdefault("checksums", {}).update({path: tracker.checksum(path) for path in args.hash})
        if captured:
            record["fix"].setdefault("patches", {}).update(captured)
        if record["fix"].get("patches", {}).keys() & record["fix"].get("checksums", {}).keys():
            raise tracker.Problem("Choose either --hash or --commit for a file")
    elif command == "resolve":
        record["resolution"]["verification"] = fields["verification"]
    return details(data, record)


def parser():
    cli = argparse.ArgumentParser(prog="workarounds", description=__doc__,
                                  epilog="Writes take one JSON object on stdin. Only check contacts GitHub.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List problems").add_argument("--active", action="store_true")
    commands.add_parser("show", help="Show a record and cached upstream state").add_argument("id")
    commands.add_parser("check", help="Refresh GitHub state and installed versions")
    commands.add_parser("review", help="Review active fixes, cached signals and file drift (read only)")
    for command, description in {
        "add": 'Start investigating. JSON: {"title":"...", "notes":"...", "links":["owner/repo#1"], "packages":{"name":"1.0","unknown":""}}',
        "update": "Patch title, notes, links or packages using the add format. Collections replace in full.",
        "fix": 'Record the applied fix. JSON: {"change":"...", "targets":["/path"], "rollback":"...", "verify":"...", "original":"backup or prior values"}',
        "resolve": 'Record a verified resolution, without changing the system. JSON: {"verification":"result"}',
    }.items():
        sub = commands.add_parser(command, help=description, description=description)
        if command != "add":
            sub.add_argument("id")
        if command == "fix":
            sub.add_argument("--hash", action="append", default=[], metavar="FILE",
                             help="Record SHA-256 for this file target (repeatable)")
            sub.add_argument("--commit", action="append", default=[], nargs=2, metavar=("ROOT", "SHA"),
                             help="Track files and inserted blocks from a dedicated Git commit (repeatable)")
        if command == "resolve":
            sub.add_argument("--verified", action="store_true", required=True,
                             help="Confirm approved removal (if applicable) and successful verification")
    return cli


def execute(args, stream):
    if args.command == "check":
        data, events = tracker.check()
        return {**{k: data.get(k) for k in ("lastCheck", "failed", "error")}, "changes": len(events)}
    captured = {}
    if args.command == "fix":
        for directory, revision in args.commit:
            patch = patches.capture(directory, revision)
            if captured.keys() & patch.keys():
                raise tracker.Problem("Multiple commits touch the same file; review manually")
            captured.update(patch)
        if any(state != "unchanged" for state in tracker.drift({"patches": captured}).values()):
            raise tracker.Problem("Cannot confirm all inserted blocks in the installed files")
    fields = None
    if args.command in ("add", "update", "fix", "resolve"):
        payload = stream.read(65537)
        if len(payload) > 65536:
            raise tracker.Problem("Input exceeds 64 KiB")
        fields = json.loads(payload)
    with tracker.registry() as data:
        if args.command == "list":
            return [{k: e[k] for k in ("id", "title", "stage")} for e in data["entries"]
                    if not args.active or e["stage"] == "active"]
        if args.command == "review":
            return list(review(data))
        entry = {}
        if args.command != "add":
            entry = next((e for e in data["entries"] if e["id"] == args.id), None)
            if not entry:
                raise tracker.Problem("missing")
        if args.command == "show":
            return details(data, entry)
        return save(data, entry, args, fields, captured)


if __name__ == "__main__":
    try:
        result = execute(parser().parse_args(), sys.stdin)
        print(json.dumps(result))
        if isinstance(result, dict) and result.get("error") and sys.argv[1] == "check":
            sys.exit(1)
    except (tracker.Problem, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
