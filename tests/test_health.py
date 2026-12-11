import os
import shutil
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sandbox  # noqa: E402

TEMP = sandbox.TEMP

from hearth import core, health, notify, paths, policy  # noqa: E402

NOON = 1767614400


class HealthTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        self.now = NOON
        self.engine = core.Core({"device": "box"}, policy.DEFAULT_POLICY,
                                launch=lambda request_id: None, clock=lambda: self.now)

    def test_failed_heartbeat_is_retried_on_the_next_check(self):
        command = [os.path.abspath("notice-hook")]
        run = Mock(side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)])
        self.engine.config["notify_command"] = command
        self.engine.notifier = notify.Notifier(self.engine.config, run=run)
        with patch.object(notify, "executable_problem", return_value=None):
            health.heartbeat(self.engine, self.now)
            self.assertEqual(health.load(), {})
            health.heartbeat(self.engine, self.now)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(health.load(), {"heartbeat": self.now})

    def test_doctor_is_not_open_to_other_users(self):
        self.assertFalse(self.engine.handle({"op": "doctor"}, 4242)["ok"])

    def test_unconfigured_hook_skips_heartbeat_checks(self):
        with patch.object(health, "load") as load:
            health.heartbeat(self.engine, self.now)
            doctor = self.engine.handle({"op": "doctor"}, 0)
        load.assert_not_called()
        self.assertEqual(len(doctor["checks"]), 4)

    def test_hook_sends_a_daily_heartbeat(self):
        self.engine.config["notify_command"] = [os.path.abspath("notice-hook")]
        run = Mock(return_value=SimpleNamespace(returncode=0))
        self.engine.notifier = notify.Notifier(self.engine.config, run=run)
        with patch.object(notify, "executable_problem", return_value=None):
            for elapsed in (0, 3600, health.HEARTBEAT_EVERY_SECONDS - 3600):
                self.now += elapsed
                health.heartbeat(self.engine, self.now)
            doctor = self.engine.handle({"op": "doctor"}, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0][-1], "box: Hearth is running\n0 request(s) are waiting.")
        self.assertEqual(health.load(), {"heartbeat": self.now})
        self.assertIn(["ok", "The last daily heartbeat went out under a minute ago."], doctor["checks"])

    def test_doctor_warns_about_an_unusable_hook_without_launching_it(self):
        self.engine.config["notify_command"] = [os.path.abspath("/no/such/program")]
        with patch.object(notify.subprocess, "run") as run:
            checks = self.engine.handle({"op": "doctor"}, 0)["checks"]
        run.assert_not_called()
        self.assertIn(["warn", "The notify_command program is missing or is not an executable regular file."], checks)
        self.assertFalse(any("heartbeat" in text for _, text in checks))


if __name__ == "__main__":
    unittest.main()
