"""JSON interface for the Workarounds registry."""

import argparse
import json
from pathlib import Path
import stat
import subprocess
import sys

import patches
import evidence
import tracker


def details(data, entry):
    files = tracker.drift(entry["fix"]) if entry["stage"] == "active" else {}
    return {
        **entry,
        "researchStatus": entry.get("research", {}).get("outcome", "unsearched"),
        "upstream": tracker.upstream(entry),
        "threads": {ref: data["threads"].get(ref) for ref in entry["links"]},
        "failed": [ref for ref in entry["links"] if ref in data["failed"]],
        "versions": {name: data["versions"].get(name) for name in entry["packages"]},
        "lastCheck": data.get("lastCheck"),
        "error": data.get("error", ""),
        "drift": files,
        "status": tracker.status(data, entry, files),
        "deployment": tracker.deployment(data, entry),
        "managed": tracker.managed(data, entry),
        "conflicts": tracker.conflicts(data, entry),
        "activity": data.get("activity", {}).get(entry["id"]),
        **{key: {n: data[key][n] for n in entry["packages"] if n in data.get(key, {})}
           for key in ("available", "running")},
    }


def review(data):
    for entry in data["entries"]:
        if entry["stage"] != "active":
            continue
        item = details(data, entry)
        signals = [ref for ref, thread in item["threads"].items()
                   if ref in item["upstream"] and ref not in item["failed"] and thread and (thread["state"] == "MERGED" or (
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
        "add": {"title", "notes", "links", "packages", "search", "scope"},
        "update": {"title", "notes", "links", "packages", "persistence", "search", "scope"},
        "fix": {"change", "targets", "rollback", "verify", "original", "persistence"},
        "resolve": {"verification"},
    }
    if not isinstance(fields, dict) or not fields or fields.keys() - allowed[command]:
        raise tracker.Problem("Expected JSON fields: " + ", ".join(sorted(allowed[command])))
    for key, value in fields.items():
        if key not in ("links", "packages", "targets", "persistence") and (
                not isinstance(value, str) or len(value) > 4000
                or (not value.strip() and key not in ("notes", "original", "search"))):
            raise tracker.Problem(f"Invalid {key}")

    stage = entry.get("stage", "investigating")
    if "persistence" in fields and command != "fix" and stage != "active":
        raise tracker.Problem("Record persistence on active fixes only")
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
        "scope": fields.get("scope", entry.get("scope", "local")),
        "replaceFix": command == "fix", "allowDuplicate": getattr(args, "distinct", False),
        **({"search": fields["search"]} if "search" in fields else {}),
        **({"persistence": fields["persistence"]} if "persistence" in fields else {}),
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
        if not set(args.hash + args.mode).issubset(targets):
            raise tracker.Problem("Each --hash or --mode must exactly match a target")
        if "original" in fields:
            record["fix"]["original"] = fields["original"]
        if args.hash:
            record["fix"].setdefault("checksums", {}).update({path: tracker.checksum(path) for path in args.hash})
        for path in args.mode:
            source = Path(path).expanduser()
            if not source.is_absolute() or not stat.S_ISREG(source.lstat().st_mode):
                raise tracker.Problem("Use a regular file target for --mode")
            record["fix"].setdefault("modes", {})[path] = stat.S_IMODE(source.lstat().st_mode)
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
    commands.add_parser("providers", help="Suggest existing mise owners of installed targets (read only)").add_argument("id")
    commands.add_parser("check", help="Refresh GitHub state and installed versions")
    commands.add_parser("review", help="Review active fixes, cached signals and file drift (read only)")
    panel = commands.add_parser("open", help="Open a record, search or quickly capture a symptom")
    panel.add_argument("id", nargs="?", default="")
    panel.add_argument("--new", action="store_true")
    panel.add_argument("--search", action="store_true")
    for name, description in {
        "research": ('Record a verified search. JSON: {"outcome":"matched","summary":"Where searched and what applies",'
                     '"roles":{"owner/repo#1":"related","owner/repo#2":"downstream","owner/repo#3":"upstream"}}. '
                     'Roles merge into existing links. Classify all matches; use "none" for no matches or '
                     '"incomplete" if blocked. Only upstream links can signal a fix.'),
        "trial": 'After approved removal: {"note":"What changed and what remains to test"}',
        "restore": 'After verified restoration: {"note":"Verification evidence"}',
        "report": 'Agent progress: {"state":"running|waiting|done|failed","note":"Summary or next step"}. For Apply or mise setup, include task "implement" or "persist". Only for an explicitly approved local experiment include localOnlyReason with the approval and reason.',
    }.items():
        sub = commands.add_parser(name, description=description, help=description.split(":")[0].split(".")[0])
        sub.add_argument("id")
        if name == "trial":
            sub.add_argument("--removed", action="store_true", required=True)
        if name == "restore":
            sub.add_argument("--verified", action="store_true", required=True)
    for command, description in {
        "add": 'Start investigating. JSON: {"title":"...", "scope":"local", "notes":"...", "links":["owner/repo#1"], "packages":{"name":"1.0","unknown":""}}. Use "shared" to share the investigation, not the local fix.',
        "update": 'Patch add fields, scope (local or shared), or active persistence: [{"resource":"pkgbuild:owner/repo","package":"name"}]. Collections replace in full. Shared fixes include PKGBUILD resource names. Optional search: public GitHub query sent on checks (empty disables).',
        "fix": 'Run research ID before activation. Record the applied fix. JSON: {"change":"...", "targets":["/path"], "rollback":"...", "verify":"...", "original":"backup or prior values"}',
        "resolve": 'Record a verified resolution, without changing the system. JSON: {"verification":"result"}',
    }.items():
        sub = commands.add_parser(command, help=description, description=description)
        if command != "add":
            sub.add_argument("id")
        else:
            sub.add_argument("--distinct", action="store_true", help="Confirm a similar open problem is distinct")
        if command == "fix":
            sub.add_argument("--hash", action="append", default=[], metavar="FILE",
                             help="Record SHA-256 for this file target (repeatable)")
            sub.add_argument("--mode", action="append", default=[], metavar="FILE",
                             help="Monitor file permissions (repeatable)")
            sub.add_argument("--commit", action="append", default=[], nargs=2, metavar=("ROOT", "SHA"),
                             help="Track files and inserted blocks from a dedicated Git commit (repeatable)")
        if command == "resolve":
            sub.add_argument("--verified", action="store_true", required=True,
                             help="Confirm approved removal (if applicable) and successful verification")
    return cli


def verified_persistence(data, entry):
    items = entry.get("persistence", [])
    if entry["stage"] != "active" or entry.get("trial") or not items:
        return False
    resources = {item["resource"] for item in items}
    if any(item["state"] not in ("declared", "installed")
           for item in tracker.managed(data, entry) if item["resource"] in resources):
        return False
    declared = evidence.declarations(items)
    if any(declared.get(item["resource"]) != "declared" for item in items):
        return False
    builds = [item for item in items if item["resource"].startswith("pkgbuild:")]
    if builds:
        owners = evidence.providers(entry)
        if not all(item in owners for item in builds):
            return False
    return True


def finish_report(request):
    # Inspect mise and package ownership outside the panel's registry lock.
    with tracker.registry() as data:
        entry = tracker.find(data, request)
        if not tracker.persistence_task(data, request):
            return details(data, tracker.report(data, request))
        previous = data.get("activity", {}).get(request["id"])
    verified = verified_persistence(data, entry)
    with tracker.registry() as current:
        tracker.find(current, {"id": request["id"], "expected": entry})
        if current.get("activity", {}).get(request["id"]) != previous:
            raise tracker.Problem("stale")
        return details(current, tracker.report(current, request, verified=verified))


def execute(args, stream):
    if args.command == "providers":
        with tracker.registry() as data:
            entry = tracker.find(data, {"id": args.id})
        return {"persistence": evidence.providers(entry)}
    if args.command == "open":
        if args.id:
            with tracker.registry() as data:
                tracker.find(data, {"id": args.id})
        payload = {"id": args.id, "new": args.new, "search": args.search}
        subprocess.run(["omarchy-shell", "shell", "summon", "fredrik.workarounds", json.dumps(payload)],
                       check=True, stdout=subprocess.DEVNULL, timeout=5)
        return payload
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
    if args.command in ("add", "update", "fix", "resolve", "trial", "restore", "report", "research"):
        payload = stream.read(65537)
        if len(payload) > 65536:
            raise tracker.Problem("Input exceeds 64 KiB")
        fields = json.loads(payload)
        if not isinstance(fields, dict):
            raise tracker.Problem("Expected a JSON object")
    if args.command == "report":
        if not isinstance(fields.get("note"), str) or ("task" in fields and fields["task"] not in ("implement", "persist")):
            raise tracker.Problem("Expected a note and optional implement or persist task")
        if fields.get("state") == "done":
            return finish_report({**fields, "id": args.id})
    with tracker.registry() as data:
        if args.command == "list":
            return [dict(id=e["id"], title=e["title"], stage=e["stage"], scope=e["scope"],
                         deployment=tracker.deployment(data, e),
                         researchStatus=e.get("research", {}).get("outcome", "unsearched")) for e in data["entries"]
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
        if args.command == "research":
            tracker.research(entry, fields)
            return details(data, entry)
        if args.command in ("trial", "restore", "report"):
            if not isinstance(fields.get("note"), str):
                raise tracker.Problem("Expected a note")
            request = {**fields, **vars(args), "action": args.command}
            if args.command == "report":
                tracker.report(data, request)
            else:
                tracker.trial(data, request)
            return details(data, entry)
        return save(data, entry, args, fields, captured)


if __name__ == "__main__":
    try:
        result = execute(parser().parse_args(), sys.stdin)
        print(json.dumps(result))
        if isinstance(result, dict) and result.get("error") and sys.argv[1] == "check":
            sys.exit(1)
    except (tracker.Problem, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        error = {"error": str(exc)}
        if str(exc) in ("researchRequired", "badResearch"):
            error["hint"] = "Use workarounds research --help. Record a search summary and classify all matches before activation."
        print(json.dumps(error), file=sys.stderr)
        sys.exit(1)
