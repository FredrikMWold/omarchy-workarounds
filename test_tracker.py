import fcntl
import io
import json
import re
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent
import brief
import evidence
import launcher
import patches
import tracker


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "applications" / launcher.TEMPLATE.name

    def test_installs_and_updates_managed_launcher(self):
        launcher.install(self.path)
        self.assertEqual(self.path.read_bytes(), launcher.TEMPLATE.read_bytes())
        self.path.write_bytes(b"[Desktop Entry]\nName=Old\n" + launcher.MARKER + b"\n")
        launcher.install(self.path)
        self.assertEqual(self.path.read_bytes(), launcher.TEMPLATE.read_bytes())

    def test_adopts_only_unmodified_legacy_launcher(self):
        self.path.parent.mkdir()
        legacy = launcher.TEMPLATE.read_bytes().split(b"Actions=")[0]
        custom = legacy.replace(b"Name=Workarounds", b"Name=My fixes")
        self.path.write_bytes(custom)
        launcher.install(self.path)
        self.assertEqual(self.path.read_bytes(), custom)
        self.path.write_bytes(legacy)
        launcher.install(self.path)
        self.assertEqual(self.path.read_bytes(), launcher.TEMPLATE.read_bytes())

    def test_leaves_symlinks_alone(self):
        self.path.parent.mkdir()
        self.path.symlink_to("other.desktop")
        launcher.install(self.path)
        self.assertTrue(self.path.is_symlink())
        self.assertFalse(self.path.exists())

    def test_agents_require_opt_in_and_restore_cli_from_synced_skill(self):
        home = self.path.parent.parent
        cli = home / ".local/bin/workarounds"
        skill = home / ".agents/skills/omarchy-workarounds/SKILL.md"
        launcher.agents(home)
        self.assertFalse(skill.exists())
        self.assertFalse(cli.exists())
        launcher.agents(home, opt_in=True)
        self.assertIn(launcher.SKILL_MARKER, skill.read_bytes())
        cli.unlink()
        launcher.agents(home)
        self.assertTrue(cli.stat().st_mode & 0o100)
        cli.write_text("user command")
        with self.assertRaises(SystemExit):
            launcher.agents(home)
        self.assertEqual(cli.read_text(), "user command")


class TrackerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(tracker, "STATE", Path(temp.name)))
        self.original_fetch = tracker.fetch
        self.fetch = self.enterContext(patch.object(tracker, "fetch"))
        self.fetch.return_value = {"org/tool#42": {
            "id": "PR_42", "kind": "PullRequest", "state": "OPEN", "subscription": "UNSUBSCRIBED"
        }}
        self.versions = self.enterContext(patch.object(tracker, "installed_versions"))
        self.versions.return_value = {"tool": "1.0-2"}
        self.packages = self.enterContext(patch.object(tracker.evidence, "packages", return_value=({}, {})))
        self.request = dict(action="save", title="<img src='bad'>", notes="Testing",
                            stage="active", change="Override", targets="/etc/tool.conf\ntool.service",
                            rollback="Remove only the override", verify="Check after restart",
                            links="https://github.com/Org/tool/pull/42#comment org/tool#42",
                            summary="Checked maintainer PR", roles={"org/tool#42": "upstream"},
                            packages="tool>=1.0-10")

    def cli(self, *args, payload=None):
        return agent.execute(agent.parser().parse_args(args), io.StringIO(json.dumps(payload)))

    def save_and_check(self):
        key = tracker.run(self.request)["selected"]
        return {**tracker.run({"action": "check"}), "selected": key}

    def test_activation_requires_research_and_empty_results_are_not_failures(self):
        key = self.cli("add", payload={"title": "Suspend"})["id"]
        fix = {"change": "bounded wait", "targets": ["hook"], "rollback": "restore", "verify": "sleep"}
        self.assertEqual(self.cli("show", key)["researchStatus"], "unsearched")
        for outcome in ("unsearched", "incomplete"):
            if outcome == "incomplete":
                self.cli("research", key, payload={"outcome": outcome, "summary": "GitHub unavailable"})
            with self.assertRaisesRegex(tracker.Problem, "researchRequired"):
                self.cli("fix", key, payload=fix)
        with self.assertRaisesRegex(tracker.Problem, "researchRequired"):
            tracker.run({**self.request, "summary": ""})
        self.cli("research", key, payload={"outcome": "none", "summary": "Checked vendor and package tracker"})
        self.assertEqual(self.cli("fix", key, payload=fix)["researchStatus"], "none")
        self.cli("update", key, payload={"links": ["other/tool#1"]})
        self.assertEqual(self.cli("show", key)["researchStatus"], "incomplete")
        with self.assertRaisesRegex(tracker.Problem, "researchRequired"):
            self.cli("fix", key, payload=fix)
        for bad in ({"outcome": "none"}, {"outcome": "matched"}, {"outcome": "matched", "roles": {"other/tool#1": "fix"}}):
            with self.assertRaisesRegex(tracker.Problem, "badResearch"):
                self.cli("research", key, payload={**bad, "summary": "Checked"})

    def test_downstream_merge_and_related_closure_are_not_removal_signals(self):
        key = self.cli("add", payload={"title": "Suspend", "links": ["org/tool#42"]})["id"]
        roles = {"Org/Tool#42": "downstream", "other/distro#3": "related"}
        self.cli("research", key, payload={"outcome": "matched", "roles": roles, "summary": "Other distro only"})
        self.cli("fix", key, payload={"change": "timeout", "targets": ["hook"], "rollback": "undo", "verify": "wake"})
        self.fetch.return_value["other/distro#3"] = {"kind": "Issue", "state": "OPEN"}
        self.cli("check")
        self.fetch.return_value["org/tool#42"].update(state="MERGED", merge="a"*40)
        self.fetch.return_value["other/distro#3"]["state"] = "CLOSED"
        with patch.object(evidence, "release") as release:
            self.cli("check")
            release.assert_not_called()
        entry = self.cli("review")[0]
        self.assertEqual(entry["signals"], [])
        self.assertEqual(entry["status"], "")
        self.assertEqual([e["state"] for e in entry["changes"]], ["contextChanged"] * 2)
        self.cli("research", key, payload={"outcome": "matched", "summary": "Now tracking vendor",
                 "roles": {"org/tool#42": "upstream"}})
        self.assertEqual(self.cli("review")[0]["signals"], ["org/tool#42"])
        self.assertEqual(self.cli("show", key)["roles"]["other/distro#3"], "related")

    def test_panel_replacement_requires_current_research_but_notes_do_not(self):
        key = tracker.run(self.request)["selected"]
        edit = {**self.request, "id": key, "links": "other/tool#1", "roles": {}, "summary": ""}
        tracker.run({**edit, "notes": "New lead"})
        with self.assertRaisesRegex(tracker.Problem, "researchRequired"):
            tracker.run({**edit, "change": "Different fix"})
        self.assertEqual(self.cli("show", key)["fix"]["change"], "Override")

    def test_resolving_trial_retains_removal_evidence_through_reopen(self):
        key = tracker.run(self.request)["selected"]
        trial = self.cli("trial", key, "--removed", payload={"note": "Disabled hook"})["trial"]
        self.cli("resolve", key, "--verified", payload={"verification": "Rebooted twice"})
        entry = self.cli("show", key)
        self.assertNotIn("trial", entry)
        self.assertEqual(entry["resolution"]["trial"], trial)
        tracker.run({"action": "reopen", "id": key})
        self.assertEqual(self.cli("show", key)["history"][0]["resolution"], entry["resolution"])

    def test_repeated_patch_requires_distinct_nonoverlapping_insertions(self):
        block = patches.blocks(b"@@ -1,0 +2,2 @@\n+a\n+a\n")[0]
        expected = {"blocks": [block, block]}
        self.assertFalse(patches.present(b"a\na\n", expected))
        self.assertFalse(patches.present(b"a\na\na\n", expected))
        self.assertTrue(patches.present(b"a\na\nother\na\na\n", expected))

    def test_queued_brief_honors_new_mute_and_snooze(self):
        key = tracker.run(self.request)["selected"]
        self.fetch.return_value["org/tool#42"]["public"] = True
        self.cli("check")
        tracker.run({"action": "autoBrief", "id": key, "enabled": True})
        with patch.object(brief, "summarize", return_value="Summary") as model:
            for seconds in (-1, 86400):
                tracker.run({"action": "snooze", "id": key, "seconds": seconds})
                brief.run(key, automatic=True)
                model.assert_not_called()
            brief.run(key)
            model.assert_called_once()

    def test_legacy_links_are_monitored_but_not_verified_by_refresh(self):
        key = tracker.run(self.request)["selected"]
        with tracker.registry() as data:
            legacy = data["entries"][0]
            del legacy["roles"], legacy["research"]
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        self.cli("check")
        prior = self.cli("review")[0]
        self.assertEqual(prior["researchStatus"], "unsearched")
        self.assertEqual(prior["signals"], [])
        self.assertEqual(prior["threads"]["org/tool#42"]["state"], "MERGED")
        self.cli("research", key, payload={"outcome": "matched", "summary": "Maintainer repository",
                                         "roles": {"org/tool#42": "upstream"}})
        with self.assertRaisesRegex(tracker.Problem, "stale"):
            tracker.run({**self.request, "id": key, "expected": prior})
        self.assertEqual(self.cli("review")[0]["signals"], ["org/tool#42"])

    def test_public_discovery_is_opt_in_local_and_never_confirms_a_match(self):
        key = self.cli("add", payload={"title": "Private symptom", "notes": "private logs"})["id"]
        node = {"__typename": "PullRequest", "number": 4, "title": "Sleep\nfix",
                "repository": {"nameWithOwner": "Org/Tool", "isPrivate": False}}
        response = {"q0": {"nodes": [node, {**node, "repository": {"nameWithOwner": "org/private", "isPrivate": True}}]}}
        with patch.object(tracker, "graphql", return_value=response) as query:
            self.cli("check")
            query.assert_not_called()
            self.cli("update", key, payload={"search": "DisplayLink FIFO"})
            tracker.run({"action": "packages"})
            query.assert_not_called()
            self.assertEqual(self.cli("check")["changes"], 1)
            self.assertEqual(query.call_args.args[1], {"q0": "DisplayLink FIFO is:public sort:updated-desc"})
            self.assertEqual(self.cli("check")["changes"], 0)
            entry = self.cli("show", key)
            self.assertEqual(entry["links"], [])
            self.assertEqual(entry["researchStatus"], "unsearched")
            self.assertEqual(entry["discovery"]["matches"], {"org/tool#4": {"kind": "PullRequest", "title": "Sleep fix"}})
            query.side_effect = tracker.Problem("githubError")
            self.assertEqual(self.cli("check")["error"], "searchError")
            self.assertTrue(self.cli("show", key)["discovery"]["matches"])
            tracker.run({"action": "dismissMatch", "id": key, "ref": "org/tool#4"})
            query.side_effect = None
            self.assertEqual(self.cli("check")["changes"], 0)
            self.assertFalse(self.cli("show", key)["discovery"]["matches"])
            self.assertNotIn("DisplayLink FIFO", (tracker.STATE / "registry.json").read_text())
            self.cli("update", key, payload={"search": ""})
            query.reset_mock()
            self.cli("check")
            query.assert_not_called()

    def test_offline_save_and_concurrent_edit_during_refresh(self):
        key = tracker.run(self.request)["selected"]
        self.fetch.assert_not_called()
        self.versions.assert_not_called()

        def concurrent_edit(refs):
            with (tracker.STATE / "lock").open() as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if refs == ["org/tool#42"]:
                self.cli("update", key, payload={"notes": "new evidence", "links": ["other/tool#1"]})
            return {refs[0]: self.fetch.return_value["org/tool#42"]}

        self.fetch.side_effect = concurrent_edit
        data = tracker.run({"action": "check"})["data"]
        self.assertEqual(data["entries"][0]["notes"], "new evidence")
        self.assertEqual(list(data["threads"]), ["other/tool#1"])

    def test_release_requires_ancestry_and_stable_tag_not_just_newer_date(self):
        releases = [{"tagName": name, "publishedAt": "2026-12-01", "isPrerelease": name == "beta"}
                    for name in ("beta", "v4.1", "v4.0", "bad\"tag")]
        def query(text, variables):
            if "releases(" in text:
                return {"repository": {"releases": {"nodes": releases}}}
            self.assertNotIn("beta", text)
            self.assertNotIn("bad", text)
            return {"repository": {"t0": {"compare": {"status": "BEHIND"}},
                                   "t1": {"compare": {"status": "DIVERGED"}}}}
        self.assertEqual(evidence.release(query, "org", "tool", "a" * 40), "v4.1")
        self.assertIsNone(evidence.release(query, "org", "tool", "unverified"))

    def test_update_rechecks_packages_locally_and_rejects_running_mismatch(self):
        self.packages.return_value = ({"hyprland": "0.58.0-1"}, {"hyprland": "0.57.2"})
        self.versions.return_value = {"hyprland": "0.57.2-12.1"}
        key = tracker.run({**self.request, "packages": "hyprland>=0.58.0"})["selected"]
        initial = tracker.run({"action": "check"})
        self.assertEqual(initial["status"][key], "available")
        self.fetch.reset_mock()
        self.versions.return_value = {"hyprland": "0.58.0-1"}
        with patch("tracker.package_stamp", return_value="changed"):
            local = tracker.run({"action": "packages"})
        self.assertEqual(local["status"][key], "restart")
        self.assertEqual(local["data"]["lastCheck"], initial["data"]["lastCheck"])
        self.assertEqual(local["data"]["threads"], initial["data"]["threads"])
        self.fetch.assert_not_called()
        self.packages.return_value = ({}, {"hyprland": "0.58.0"})
        self.assertEqual(tracker.run({"action": "check"})["status"][key], "ready")

    def test_trial_and_restore_preserve_owner_and_require_restored_mode(self):
        path = tracker.STATE / "hook"
        path.write_text("test")
        path.chmod(0o644)
        item = {"resource": "pkgbuild:org/my-fix", "package": "my-fix"}
        key = self.cli("add", payload={"title": "Suspend"})["id"]
        self.cli("research", key, payload={"outcome": "none", "summary": "No vendor reports"})
        self.cli("fix", key, "--mode", str(path), payload={"targets": [str(path)], "change": "disable",
                 "rollback": "restore", "verify": "resume", "persistence": [item]})
        with patch("evidence.configs", return_value={"laptop": {"bootstrap": {"packages": {item["resource"]: "latest"}}}}):
            self.versions.return_value = {"my-fix": "1"}
            self.cli("check")
        self.assertEqual(self.cli("show", key)["managed"][0]["state"], "declared")
        path.chmod(0o755)
        trial = self.cli("trial", key, "--removed", payload={"note": "test after reboot"})
        self.assertEqual(trial["status"], "trial")
        with self.assertRaisesRegex(tracker.Problem, "drifted"):
            self.cli("restore", key, "--verified", payload={"note": "not yet"})
        with self.assertRaisesRegex(tracker.Problem, "trialLocked"):
            self.cli("fix", key, payload={"targets": ["new"], "change": "new", "rollback": "undo", "verify": "test"})
        path.chmod(0o644)
        restored = self.cli("restore", key, "--verified", payload={"note": "back"})
        self.assertNotIn("trial", restored)
        self.assertEqual(restored["persistence"], [item])
        self.assertEqual(restored["history"][0]["trial"]["note"], "test after reboot")

    def test_provider_detection_requires_both_receipt_and_package_ownership(self):
        state = tracker.STATE / "mise-pkgbuild"
        state.mkdir()
        receipt = state / "github.com_org_my-fix"
        receipt.write_text("a" * 40 + "\nmy-fix\n")
        entry = {"fix": {"targets": ["/usr/lib/my-hook"]}}
        resource = "pkgbuild:org/my-fix"
        config = {"laptop": {"bootstrap": {"packages": {resource: "latest"}}}}
        with patch.dict("os.environ", XDG_STATE_HOME=str(tracker.STATE)), patch("evidence.configs", return_value=config), \
                patch("evidence.output", return_value="other-package\n") as output:
            self.assertEqual(evidence.providers(entry), [])
            output.return_value = "my-fix\n"
            self.assertEqual(evidence.providers(entry), [{"package": "my-fix", "resource": resource}])
            receipt.unlink()
            self.assertEqual(evidence.providers(entry), [])

    def test_shared_research_and_independent_fixes_on_two_computers(self):
        key = tracker.run({**self.request, "search": "public query"})["selected"]
        self.cli("add", payload={"title": "Hardware only"})
        self.cli("update", key, payload={"scope": "shared", "notes": "Portable findings"})
        self.cli("trial", key, "--removed", payload={"note": "Laptop reboot pending"})
        shared = tracker.STATE / "shared.json"
        portable = shared.read_bytes()
        self.assertEqual(len(json.loads(portable)["entries"]), 1)
        for text in ("Hardware only", "Testing", "Laptop reboot", "Override", "public query", "targets"):
            self.assertNotIn(text, portable.decode())
        with tempfile.TemporaryDirectory() as desktop, patch.object(tracker, "STATE", Path(desktop)):
            incoming = tracker.STATE / "shared.json"
            incoming.write_bytes(portable)
            record = self.cli("show", key)
            self.assertEqual((record["scope"], record["stage"], record["researchStatus"]),
                             ("shared", "investigating", "matched"))
            self.assertEqual(record["deployment"], "known")
            self.assertEqual(record["fix"]["targets"], [])
            self.assertNotIn("trial", record)
            self.cli("fix", key, payload={"change": "Desktop fix", "targets": ["desktop.conf"],
                                         "rollback": "Undo here", "verify": "Test here"})
            self.cli("resolve", key, "--verified", payload={"verification": "Desktop works"})
            self.assertEqual(incoming.read_bytes(), portable)
            self.cli("update", key, payload={"notes": "Upstream change"})
            shared.write_bytes(incoming.read_bytes())
        record = self.cli("show", key)
        self.assertEqual(record["notes"], "Upstream change")
        self.assertEqual(record["trial"]["note"], "Laptop reboot pending")
        self.assertEqual(record["fix"]["rollback"], self.request["rollback"])
        self.assertEqual(len(self.cli("list")), 2)

    def test_shared_removal_and_restore_preserve_local_rollback(self):
        key = tracker.run({**self.request, "scope": "shared"})["selected"]
        shared = tracker.STATE / "shared.json"
        portable = shared.read_bytes()
        shared.unlink()
        record = self.cli("show", key)
        self.assertEqual(record["scope"], "local")
        self.assertEqual(record["fix"]["rollback"], self.request["rollback"])
        self.assertFalse(shared.exists())
        shared.write_bytes(portable)
        self.assertEqual(self.cli("show", key)["scope"], "shared")
        self.cli("update", key, payload={"scope": "local"})
        self.assertEqual(json.loads(shared.read_text())["entries"], [])
        self.assertEqual(self.cli("show", key)["fix"], record["fix"])

    def test_legacy_reader_rewriting_only_daily_and_entries_keeps_shared_rollback(self):
        key = tracker.run({**self.request, "scope": "shared"})["selected"]
        self.cli("trial", key, "--removed", payload={"note": "Test on restart"})
        path = tracker.STATE / "registry.json"
        local = json.loads(path.read_text())
        path.write_text(json.dumps({k: local[k] for k in ("daily", "entries")}))
        record = self.cli("show", key)
        self.assertEqual(record["fix"]["rollback"], self.request["rollback"])
        self.assertEqual(record["trial"]["note"], "Test on restart")

    def test_upgrade_preserves_legacy_overlay_and_backs_it_up_once(self):
        key = tracker.run(self.request)["selected"]
        path = tracker.STATE / "registry.json"
        entry = json.loads(path.read_text())["entries"][0]
        portable = {k: entry.pop(k) for k in ("id", "title", "notes", "links", "roles", "research", "packages")}
        legacy = {"daily": False, "entries": [], "overlays": {key: {"title": portable["title"], **entry}}}
        path.write_text(json.dumps(legacy))
        (tracker.STATE / "shared.json").write_text(json.dumps({"entries": [portable]}))
        self.assertEqual(self.cli("show", key)["fix"], entry["fix"])
        self.assertEqual(self.cli("show", key)["research"], portable["research"])
        self.assertEqual([json.loads(p.read_text()) for p in tracker.STATE.glob("registry-before-migration-*.json")],
                         [legacy])
        self.assertFalse(json.loads(path.read_text())["daily"])

    def test_reappearing_investigation_preserves_detached_edits_privately(self):
        key = tracker.run({**self.request, "scope": "shared"})["selected"]
        shared = tracker.STATE / "shared.json"
        original = shared.read_bytes()
        shared.unlink()
        self.cli("update", key, payload={"notes": "Local diagnosis", "title": "New title"})
        shared.write_bytes(original)
        entry = self.cli("show", key)
        self.assertEqual(entry["scope"], "shared")
        self.assertEqual(entry["fix"]["rollback"], self.request["rollback"])
        self.assertEqual(entry["history"][-1]["investigation"]["notes"], "Local diagnosis")
        self.assertEqual(len(self.cli("list")), 1)
        self.assertEqual(shared.read_bytes(), original)

    def test_sync_during_interrupted_transfer_preserves_remote_and_archives_journal(self):
        key = tracker.run(self.request)["selected"]
        write = tracker.write_json

        def interrupt(path, data):
            if path.name == "registry.json":
                raise OSError("interrupted")
            write(path, data)

        with patch("tracker.write_json", side_effect=interrupt), self.assertRaises(OSError):
            self.cli("update", key, payload={"scope": "shared"})
        shared = tracker.STATE / "shared.json"
        remote = json.loads(shared.read_text())
        remote["entries"][0]["notes"] = "Remote update"
        shared.write_text(json.dumps(remote))
        self.assertEqual(self.cli("show", key)["notes"], "Remote update")
        self.assertEqual(self.cli("show", key)["fix"]["rollback"], self.request["rollback"])
        self.assertFalse((tracker.STATE / ".transfer").exists())
        self.assertEqual(len(list(tracker.STATE.glob(".transfer-conflict-*"))), 1)
        self.assertEqual(json.loads(shared.read_text()), remote)

    def test_combined_capacity_does_not_block_updates_or_resolution(self):
        key = tracker.run(self.request)["selected"]
        with tracker.registry() as data:
            data["entries"].extend(dict(data["entries"][0], id=f"{i:032x}", scope="shared") for i in range(100))
        self.cli("update", key, payload={"notes": "Reviewed"})
        self.cli("resolve", key, "--verified", payload={"verification": "Rebooted"})
        self.assertEqual(self.cli("show", key)["stage"], "resolved")
        with self.assertRaisesRegex(tracker.Problem, "limit"):
            self.cli("add", payload={"title": "Another problem"})

    def test_shared_fix_uses_only_this_computers_declared_provider_states(self):
        tool = "pkgbuild:org/tool"
        pkg = "pkgbuild:org/hook"
        refs = [tool, pkg, "pkgbuild:org/laptop-only"]
        key = tracker.run({**self.request, "scope": "shared", "persistence": [
            *({"resource": r} for r in refs), {"resource": "dotfiles:~/private"},
            {"resource": "other:private/repo"}]})["selected"]
        portable = (tracker.STATE / "shared.json").read_bytes()
        self.assertNotIn(b"private", portable)
        configs = {"desktop": {"bootstrap": {"packages": {tool: "latest", pkg: "latest"}}}}
        with tempfile.TemporaryDirectory() as desktop, patch.object(tracker, "STATE", Path(desktop)), \
                patch("evidence.configs", return_value=configs), patch("evidence.output") as output:
            incoming = tracker.STATE / "shared.json"
            incoming.write_bytes(portable)
            self.assertEqual(self.cli("show", key)["deployment"], "unknown")
            for state, expected in [("missing", "bootstrap"), ("outdated", "bootstrap"),
                                    ("installed", "installed"), ("error", "unknown")]:
                output.return_value = json.dumps({
                    "pkgbuild": {"available": True, "packages": [
                        {"package": "org/tool", "desired_state": "present", "state": "installed"},
                        {"package": "org/hook", "desired_state": "present", "state": state}]}})
                self.cli("check")
                entry = self.cli("show", key)
                self.assertEqual(entry["deployment"], expected)
                if expected == "bootstrap":
                    self.assertEqual(tracker.run({"action": "snapshot"})["status"][key], "bootstrap")
                self.assertEqual([item["resource"] for item in entry["managed"]], [tool, pkg])
                self.assertNotIn("resolution", entry)
                self.assertEqual(entry["fix"]["targets"], [])
            output.return_value = ""
            self.cli("check")
            self.assertEqual(self.cli("show", key)["deployment"], "unknown")
            configs["desktop"] = {}
            self.cli("check")
            self.assertEqual(self.cli("show", key)["deployment"], "notApplicable")
            self.assertEqual(incoming.read_bytes(), portable)

    def test_shared_fix_cannot_inject_local_paths_or_arbitrary_providers(self):
        tracker.run({**self.request, "scope": "shared"})
        path = tracker.STATE / "shared.json"
        records = json.loads(path.read_text())
        for resource in ("dotfiles:~/private", "pkgbuild:/etc/config", "pkgbuild:org/..", "other:org/tool"):
            records["entries"][0]["sharedFix"] = [resource]
            path.write_text(json.dumps(records))
            with self.assertRaisesRegex(tracker.Problem, "badShared"):
                self.cli("list")

    def test_scope_change_recovers_interruption_and_rejects_stale_edits(self):
        local = self.cli("add", payload={"title": "Switch panels"})
        key = local["id"]
        write = tracker.write_json

        def interrupt(path, data):
            if path.name == "registry.json":
                raise OSError("interrupted")
            write(path, data)

        with patch("tracker.write_json", side_effect=interrupt), self.assertRaises(OSError):
            self.cli("update", key, payload={"scope": "shared"})
        self.assertEqual(self.cli("show", key)["scope"], "shared")
        with self.assertRaisesRegex(tracker.Problem, "stale"):
            tracker.run({"action": "delete", "id": key, "expected": local})
        tracker.run({"action": "delete", "id": key})
        tracker.run({"action": "undo"})
        self.assertEqual(self.cli("show", key)["scope"], "shared")

    def test_legacy_ownership_follows_resources_across_config_moves(self):
        key = tracker.run(self.request)["selected"]
        path = tracker.STATE / "registry.json"
        legacy = json.loads(path.read_text())
        resource = "pkgbuild:org/tool"
        legacy["entries"][0]["persistence"] = [{"profile": "old", "resource": resource}]
        path.write_text(json.dumps(legacy))
        configs = {"other": {}, "new": {"bootstrap": {"packages": {resource: "latest"}}}}
        with patch("evidence.configs", return_value=configs):
            self.cli("check")
            self.assertEqual(self.cli("show", key)["managed"], [{"resource": resource, "state": "declared"}])
            self.assertNotIn("profile", path.read_text())
            del configs["new"]
            self.cli("check")
            self.assertEqual(self.cli("show", key)["managed"][0]["state"], "absent")

    def test_local_activity_drafts_snooze_and_undo_do_not_leak_into_registry(self):
        key = self.cli("add", payload={"title": "Suspend"})["id"]
        registry = tracker.STATE / "registry.json"
        before = registry.read_bytes()
        tracker.run({"action": "draft", "id": key, "values": {"notes": "unfinished"}})
        self.cli("report", key, payload={"state": "waiting", "note": "test dock"})
        with patch("tracker.time.time", return_value=100):
            data = tracker.run({"action": "snooze", "id": key, "seconds": 86400})["data"]
        self.assertEqual(registry.read_bytes(), before)
        data["entries"][0]["changes"] = [{"state": "MERGED"}]
        self.assertEqual(tracker.notifications(data, [key], 101)["updated"], [])
        self.assertEqual(tracker.notifications(data, [], 86501)["updated"], [key])
        self.assertEqual(tracker.notifications(data, [], 86502)["updated"], [])
        tracker.run({"action": "delete", "id": key})
        self.assertNotIn("Suspend", registry.read_text())
        tracker.run({"action": "undo"})
        self.assertEqual(self.cli("show", key)["title"], "Suspend")

    def test_apply_cannot_finish_without_checked_persistence(self):
        key = tracker.run(self.request)["selected"]
        tracker.run({"action": "report", "id": key, "state": "running", "task": "implement"})
        self.cli("report", key, payload={"state": "waiting", "note": "Need approval"})
        self.cli("report", key, payload={"state": "running", "note": "Installing"})
        done = {"state": "done", "note": "Applied"}

        def finish():
            return self.cli("report", key, payload=done)["activity"]["state"]

        self.assertEqual(finish(), "waiting")
        item = {"resource": "pkgbuild:org/tool", "package": "tool"}
        self.cli("update", key, payload={"persistence": [item]})
        self.assertEqual(finish(), "waiting")
        with patch("evidence.configs", return_value={"laptop": {"bootstrap": {"packages": {item["resource"]: "latest"}}}}):
            self.versions.return_value = {}
            self.cli("check")
            self.assertEqual(finish(), "waiting")
            self.versions.return_value = {"tool": "1.0-2"}
            self.cli("check")
            with patch("evidence.providers", return_value=[]) as owners:
                self.assertEqual(finish(), "waiting")
                owners.return_value = [item]
                self.assertEqual(finish(), "done")

    def test_local_only_exception_is_explicit_and_does_not_affect_reviews(self):
        key = tracker.run(self.request)["selected"]
        done = {"state": "done", "note": "Reviewed"}
        self.assertEqual(self.cli("report", key, payload=done)["activity"]["state"], "done")
        tracker.run({"action": "report", "id": key, "state": "running", "task": "implement"})
        result = self.cli("report", key, payload={**done, "localOnlyReason": "User approved a one-day test"})
        self.assertEqual(result["activity"]["state"], "done")
        self.assertEqual(self.cli("show", key)["localOnlyReason"], "User approved a one-day test")
        self.cli("update", key, payload={"persistence": [{"resource": "dotfiles:~/test"}]})
        self.assertNotIn("localOnlyReason", self.cli("show", key))

    def test_persist_task_rechecks_declarations_and_rejects_concurrent_edits(self):
        item = {"resource": "dotfiles:~/test"}
        key = tracker.run({**self.request, "persistence": [item]})["selected"]
        done = {"task": "persist", "state": "done", "note": "Tracked"}
        configs = {"laptop": {"dotfiles": {"~/test": {}}}}
        with patch("evidence.configs", return_value=configs):
            self.cli("check")
        with patch("evidence.configs", return_value={"laptop": {}}):
            self.assertEqual(self.cli("report", key, payload=done)["activity"]["state"], "waiting")

        def concurrent_edit():
            self.cli("update", key, payload={"notes": "New information"})
            return configs

        with patch("evidence.configs", side_effect=concurrent_edit), self.assertRaisesRegex(tracker.Problem, "stale"):
            self.cli("report", key, payload=done)
        with patch("evidence.configs", return_value=configs):
            self.assertEqual(self.cli("report", key, payload=done)["activity"]["state"], "done")

    def test_duplicate_guard_and_shared_targets(self):
        key = tracker.run(self.request)["selected"]
        with self.assertRaisesRegex(tracker.Problem, "duplicate"):
            self.cli("add", payload={"title": "Another title", "links": ["Org/Tool#42"]})
        tracker.run({**self.request, "title": "Another fix", "links": "", "roles": {}})
        entry = self.cli("show", key)
        self.assertEqual(entry["conflicts"], ["Another fix"])
        self.assertEqual(entry["status"], "conflict")

    def test_summary_is_opt_in_excludes_private_data_and_cannot_overwrite_newer_report(self):
        key = tracker.run(self.request)["selected"]
        self.fetch.return_value["org/tool#42"].update(public=True, title="Public title")
        self.cli("check")
        with patch.object(brief, "summarize") as model:
            brief.run(key, automatic=True)
            model.assert_not_called()
            def answer(context):
                self.assertNotIn(self.request["notes"], context)
                self.assertNotIn("Override", context)
                self.assertIn("Public title", context)
                self.cli("report", key, payload={"state": "waiting", "note": "newer"})
                return "obsolete"
            model.side_effect = answer
            brief.run(key)
        self.assertEqual(self.cli("show", key)["activity"]["note"], "newer")
        self.fetch.return_value["org/tool#42"]["public"] = False
        self.cli("check")
        with self.assertRaisesRegex(tracker.Problem, "noPublic"):
            brief.run(key)

    def test_track_commit_ignores_unrelated_edits_and_notifies_once_on_drift(self):
        repo = tracker.STATE / "config"
        repo.mkdir()

        def git(*args):
            return subprocess.check_output(["git", "-C", repo, "-c", "user.name=Test",
                                            "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                                            "-c", "core.hooksPath=/dev/null", *args], text=True).strip()

        git("init", "-q")
        target = repo / "sleep.conf"
        target.write_text("top\nbottom\n")
        git("add", ".")
        git("commit", "-qm", "before")
        target.write_text("top\n[Sleep]\nDelay=10\nbottom\n")
        git("commit", "-qam", "workaround")
        rev = git("rev-parse", "HEAD")
        key = self.cli("add", payload={"title": "Suspend delay"})["id"]
        self.cli("research", key, payload={"outcome": "none", "summary": "No reports in upstream repo"})
        args = ("fix", key, "--commit", str(repo), rev)
        payload = {"change": "delay", "verify": "suspend", "rollback": "remove delay"}
        target.write_text("unrelated update\n" + target.read_text())
        entry = self.cli(*args, payload=payload)
        self.assertEqual(entry["drift"], {str(target): "unchanged"})
        self.assertNotIn("Delay=10", (tracker.STATE / "registry.json").read_text())
        self.assertEqual(self.cli("check")["changes"], 0)
        target.write_text("top\nbottom\n")
        with self.assertRaises(tracker.Problem):
            self.cli(*args, payload=payload)
        result = tracker.run({"action": "check"})
        self.assertEqual(result["updated"], [key])
        self.assertEqual(result["status"][key], "modified")
        self.assertEqual(self.cli("check")["changes"], 0)
        self.assertNotIn("lastDrift", (tracker.STATE / "registry.json").read_text())
        target.unlink()
        self.assertEqual(self.cli("show", key)["drift"][str(target)], "missing")
        self.assertEqual(self.cli("check")["changes"], 1)

    def test_related_pr_is_opt_in_and_closed_unmerged_is_not_a_fix(self):
        key = tracker.run(self.request)["selected"]
        item = {"id": "I_1", "__typename": "Issue", "state": "OPEN", "viewerSubscription": "UNSUBSCRIBED",
                "closedByPullRequestsReferences": {"nodes": [
                    {"number": 9, "repository": {"nameWithOwner": "org/other"}},
                    {"number": 12, "repository": {"nameWithOwner": "not/a/repo"}}]}}
        with patch.object(tracker, "graphql", return_value={"r0": {"item": item}}):
            self.fetch.side_effect = self.original_fetch
            data = tracker.run({"action": "check"})["data"]
        self.assertEqual(data["threads"]["org/tool#42"]["related"], ["org/other#9"])
        self.assertEqual(data["entries"][0]["links"], ["org/tool#42"])
        tracker.run({"action": "link", "id": key, "ref": "org/other#9"})
        self.fetch.side_effect = None
        self.fetch.return_value["org/other#9"] = {"kind": "PullRequest", "state": "CLOSED"}
        self.cli("check")
        self.assertEqual(self.cli("review")[0]["signals"], [])

    def test_migrates_combined_registry_without_losing_notifications_or_history(self):
        legacy = self.save_and_check()["data"]
        record = legacy["entries"][0]
        record["history"] = [{"stage": "resolved", "fix": record["fix"]}]
        record["changes"] = [{"subject": "org/tool#42", "state": "MERGED", "at": 42}]
        legacy["threads"]["org/tool#42"]["subscription"] = "SUBSCRIBED"
        legacy["daily"] = False
        path = tracker.STATE / "registry.json"
        path.write_text(json.dumps(legacy))
        self.assertEqual(tracker.run({"action": "snapshot"})["data"], legacy)
        durable = json.loads(path.read_text())
        self.assertEqual(set(durable), {"entries", "daily"})
        self.assertNotIn("changes", durable["entries"][0])
        self.assertNotIn("ready", durable["entries"][0])
        self.assertEqual(durable["entries"][0]["history"], record["history"])
        self.assertEqual(tracker.run({"action": "load"})["data"], legacy)
        cache = tracker.STATE / "cache.json"
        self.assertNotIn(self.request["rollback"], cache.read_text())
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_status_changes_and_acknowledgements_never_rewrite_registry(self):
        key = self.save_and_check()["selected"]
        path = tracker.STATE / "registry.json"
        before = path.stat()
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        self.versions.return_value = {"tool": "1.0-11"}
        self.assertEqual(self.cli("check")["changes"], 2)
        self.assertEqual(len(self.cli("show", key)["changes"]), 2)
        tracker.run({"action": "read", "id": key})
        self.assertEqual(self.cli("show", key)["changes"], [])
        self.assertEqual(self.cli("check")["changes"], 0)
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(path.stat().st_ino, before.st_ino)

    def test_registry_alone_restores_fixes_and_respects_disabled_polling(self):
        key = tracker.run(self.request)["selected"]
        tracker.run({"action": "daily", "enabled": False})
        self.fetch.reset_mock()
        cache = tracker.STATE / "cache.json"
        cache.unlink()
        data = tracker.run({"action": "load"})["data"]
        self.fetch.assert_not_called()
        self.assertEqual(data["threads"], {})
        self.assertEqual(data["entries"][0]["ready"], [])
        self.assertEqual(data["entries"][0]["fix"]["rollback"], self.request["rollback"])
        cache.write_text("invalid json")
        self.cli("check")
        self.assertEqual(self.cli("show", key)["threads"]["org/tool#42"]["state"], "OPEN")
        self.assertFalse(tracker.run({"action": "snapshot"})["data"]["daily"])

    def test_restored_records_do_not_inherit_stale_removal_signals(self):
        self.versions.return_value = {"tool": "1.0-11"}
        key = self.save_and_check()["selected"]
        self.assertEqual(self.cli("review")[0]["signals"], ["tool>=1.0-10"])
        path = tracker.STATE / "registry.json"
        restored = json.loads(path.read_text())
        restored["entries"][0]["packages"]["tool"] = "2.0"
        path.write_text(json.dumps(restored))
        self.assertEqual(self.cli("review")[0]["signals"], [])
        restored["entries"][0]["stage"] = "resolved"
        path.write_text(json.dumps(restored))
        self.assertEqual(self.cli("show", key)["changes"], [])

    def test_agent_registration_review_and_verified_resolution(self):
        target = tracker.STATE / "override.conf"
        target.write_text("changed")
        entry = self.cli("add", payload={"title": "Wake", "links": ["org/tool#42"], "packages": {"tool": "1.0-10"}})
        key = entry["id"]
        self.assertEqual(self.cli("list", "--active"), [])
        self.cli("research", key, payload={"outcome": "matched", "summary": "Confirmed vendor PR",
                                         "roles": {"org/tool#42": "upstream"}})
        fix = dict(change="override", targets=[str(target), "tool.service"], rollback="restore",
                   verify="wake test", original="backup path")
        self.cli("fix", key, "--hash", str(target), payload=fix)
        self.cli("update", key, payload={"notes": "reproduced"})
        self.fetch.assert_not_called()
        self.assertEqual(self.cli("list", "--active")[0]["id"], key)
        self.assertEqual(self.cli("review")[0]["drift"][str(target)], "unchanged")
        target.write_text("unrelated edit")
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        self.versions.return_value = {"tool": "1.0-11"}
        self.cli("check")
        review = self.cli("review")[0]
        self.assertEqual(review["signals"], ["org/tool#42", "tool>=1.0-10"])
        self.assertEqual(review["drift"][str(target)], "modified")
        self.assertEqual(review["fix"]["original"], "backup path")
        self.assertEqual(review["stage"], "active")
        self.cli("resolve", key, "--verified", payload={"verification": "woke twice"})
        resolved = self.cli("show", key)
        self.assertEqual(resolved["resolution"]["verification"], "woke twice")
        self.assertGreaterEqual(resolved["resolution"]["at"], resolved["fix"]["appliedAt"])
        self.assertEqual(resolved["fix"], review["fix"])
        self.assertEqual(self.cli("review"), [])
        self.assertEqual(target.read_text(), "unrelated edit")

    def test_invalid_agent_patch_and_stale_panel_save_cannot_overwrite_changes(self):
        original = tracker.run(self.request)["data"]["entries"][0]
        key = original["id"]
        with self.assertRaises(tracker.Problem):
            self.cli("fix", key, "--hash", "/unrelated", payload={
                "change": "new", "targets": ["tool.service"], "rollback": "undo", "verify": "test"})
        with self.assertRaises(tracker.Problem):
            self.cli("update", key, payload={"stage": "resolved"})
        with self.assertRaises(tracker.Problem):
            self.cli("resolve", key, "--verified", payload={"verification": ""})
        self.assertEqual(self.cli("show", key)["fix"], original["fix"])
        self.cli("update", key, payload={"notes": "new findings"})
        with self.assertRaisesRegex(tracker.Problem, "stale"):
            tracker.run({**self.request, "id": key, "expected": original})
        snapshot = tracker.run({"action": "snapshot"})
        self.assertEqual(snapshot["data"]["entries"][0]["notes"], "new findings")

    def test_legacy_record_survives_agent_update_without_inventing_a_date(self):
        record = tracker.run(self.request)["data"]["entries"][0]
        with tracker.registry() as data:
            del data["entries"][0]["fix"]["appliedAt"]
        updated = self.cli("update", record["id"], payload={"packages": {"tool": "2.0"}})
        self.assertNotIn("appliedAt", updated["fix"])
        self.assertEqual(updated["fix"]["rollback"], self.request["rollback"])
        self.assertEqual(updated["links"], ["org/tool#42"])

    def test_handoff_and_rollback_are_local_and_survive_resolution(self):
        result = self.save_and_check()
        entry = result["data"]["entries"][0]
        self.fetch.assert_called_once_with(["org/tool#42"])
        self.assertEqual(entry["links"], ["org/tool#42"])
        handoff = tracker.handoff(result["data"], entry)
        for part in ("https://github.com/org/tool/pull/42", "tool.service", self.request["rollback"],
                     self.request["verify"], "1.0-10"):
            self.assertIn(part, handoff)
        self.fetch.reset_mock()
        resolved = tracker.run({"action": "resolve", "id": entry["id"], "verification": "woke twice", "removed": True})
        self.assertEqual(resolved["data"]["entries"][0]["fix"], entry["fix"])
        self.fetch.assert_not_called()

    def test_resolving_needs_evidence_and_confirmed_removal(self):
        key = tracker.run(self.request)["selected"]
        resolve = {"action": "resolve", "id": key, "verification": "woke twice", "removed": True}
        for bad in ({**self.request, "id": key, "stage": "resolved"}, {**self.request, "stage": "resolved"},
                    {**self.request, "id": key, "stage": "investigating", "change": "", "targets": "",
                     "rollback": "", "verify": ""},
                    {**resolve, "verification": " "}, {**resolve, "removed": False}):
            with self.assertRaisesRegex(tracker.Problem, "unverified"):
                tracker.run(bad)
        entry = tracker.run(resolve)["data"]["entries"][0]
        self.assertEqual(entry["resolution"]["verification"], "woke twice")
        reopened = tracker.run({"action": "reopen", "id": key})["data"]["entries"][0]
        self.assertEqual(reopened["stage"], "investigating")
        self.assertEqual(reopened["history"][0]["fix"], entry["fix"])
        self.assertEqual(reopened["history"][0]["resolution"], entry["resolution"])

    def test_delete_refuses_active_fixes_and_stale_views(self):
        entry = tracker.run(self.request)["data"]["entries"][0]
        delete = {"action": "delete", "id": entry["id"]}
        with self.assertRaisesRegex(tracker.Problem, "deleteActive"):
            tracker.run(delete)
        tracker.run({"action": "resolve", "id": entry["id"], "verification": "ok", "removed": True})
        with self.assertRaisesRegex(tracker.Problem, "stale"):
            tracker.run({**delete, "expected": entry})
        self.assertEqual(tracker.run(delete)["data"]["entries"], [])

    def test_status_reports_the_most_useful_fact_without_storing_it(self):
        target = tracker.STATE / "override.conf"
        target.write_text("changed")
        entry = self.save_and_check()
        key = entry["selected"]
        self.assertEqual(entry["status"], {key: "waiting"})
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        self.assertEqual(tracker.run({"action": "check"})["status"][key], "merged")
        self.versions.return_value = {"tool": "1.0-11"}
        self.assertEqual(tracker.run({"action": "check"})["status"][key], "ready")
        self.cli("fix", key, "--hash", str(target), payload={
            "change": "new", "targets": [str(target)], "rollback": "undo", "verify": "test"})
        target.write_text("edited")
        self.assertEqual(tracker.run({"action": "snapshot"})["status"][key], "modified")
        self.assertNotIn("status", json.loads((tracker.STATE / "registry.json").read_text())["entries"][0])

    def test_thread_titles_are_cleaned_and_bounded(self):
        self.assertEqual(tracker.plain("Wake\n\u202efails \x1b[31m"), "Wake fails [31m")
        self.assertEqual(len(tracker.plain("a" * 999)), 256)
        self.assertEqual(tracker.plain(None), "")
        self.assertEqual(tracker.timestamp("nope"), 0)

    def test_merge_and_fixed_version_are_independent_and_not_repeated(self):
        self.assertEqual(self.save_and_check()["changes"], 0)
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        merged = tracker.run({"action": "check"})
        self.assertEqual(merged["changes"], 1)
        self.assertFalse(merged["data"]["entries"][0]["ready"])
        self.versions.return_value = {"tool": "1.0-11"}
        checked = tracker.run({"action": "check"})
        self.assertEqual(checked["changes"], 1)
        self.assertEqual([c["state"] for c in checked["data"]["entries"][0]["changes"]],
                         ["installed", "MERGED"])
        self.assertEqual(tracker.run({"action": "check"})["changes"], 0)

    def test_github_outage_keeps_the_last_good_state_and_daily_can_pause(self):
        self.save_and_check()
        self.fetch.side_effect = tracker.Problem("githubError")
        data = tracker.run({"action": "check"})["data"]
        self.assertEqual(data["threads"]["org/tool#42"]["state"], "OPEN")
        self.assertEqual(data["failed"], ["org/tool#42"])
        tracker.run({"action": "daily", "enabled": False})
        self.fetch.reset_mock()
        with patch("tracker.time.time", return_value=data["lastAttempt"] + 90000):
            tracker.run({"action": "load"})
        self.fetch.assert_not_called()

    def test_background_load_checks_once_when_due_and_preserves_the_fix(self):
        data = self.save_and_check()["data"]
        self.fetch.reset_mock()
        with patch("tracker.time.time", return_value=data["lastAttempt"] + 86399):
            self.assertEqual(tracker.run({"action": "load"})["data"], data)
        self.fetch.assert_not_called()
        self.fetch.return_value["org/tool#42"]["state"] = "MERGED"
        with patch("tracker.time.time", return_value=data["lastAttempt"] + 86400):
            result = tracker.run({"action": "load"})
            self.assertEqual(result["changes"], 1)
            self.assertEqual(result["data"]["entries"][0]["fix"], data["entries"][0]["fix"])
            self.assertEqual(tracker.run({"action": "load"})["changes"], 0)
        self.fetch.assert_called_once_with(["org/tool#42"])

    def test_subscription_requires_confirmation_from_github(self):
        key = tracker.run(self.request)["selected"]
        with patch.object(tracker, "graphql", return_value={}) as mutation:
            request = dict(action="subscribe", id=key, enabled=True)
            with self.assertRaisesRegex(tracker.Problem, "subscriptionError"):
                tracker.run(request)
            mutation.return_value = {"s0": {"subscribable": {"viewerSubscription": "SUBSCRIBED"}}}
            data = tracker.run(request)["data"]
            self.assertEqual(data["threads"]["org/tool#42"]["subscription"], "SUBSCRIBED")
            self.assertNotIn("Override", json.dumps(mutation.call_args.args))

    def test_no_markup_in_shared_text_and_no_dynamic_notification_or_tooltip(self):
        base = Path(__file__).parent
        panel = (base / "Registry.qml").read_text()
        self.assertIn("textFormat: Text.PlainText", panel)
        # Tooltips may render markup, so they only ever come from the catalog.
        tooltips = re.findall(r"tooltipText: *(.*)", panel)
        self.assertTrue(tooltips)
        for value in tooltips:
            self.assertTrue(value.startswith("strings.t(") and ".arg(" not in value, value)
        catalog = json.loads((base / "i18n/en.json").read_text())
        for text in catalog.values():
            self.assertNotIn("<", json.dumps(text))
        used = set(re.findall(r'strings\.tn?\("([^"]+)"[,)]', panel + (base / "Service.qml").read_text()))
        self.assertEqual(used - catalog.keys(), set())
        for invalid in ("https://other.org/org/tool/issues/42", "<img>", "org/tool#42;echo"):
            with self.assertRaises(tracker.Problem):
                tracker.run({**self.request, "links": invalid})
        with self.assertRaisesRegex(tracker.Problem, "incompleteFix"):
            tracker.run({**self.request, "rollback": ""})
        self.fetch.assert_not_called()
