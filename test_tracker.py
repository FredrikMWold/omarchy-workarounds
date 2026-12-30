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
import launcher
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
        legacy = launcher.TEMPLATE.read_bytes().split(b"TryExec=")[0]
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
        self.request = dict(action="save", title="<img src='bad'>", notes="Testing",
                            stage="active", change="Override", targets="/etc/tool.conf\ntool.service",
                            rollback="Remove only the override", verify="Check after restart",
                            links="https://github.com/Org/tool/pull/42#comment org/tool#42",
                            packages="tool>=1.0-10")

    def cli(self, *args, payload=None):
        return agent.execute(agent.parser().parse_args(args), io.StringIO(json.dumps(payload)))

    def save_and_check(self):
        key = tracker.run(self.request)["selected"]
        return {**tracker.run({"action": "check"}), "selected": key}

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

    def test_track_commit_ignores_unrelated_edits_and_notifies_once_on_drift(self):
        repo = tracker.STATE / "plugin"
        repo.mkdir()

        def git(*args):
            return subprocess.check_output(["git", "-C", repo, "-c", "user.name=Test",
                                            "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                                            "-c", "core.hooksPath=/dev/null", *args], text=True).strip()

        git("init", "-q")
        panel = repo / "Panel.qml"
        panel.write_text("top\nbottom\n")
        git("add", ".")
        git("commit", "-qm", "before")
        panel.write_text("top\nmask: Region {\n  width: 10\n}\nbottom\n")
        git("commit", "-qam", "workaround")
        rev = git("rev-parse", "HEAD")
        key = self.cli("add", payload={"title": "Double click"})["id"]
        args = ("fix", key, "--commit", str(repo), rev)
        payload = {"change": "mask", "verify": "click", "rollback": "remove mask"}
        panel.write_text("unrelated update\n" + panel.read_text())
        entry = self.cli(*args, payload=payload)
        self.assertEqual(entry["drift"], {str(panel): "unchanged"})
        self.assertNotIn("mask: Region", (tracker.STATE / "registry.json").read_text())
        self.assertEqual(self.cli("check")["changes"], 0)
        panel.write_text("top\nbottom\n")
        with self.assertRaises(tracker.Problem):
            self.cli(*args, payload=payload)
        result = tracker.run({"action": "check"})
        self.assertEqual(result["updated"], [key])
        self.assertEqual(result["status"][key], "modified")
        self.assertEqual(self.cli("check")["changes"], 0)
        self.assertNotIn("lastDrift", (tracker.STATE / "registry.json").read_text())
        panel.unlink()
        self.assertEqual(self.cli("show", key)["drift"][str(panel)], "missing")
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
