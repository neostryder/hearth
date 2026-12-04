import os
import shutil
import sys
import unittest

import sandbox  # noqa: E402

TEMP = sandbox.TEMP

from hearth import core, poller, policy, store  # noqa: E402


class Notifier:
    def ask(self, *args, **kwargs):
        return {"exit": 0, "out": ""}

    def send(self, *args, **kwargs):
        return {"exit": 0, "out": ""}


class PollerTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)
        self.launched = []
        self.engine = core.Core({"device": "box"}, policy.DEFAULT_POLICY, notifier=Notifier(),
                                launch=self.launched.append, clock=lambda: 1767614400)
        reply = self.engine.handle({"op": "request", "action": "install.flatpak",
                                    "args": {"app": "com.example.Thing"}}, 1000)
        self.request_id = reply["id"]

    def decision(self, **fields):
        base = {"external_ref": poller.reference("box", self.request_id), "state": "open", "option_id": None}
        base.update(fields)
        return base

    def run_poll(self, decisions):
        return poller.poll(self.engine, fetch=lambda: decisions, drain=False)

    def test_open_decision_changes_nothing(self):
        self.assertEqual(self.run_poll([self.decision()])["settled"], 0)
        self.assertEqual(store.load(self.request_id)["state"], "pending")

    def test_approve_answer_approves_as_aaron(self):
        self.assertEqual(self.run_poll([self.decision(state="answered", option_id="approve")])["settled"], 1)
        item = store.load(self.request_id)
        self.assertEqual((item["state"], item["approver"]), ("approved", "admin"))
        self.assertEqual(self.launched, [self.request_id])

    def test_deny_and_dismiss_end_the_request(self):
        self.run_poll([self.decision(state="answered", option_id="deny")])
        self.assertEqual(store.load(self.request_id)["state"], "denied")

    def test_dismissed_decision_denies(self):
        self.run_poll([self.decision(state="dismissed")])
        self.assertEqual(store.load(self.request_id)["state"], "denied")

    def test_free_text_answer_is_not_an_approval(self):
        self.run_poll([self.decision(state="answered", option_id=None)])
        self.assertEqual(store.load(self.request_id)["state"], "pending")

    def test_another_devices_answer_is_ignored(self):
        other = self.decision(external_ref=poller.reference("other-box", self.request_id),
                              state="answered", option_id="approve")
        self.run_poll([other])
        self.assertEqual(store.load(self.request_id)["state"], "pending")

    def test_unreachable_cresset_leaves_requests_waiting(self):
        outcome = poller.poll(self.engine, fetch=lambda: None, drain=False)
        self.assertEqual(outcome["settled"], 0)
        self.assertEqual(store.load(self.request_id)["state"], "pending")

    def test_approval_waits_while_paused(self):
        self.engine.handle({"op": "pause", "seconds": 600}, 1000)
        self.run_poll([self.decision(state="answered", option_id="approve")])
        self.assertEqual(store.load(self.request_id)["state"], "pending")


if __name__ == "__main__":
    unittest.main()
