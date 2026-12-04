import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

TEMP = tempfile.mkdtemp(prefix="hearth-test-")
os.environ["HEARTH_ROOT"] = TEMP

from hearth import core, paths, policy, store  # noqa: E402

NOON = 1767614400
ROOT_UID = 0
USER_UID = 1000


class FakeNotifier:
    def __init__(self):
        self.asked = []
        self.sent = []

    def ask(self, sender, title, description, ref):
        self.asked.append((title, description, ref))
        return {"exit": 0, "out": "{}"}

    def send(self, sender, title, description, severity="info", fingerprint=None):
        self.sent.append((title, severity, fingerprint))
        return {"exit": 0, "out": "{}"}


class FakeRun:
    def __init__(self, code=0):
        self.code = code
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)

        class Result:
            returncode = self.code
            stdout = "ok"
            stderr = ""

        return Result()


class CoreTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)
        self.launched = []
        self.notifier = FakeNotifier()
        self.runner = FakeRun()
        self.now = NOON
        self.engine = core.Core(
            {"device": "test-box", "primary_user": "nobody"},
            policy.DEFAULT_POLICY,
            notifier=self.notifier,
            launch=self.launched.append,
            clock=lambda: self.now,
            run=self.runner,
            busy=lambda: False,
        )

    def ask(self, operation, uid=USER_UID, **fields):
        return self.engine.handle(dict(op=operation, **fields), uid)

    def test_auto_action_launches_and_notifies_after_running(self):
        reply = self.ask("request", action="diag.disk")
        self.assertTrue(reply["ok"])
        self.assertEqual(self.launched, [reply["id"]])
        self.engine.run_request(reply["id"])
        self.assertEqual(store.load(reply["id"])["state"], "done")
        self.assertEqual(self.notifier.sent[0][1], "transactional")

    def test_unvetted_request_waits_and_asks_aaron(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"}, via="hermes")
        self.assertEqual(reply["state"], "pending")
        self.assertEqual(self.launched, [])
        self.assertEqual(self.notifier.asked[0][2], "hearth:test-box:" + reply["id"])
        self.assertEqual(reply["who"], "hermes")

    def test_user_can_self_approve_an_ordinary_request(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        approved = self.ask("approve", id=reply["id"])
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(self.launched, [reply["id"]])

    def test_user_cannot_approve_a_custom_command(self):
        reply = self.ask("request", action="run", args={"command": "id"}, via="hermes")
        refused = self.ask("approve", id=reply["id"])
        self.assertFalse(refused["ok"])
        self.assertEqual(store.load(reply["id"])["state"], "pending")
        self.assertEqual(self.launched, [])

    def test_grant_needs_root_and_lets_aaron_approve_anything(self):
        reply = self.ask("request", action="run", args={"command": "id"})
        self.assertFalse(self.ask("grant", id=reply["id"])["ok"])
        granted = self.ask("grant", uid=ROOT_UID, id=reply["id"])
        self.assertEqual(granted["state"], "approved")

    def test_a_request_cannot_be_approved_twice(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.ask("approve", id=reply["id"])
        self.assertFalse(self.ask("approve", id=reply["id"])["ok"])
        self.assertEqual(len(self.launched), 1)

    def test_deny_ends_the_request(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.assertEqual(self.ask("deny", id=reply["id"])["state"], "denied")
        self.assertFalse(self.ask("approve", id=reply["id"])["ok"])

    def test_pause_blocks_requests_and_approvals_then_resume_restores(self):
        pending = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.ask("pause", seconds=3600)
        self.assertTrue(self.ask("request", action="diag.disk")["paused"])
        self.assertTrue(self.ask("grant", uid=ROOT_UID, id=pending["id"])["paused"])
        self.ask("resume")
        self.assertTrue(self.ask("request", action="diag.disk")["ok"])

    def test_pause_expires_by_itself(self):
        self.ask("pause", seconds=600)
        self.now += 601
        self.assertTrue(self.ask("request", action="diag.disk")["ok"])

    def test_old_pending_requests_expire(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.now += core.EXPIRE_SECONDS + 1
        self.ask("ping")
        self.assertEqual(store.load(reply["id"])["state"], "expired")

    def test_bad_requests_are_refused_without_a_record(self):
        self.assertFalse(self.ask("request", action="format.disk")["ok"])
        self.assertFalse(self.ask("request", action="install.flatpak", args={"app": "--user"})["ok"])
        self.assertEqual(store.all_requests(), [])

    def test_failed_run_is_recorded_as_failed(self):
        self.runner.code = 3
        reply = self.ask("request", action="update.flatpak")
        self.engine.run_request(reply["id"])
        self.assertEqual(store.load(reply["id"])["state"], "failed")

    def test_restart_is_put_off_when_busy(self):
        self.engine.busy = lambda: True
        self.now = NOON
        reply = self.ask("request", action="system.restart")
        self.assertEqual(reply["state"], "pending")
        self.ask("grant", uid=ROOT_UID, id=reply["id"])
        self.engine.run_request(reply["id"])
        self.assertEqual(store.load(reply["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])

    def test_activity_log_is_plain_language(self):
        self.ask("request", action="diag.disk")
        lines = store.tail(paths.ACTIVITY_LOG, 5)
        self.assertIn("check disk space", lines[0])

    def test_status_and_pending_views(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.assertEqual(self.ask("status", id=reply["id"])["what"], "install com.example.Thing")
        self.assertEqual(len(self.ask("pending")["items"]), 1)
        self.assertFalse(self.ask("status", id="../../etc/passwd")["ok"])


class RestartWindowTests(unittest.TestCase):
    def test_in_window_restart_runs_without_asking(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)
        import time
        three = time.mktime(time.struct_time((2026, 12, 4, 3, 0, 0, 0, 0, -1)))
        launched = []
        engine = core.Core({"device": "t"}, policy.DEFAULT_POLICY, notifier=FakeNotifier(),
                           launch=launched.append, clock=lambda: three, run=FakeRun(), busy=lambda: False)
        reply = engine.handle({"op": "request", "action": "system.restart"}, USER_UID)
        self.assertEqual(reply["state"], "approved")
        self.assertEqual(launched, [reply["id"]])


if __name__ == "__main__":
    unittest.main()
