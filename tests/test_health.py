import os
import shutil
import unittest

import sandbox  # noqa: E402

TEMP = sandbox.TEMP

from hearth import core, health, paths, policy, poller, store  # noqa: E402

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
        os.makedirs(TEMP)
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
        self.assertNotIn("box: cannot reach Cresset", self.titles())
        self.now += 120
        self.poll(None)
        self.poll(None)
        self.assertEqual(self.titles().count("box: cannot reach Cresset"), 1)
        self.poll([])
        self.assertIn("box: Cresset is reachable again", self.titles())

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


if __name__ == "__main__":
    unittest.main()
