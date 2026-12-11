import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from hearth import policy  # noqa: E402

BASE = policy.DEFAULT_POLICY
NOON = 12 * 60
THREE_AM = 3 * 60


class EvaluateTests(unittest.TestCase):
    def test_saved_policy_accepts_the_legacy_notice_action(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "policy.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"auto_actions": ["notify.aaron"]}, handle)
            saved = policy.load_policy(path)
            self.assertEqual(saved["auto_actions"], ["notify.admin"])
            self.assertEqual(policy.evaluate(saved, "notify.admin", {"message": "x"}, NOON).kind, "auto")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"never_self_approve": ["notify.aaron"]}, handle)
            saved = policy.load_policy(path)
        self.assertFalse(policy.evaluate(saved, "notify.admin", {"message": "x"}, NOON).self_approvable)

    def test_diagnostics_run_without_asking(self):
        self.assertEqual(policy.evaluate(BASE, "diag.disk", {}, NOON).kind, "auto")

    def test_game_status_check_runs_without_asking(self):
        self.assertEqual(policy.evaluate(BASE, "diag.games", {}, NOON).kind, "auto")
        self.assertIsNone(policy.validate_args("diag.games", {}))

    def test_message_to_the_administrator_runs_without_asking_and_needs_text(self):
        self.assertEqual(policy.evaluate(BASE, "notify.admin", {"message": "x"}, NOON).kind, "auto")
        self.assertIsNone(policy.validate_args("notify.admin", {"message": "The game will not start"}))
        self.assertIsNotNone(policy.validate_args("notify.admin", {}))
        self.assertIsNotNone(policy.validate_args("notify.admin", {"message": ""}))
        self.assertIsNotNone(policy.validate_args("notify.admin", {"message": "x" * 501}))

    def test_vetted_install_runs_without_asking(self):
        decision = policy.evaluate(BASE, "install.flatpak", {"app": "org.mozilla.firefox"}, NOON)
        self.assertEqual(decision.kind, "auto")

    def test_unvetted_install_asks_and_can_be_self_approved(self):
        decision = policy.evaluate(BASE, "install.flatpak", {"app": "com.example.Thing"}, NOON)
        self.assertEqual((decision.kind, decision.self_approvable), ("ask", True))

    def test_owner_only_approval_can_be_switched_on_for_every_asked_request(self):
        strict = dict(BASE, self_approve=False)
        for action, args in (("install.flatpak", {"app": "com.example.Thing"}), ("system.restart", {})):
            decision = policy.evaluate(strict, action, args, NOON)
            self.assertEqual((decision.kind, decision.self_approvable), ("ask", False))
        self.assertEqual(policy.evaluate(strict, "diag.disk", {}, NOON).kind, "auto")

    def test_restart_runs_only_in_the_night_window(self):
        self.assertEqual(policy.evaluate(BASE, "system.restart", {}, THREE_AM).kind, "auto")
        self.assertEqual(policy.evaluate(BASE, "system.restart", {}, NOON).kind, "ask")

    def test_custom_command_needs_the_administrator_alone(self):
        for settings in (BASE, dict(BASE, never_self_approve=[], auto_actions=["run"])):
            decision = policy.evaluate(settings, "run", {"command": "id"}, NOON)
            self.assertEqual((decision.kind, decision.self_approvable), ("ask", False))

    def test_owner_only_actions_override_each_automatic_branch(self):
        settings = dict(BASE, auto_actions=BASE["auto_actions"] + ["run"],
                        never_self_approve=BASE["never_self_approve"] + ["install.flatpak", "system.restart"])
        for action, args in (("run", {"command": "id"}),
                             ("install.flatpak", {"app": "org.mozilla.firefox"}),
                             ("system.restart", {})):
            with self.subTest(action=action):
                decision = policy.evaluate(settings, action, args, THREE_AM)
                self.assertEqual((decision.kind, decision.self_approvable), ("ask", False))

    def test_unknown_action_is_refused(self):
        self.assertEqual(policy.evaluate(BASE, "format.disk", {}, NOON).kind, "deny")

    def test_window_that_crosses_midnight(self):
        window = {"start": "23:00", "end": "02:00"}
        self.assertTrue(policy.in_window(window, 23 * 60 + 30))
        self.assertTrue(policy.in_window(window, 60))
        self.assertFalse(policy.in_window(window, NOON))


class ValidateTests(unittest.TestCase):
    def test_good_requests_pass(self):
        self.assertIsNone(policy.validate_args("diag.disk", {}))
        self.assertIsNone(policy.validate_args("diag.journal", {"lines": "50"}))
        self.assertIsNone(policy.validate_args("install.flatpak", {"app": "org.mozilla.firefox"}))

    def test_extra_or_malformed_arguments_fail(self):
        self.assertIsNotNone(policy.validate_args("diag.disk", {"x": "1"}))
        self.assertIsNotNone(policy.validate_args("diag.journal", {"lines": "9999"}))
        self.assertIsNotNone(policy.validate_args("install.flatpak", {"app": "bad id; rm -rf /"}))
        self.assertIsNotNone(policy.validate_args("install.flatpak", {}))
        self.assertIsNotNone(policy.validate_args("diag.disk", "nope"))

    def test_flag_injection_is_rejected(self):
        self.assertIsNotNone(policy.validate_args("install.package", {"name": "--root=/tmp"}))
        self.assertIsNotNone(policy.validate_args("install.flatpak", {"app": "--user"}))


if __name__ == "__main__":
    unittest.main()
