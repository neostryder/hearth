import json
import os
import shutil
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sandbox  # noqa: E402

TEMP = sandbox.TEMP

from hearth import core, health, notify, paths, policy, poller, store  # noqa: E402

NOON = 1767614400


class Notifier:
    def __init__(self, exit_code=0):
        self.exit_code = exit_code
        self.sent = []

    def ask(self, *args, **kwargs):
        return {"exit": 0, "out": ""}

    def send(self, sender, title, description, severity="info", fingerprint=None):
        self.sent.append((title, severity, fingerprint))
        return {"exit": self.exit_code, "out": ""}


class HealthTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(paths.ETC)
        token_path = os.path.join(paths.ETC, "token")
        with open(token_path, "w", encoding="utf-8") as handle:
            handle.write("fixture")
        with open(paths.CRESSET_CONFIG, "w", encoding="utf-8") as handle:
            json.dump({"url": "https://relay.example", "secret_command": ["cat", token_path]}, handle)
        adapter = patch.object(notify, "adapter_present", return_value=True)
        self.adapter = adapter.start()
        self.addCleanup(adapter.stop)
        self.now = NOON
        self.notifier = Notifier()
        self.engine = core.Core({"device": "box"}, policy.DEFAULT_POLICY, notifier=self.notifier,
                                launch=lambda request_id: None, clock=lambda: self.now)

    def poll(self, decisions):
        return poller.poll(self.engine, fetch=lambda: decisions, drain=False)

    def titles(self):
        return [item[0] for item in self.notifier.sent]

    def test_first_poll_sends_a_heartbeat_then_waits_a_day(self):
        self.poll([])
        self.assertEqual(self.titles(), ["box: Hearth is running"])
        self.assertEqual(self.notifier.sent[0][1], "transactional")
        self.now += 3600
        self.poll([])
        self.assertEqual(len(self.notifier.sent), 1)
        self.now += health.HEARTBEAT_EVERY_SECONDS
        self.poll([])
        self.assertEqual(len(self.notifier.sent), 2)

    def test_failed_heartbeat_is_retried_next_poll(self):
        self.notifier.exit_code = 1
        self.poll([])
        self.poll([])
        self.assertEqual(len(self.notifier.sent), 2)

    def test_outage_alert_comes_after_thirty_minutes_once(self):
        self.engine.handle({"op": "request", "action": "install.flatpak",
                            "args": {"app": "com.example.Thing"}}, 0)
        self.poll(None)
        self.now += health.ALERT_AFTER_SECONDS - 60
        self.poll(None)
        self.assertNotIn("box: the notification relay did not answer", self.titles())
        self.now += 120
        self.poll(None)
        self.poll(None)
        self.assertEqual(self.titles().count("box: the notification relay did not answer"), 1)
        self.poll([])
        self.assertIn("box: the notification relay is reachable again", self.titles())

    def test_doctor_reports_levels_and_flags_a_failed_poll(self):
        self.poll([])
        reply = self.engine.handle({"op": "doctor"}, 0)
        levels = [line[0] for line in reply["checks"]]
        self.assertTrue(reply["ok"])
        self.assertNotIn("fail", levels)
        self.engine.handle({"op": "request", "action": "install.flatpak",
                            "args": {"app": "com.example.Thing"}}, 0)
        self.poll(None)
        reply = self.engine.handle({"op": "doctor"}, 0)
        self.assertIn("fail", [line[0] for line in reply["checks"]])

    def test_doctor_is_not_open_to_other_users(self):
        self.assertFalse(self.engine.handle({"op": "doctor"}, 4242)["ok"])

    def test_unconfigured_relay_does_not_poll_or_show_health_checks(self):
        self.poll([])
        os.remove(paths.CRESSET_CONFIG)
        fetch = Mock()
        with patch.object(health, "track") as track, patch.object(health, "load") as load:
            self.assertIsNone(poller.poll(self.engine, fetch=fetch))
            doctor = self.engine.handle({"op": "doctor"}, 0)
        fetch.assert_not_called()
        track.assert_not_called()
        load.assert_not_called()
        self.assertEqual(len(doctor["checks"]), 4)

    def test_command_only_sends_a_daily_heartbeat_without_polling(self):
        os.remove(paths.CRESSET_CONFIG)
        self.engine.config["notify_command"] = [os.path.abspath("notice-hook")]
        run = Mock(return_value=SimpleNamespace(returncode=0))
        self.engine.notifier = notify.Notifier(self.engine.config, run=run)
        fetch = Mock()
        with patch.object(notify, "executable_problem", return_value=None):
            for elapsed in (0, 3600, health.HEARTBEAT_EVERY_SECONDS - 3600):
                self.now += elapsed
                self.assertIsNone(poller.poll(self.engine, fetch=fetch))
            doctor = self.engine.handle({"op": "doctor"}, 0)
        fetch.assert_not_called()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0][-1], "box: Hearth is running\n0 request(s) are waiting.")
        self.assertNotIn("last_poll", health.load())
        self.assertIn(["ok", "The last daily heartbeat went out under a minute ago."], doctor["checks"])

    def test_outage_warning_reaches_the_hook_when_the_relay_fails(self):
        self.engine.config["notify_command"] = [os.path.abspath("notice-hook")]
        run = Mock(return_value=SimpleNamespace(returncode=0))
        self.engine.notifier = notify.Notifier(self.engine.config, run=run)
        with patch.object(notify, "call", return_value={"exit": 1}), \
                patch.object(notify, "executable_problem", return_value=None):
            self.engine.handle({"op": "request", "action": "run", "args": {"command": "id"}}, 0)
            self.poll(None)
            self.now += health.ALERT_AFTER_SECONDS
            self.poll(None)
        self.assertEqual(run.call_count, 3)
        self.assertIn("the notification relay did not answer", run.call_args.args[0][-1])

    def test_missing_adapter_disables_remote_decisions_and_fails_doctor(self):
        self.adapter.return_value = False
        request = self.engine.handle({"op": "request", "action": "run", "args": {"command": "id"}}, 0)
        fetch = Mock()
        self.assertIsNone(poller.poll(self.engine, fetch=fetch))
        fetch.assert_not_called()
        self.assertEqual(store.load(request["id"])["state"], "pending")
        self.assertIn(["fail", "Hearth cannot use the configured notification relay because its adapter is missing."],
                      self.engine.handle({"op": "doctor"}, 0)["checks"])

    def test_doctor_warns_about_an_unusable_hook_without_launching_it(self):
        os.remove(paths.CRESSET_CONFIG)
        self.engine.config["notify_command"] = [os.path.abspath("/no/such/program")]
        with patch.object(notify.subprocess, "run") as run:
            checks = self.engine.handle({"op": "doctor"}, 0)["checks"]
        run.assert_not_called()
        self.assertIn(["warn", "The notify_command program is missing or is not an executable regular file."], checks)
        self.assertFalse(any("heartbeat" in text for _, text in checks))


if __name__ == "__main__":
    unittest.main()
