import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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


class TrackerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(tracker, "STATE", Path(temp.name)))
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

    def test_handoff_and_rollback_are_local_and_survive_resolution(self):
        result = tracker.run(self.request)
        entry = result["data"]["entries"][0]
        self.fetch.assert_called_once_with(["org/tool#42"])
        self.assertEqual(entry["links"], ["org/tool#42"])
        handoff = tracker.handoff(result["data"], entry)
        for part in ("https://github.com/org/tool/pull/42", "tool.service", self.request["rollback"],
                     self.request["verify"], "1.0-10"):
            self.assertIn(part, handoff)
        self.fetch.reset_mock()
        resolved = tracker.run({**self.request, "id": entry["id"], "stage": "resolved"})
        self.assertEqual(resolved["data"]["entries"][0]["fix"], entry["fix"])
        self.fetch.assert_not_called()

    def test_merge_and_fixed_version_are_independent_and_not_repeated(self):
        self.assertEqual(tracker.run(self.request)["changes"], 0)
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
        tracker.run(self.request)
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
        data = tracker.run(self.request)["data"]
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
        self.assertNotIn("tooltipText:", panel)
        catalog = json.loads((base / "i18n/en.json").read_text())
        for name in ("notification", "updates", "title"):
            self.assertNotIn("<", catalog[name])
            self.assertNotIn("%", catalog[name])
        for invalid in ("https://other.org/org/tool/issues/42", "<img>", "org/tool#42;echo"):
            with self.assertRaises(tracker.Problem):
                tracker.run({**self.request, "links": invalid})
        with self.assertRaisesRegex(tracker.Problem, "incompleteFix"):
            tracker.run({**self.request, "rollback": ""})
        self.fetch.assert_not_called()
