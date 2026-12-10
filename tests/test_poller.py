import io
import os
import runpy
import shutil
import sys
import unittest
from unittest.mock import Mock, patch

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
        configured = patch.object(poller.notify, "configured", return_value=True)
        configured.start()
        self.addCleanup(configured.stop)
        adapter = patch.object(poller.notify, "adapter_present", return_value=True)
        adapter.start()
        self.addCleanup(adapter.stop)
        self.launched = []
        self.engine = core.Core({"device": "box"}, policy.DEFAULT_POLICY, notifier=Notifier(),
                                launch=self.launched.append, clock=lambda: 1767614400, operator_uid=1000)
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

    def test_malformed_decisions_cannot_interrupt_processing(self):
        decisions = [None, {"external_ref": []}, self.decision(state="answered", option_id="approve")]
        self.assertEqual(self.run_poll(decisions)["settled"], 1)

    def test_approve_answer_approves_as_the_administrator(self):
        self.assertEqual(self.run_poll([self.decision(state="answered", option_id="approve")])["settled"], 1)
        item = store.load(self.request_id)
        self.assertEqual((item["state"], item["approver"]), ("approved", "admin"))
        self.assertEqual(self.launched, [self.request_id])

    def test_deny_and_dismiss_end_the_request(self):
        self.run_poll([self.decision(state="answered", option_id="deny")])
        self.assertEqual(store.load(self.request_id)["state"], "denied")
        self.assertEqual(store.load(self.request_id)["approver"], "relay")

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

    def test_local_denial_wins_while_poller_is_fetching(self):
        def fetch():
            self.engine.handle({"op": "deny", "id": self.request_id}, 1000)
            return [self.decision(state="answered", option_id="approve")]

        self.assertEqual(poller.poll(self.engine, fetch=fetch, drain=False)["settled"], 0)
        self.assertEqual(store.load(self.request_id)["state"], "denied")
        self.assertEqual(self.launched, [])

    def test_poller_does_not_approve_a_request_that_expired_during_fetch(self):
        def fetch():
            self.engine.clock = lambda: 1767614400 + core.EXPIRE_SECONDS + 1
            return [self.decision(state="answered", option_id="approve")]

        self.assertEqual(poller.poll(self.engine, fetch=fetch, drain=False)["settled"], 0)
        self.assertEqual(store.load(self.request_id)["state"], "expired")
        self.assertEqual(self.launched, [])


class TransportTests(unittest.TestCase):
    def test_invalid_decision_responses_are_treated_as_unavailable(self):
        with patch.object(poller, "read_settings", return_value=("https://example.test", "dummy")), \
                patch.object(poller.urllib.request, "build_opener") as build:
            for invalid in (b'[]', b'{"decisions": {}}', b'{}'):
                build.return_value.open.return_value = io.BytesIO(invalid)
                self.assertIsNone(poller.fetch_decisions())

    def test_untrusted_schemes_are_refused_before_opening(self):
        for url in ("http://example.test", "http://localhost.example.test", "file:///example", "https:///example"):
            with self.subTest(url=url), patch.object(poller, "read_settings", return_value=(url, "dummy")):
                with patch.object(poller.urllib.request, "build_opener") as build:
                    self.assertIsNone(poller.fetch_decisions())
                build.assert_not_called()

    def test_https_and_development_hosts_are_allowed(self):
        for url in ("https://example.test", "http://localhost:8000", "http://127.0.0.1:8000"):
            with self.subTest(url=url), patch.object(poller, "read_settings", return_value=(url, "dummy")):
                with patch.object(poller.urllib.request, "build_opener") as build:
                    build.return_value.open.return_value = io.BytesIO(b'{"decisions": []}')
                    self.assertEqual(poller.fetch_decisions(), [])
                request = build.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, url + "/v1/decisions?limit=200")

    def redirecting_opener(self, *handlers):
        redirect = handlers[-1]
        opener = Mock()

        def redirect_response(request, timeout):
            redirect.http_error_302(request, io.BytesIO(), 302, "Found",
                                    {"location": "https://other.example.test/"})

        opener.open.side_effect = redirect_response
        return opener

    def test_poller_refuses_redirects(self):
        url = "https://example.test"
        with patch.object(poller, "read_settings", return_value=(url, "dummy")):
            with patch.object(poller.urllib.request, "build_opener", side_effect=self.redirecting_opener):
                self.assertIsNone(poller.fetch_decisions())

    def test_client_posts_used_by_drain_refuse_redirects_and_cleartext(self):
        client = runpy.run_path(os.path.join(os.path.dirname(__file__), "..", "vendor", "cresset_notify.py"))
        with patch.object(poller.urllib.request, "build_opener", side_effect=self.redirecting_opener) as build:
            with self.assertRaises(client["NetworkError"]):
                client["http_post"]("http://example.test", "/v1/events", "dummy", {}, 10)
            build.assert_not_called()
            with self.assertRaisesRegex(client["NetworkError"], "HTTP 302"):
                client["http_post"]("https://example.test", "/v1/events", "dummy", {}, 10)


if __name__ == "__main__":
    unittest.main()
