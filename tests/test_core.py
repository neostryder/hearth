import copy
import hashlib
import importlib
import json
import multiprocessing
import os
import runpy
import shutil
import socket
import stat
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sandbox  # noqa: E402

TEMP = sandbox.TEMP

import hearthd  # noqa: E402
from hearth import actions, core, notify, paths, policy, store, system  # noqa: E402
from hearth.strings import admin_name  # noqa: E402

NOON = time.mktime((2026, 1, 5, 12, 0, 0, 0, 0, -1))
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
        self.sent.append((title, severity, fingerprint, description))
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


def approve_request(root, request_id, now, ready, results, operation, uid):
    with patch.dict(os.environ, HEARTH_ROOT=root), patch.object(system, "IS_MAC", False):
        importlib.reload(paths)
        engine = core.Core({}, policy.DEFAULT_POLICY, notifier=FakeNotifier(),
                           launch=lambda launched: results.put(("launch", launched)),
                           clock=lambda: now, operator_uid=USER_UID)
        ready.wait(timeout=5)
        results.put(("reply", engine.handle({"op": operation, "id": request_id}, uid)["ok"]))


class CoreTests(unittest.TestCase):
    def setUp(self):
        platform = patch.object(system, "IS_MAC", False)
        platform.start()
        self.addCleanup(platform.stop)
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)
        self.launched = []
        self.notifier = FakeNotifier()
        self.runner = FakeRun()
        self.now = NOON
        self.engine = core.Core(
            {"device": "test-box", "primary_user": "nobody"},
            copy.deepcopy(policy.DEFAULT_POLICY),
            notifier=self.notifier,
            launch=self.launched.append,
            clock=lambda: self.now,
            run=self.runner,
            busy=lambda: False,
            operator_uid=USER_UID,
        )

    def ask(self, operation, uid=USER_UID, **fields):
        return self.engine.handle(dict(op=operation, **fields), uid)

    def test_only_root_and_the_operator_can_use_protected_operations(self):
        for operation in ("request", "approve", "deny", "status", "pending", "pause", "resume", "log"):
            with self.subTest(operation=operation):
                self.assertEqual(self.ask(operation, uid=1001), {"ok": False, "error": "not allowed"})
        self.assertTrue(self.ask("pending")["ok"])
        self.assertTrue(self.ask("pending", uid=ROOT_UID)["ok"])

    def test_operator_lookup_and_unknown_user(self):
        config = {"primary_user": "example"}
        with patch.object(system, "user_uid", return_value=USER_UID) as lookup:
            engine = core.Core(config, policy.DEFAULT_POLICY)
        lookup.assert_called_once_with("example")
        self.assertTrue(engine.handle({"op": "pending"}, USER_UID)["ok"])
        with patch.object(system, "user_uid", return_value=None):
            engine = core.Core(config, policy.DEFAULT_POLICY)
        self.assertEqual(engine.handle({"op": "pending"}, USER_UID), {"ok": False, "error": "not allowed"})
        self.assertTrue(engine.handle({"op": "pending"}, ROOT_UID)["ok"])

    def test_auto_action_launches_and_notifies_after_running(self):
        reply = self.ask("request", action="diag.disk")
        self.assertTrue(reply["ok"])
        self.assertEqual(self.launched, [reply["id"]])
        self.engine.run_request(reply["id"])
        self.assertEqual(store.load(reply["id"])["state"], "done")
        self.assertEqual(self.notifier.sent[0][1], "transactional")

    def test_unvetted_request_waits_and_asks_the_administrator(self):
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

    def test_old_run_request_cannot_use_a_saved_self_approval_flag(self):
        self.engine.policy.update(never_self_approve=[], auto_actions=["run"])
        reply = self.ask("request", action="run", args={"command": "id"})
        item = store.load(reply["id"])
        item["self_approvable"] = True
        store.save(item)
        self.assertFalse(self.ask("approve", id=item["id"])["ok"])
        self.assertFalse(self.ask("deny", id=item["id"])["ok"])
        self.assertFalse(self.ask("status", id=item["id"])["self_approvable"])
        for actor in ("policy", "self:example"):
            store.save(dict(item, state="approved", approver=actor))
            self.assertEqual(self.engine.run_request(item["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])

    def test_grant_needs_root_and_lets_the_administrator_approve_anything(self):
        reply = self.ask("request", action="run", args={"command": "id"})
        self.assertFalse(self.ask("grant", id=reply["id"])["ok"])
        granted = self.ask("grant", uid=ROOT_UID, id=reply["id"])
        self.assertEqual(granted["state"], "approved")

    def test_a_request_cannot_be_approved_twice(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.ask("approve", id=reply["id"])
        self.assertFalse(self.ask("approve", id=reply["id"])["ok"])
        self.assertEqual(len(self.launched), 1)

    def test_concurrent_approvals_launch_once(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        request_id = reply["id"]
        ctx = multiprocessing.get_context("spawn")
        ready = ctx.Barrier(2)
        results = ctx.Queue()
        workers = [ctx.Process(target=approve_request, args=(TEMP, request_id, self.now, ready, results, operation, uid))
                   for operation, uid in (("approve", USER_UID), ("grant", ROOT_UID))]
        try:
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=5)
                self.assertEqual(worker.exitcode, 0)
            self.assertCountEqual([results.get(timeout=5) for _ in range(3)],
                                  [("reply", True), ("reply", False), ("launch", request_id)])
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join()
            results.close()

    def test_notification_save_preserves_a_newer_state(self):
        def approve_during_notification(sender, title, description, ref):
            request_id = ref.rsplit(":", 1)[1]
            self.assertTrue(self.ask("grant", uid=ROOT_UID, id=request_id)["ok"])
            self.engine.run_request(request_id)
            return {"exit": 0}

        self.notifier.ask = approve_during_notification
        reply = self.ask("request", action="run", args={"command": "id"})
        item = store.load(reply["id"])
        self.assertEqual(item["state"], "done")
        self.assertTrue(item["notified"])
        self.assertTrue(item["result"]["ok"])

    def test_approval_description_shows_the_action_arguments_and_labeled_reason(self):
        self.ask("request", action="install.package", args={"name": "example"}, reason="first\nsecond")
        detail = self.notifier.asked[-1][1]
        self.assertIn('install.package {"name": "example"}', detail)
        self.assertTrue(detail.endswith("\nRequester says (untrusted): first second"))

    def test_run_description_shows_the_full_command_or_a_digest(self):
        full = "echo " + "x" * 980
        self.ask("request", action="run", args={"command": full})
        self.assertIn(full, self.notifier.asked[-1][1])
        long = "echo " + "x" * 1200 + " end"
        self.ask("request", action="run", args={"command": long}, reason="r" * 250)
        detail = self.notifier.asked[-1][1]
        self.assertIn(long[:600] + "\n", detail)
        self.assertIn(str(len(long)) + " characters", detail)
        self.assertIn(hashlib.sha256(long.encode("utf-8")).hexdigest()[:12], detail)
        self.assertTrue(detail.endswith("\nRequester says (untrusted): " + "r" * 200))
        self.assertLessEqual(len(detail), 1000)

    def test_deny_ends_the_request(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        with patch.object(system, "user_name", return_value="operator"):
            denial = self.ask("deny", id=reply["id"])
        self.assertEqual(denial["state"], "denied")
        self.assertEqual(self.ask("status", id=reply["id"])["denied_by"], "self:operator")
        self.assertIn("The primary user (operator) denied it.", store.tail(paths.ACTIVITY_LOG, 1)[0])
        self.assertFalse(self.ask("approve", id=reply["id"])["ok"])

    def test_only_root_can_deny_root_requests_and_requests_that_need_root(self):
        for action, args, uid, strict in (
            ("run", {"command": "id"}, USER_UID, False),
            ("install.package", {"name": "example"}, ROOT_UID, False),
            ("install.package", {"name": "example"}, USER_UID, True),
        ):
            with self.subTest(action=action, uid=uid, strict=strict):
                self.engine.policy["self_approve"] = True
                reply = self.ask("request", uid=uid, action=action, args=args)
                self.engine.policy["self_approve"] = not strict
                self.assertFalse(self.ask("deny", id=reply["id"])["ok"])
                self.assertEqual(store.load(reply["id"])["state"], "pending")
                denial = self.ask("deny", uid=ROOT_UID, id=reply["id"])
                self.assertEqual(denial["denied_by"], "admin")
                self.assertIn("The administrator denied it.", store.tail(paths.ACTIVITY_LOG, 1)[0])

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
        item = store.load(reply["id"])
        self.assertEqual(item["state"], "failed")
        self.assertEqual(item["result"]["exit"], 3)

    def test_worker_rejects_an_already_approved_request_while_paused(self):
        reply = self.ask("request", action="diag.disk")
        self.ask("pause")
        self.assertEqual(self.engine.run_request(reply["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])
        self.assertIn("remote help was paused", store.tail(paths.ACTIVITY_LOG, 1)[0])

    def test_worker_checks_for_pause_after_claiming_the_request(self):
        reply = self.ask("request", action="diag.disk")
        steps_for = actions.steps_for

        def pause_before_launch(action, args, config):
            self.assertEqual(store.load(reply["id"])["state"], "running")
            store.set_pause(0)
            return steps_for(action, args, config)

        with patch.object(actions, "steps_for", side_effect=pause_before_launch):
            self.assertEqual(self.engine.run_request(reply["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])
        self.assertIn("remote help was paused", store.tail(paths.ACTIVITY_LOG, 1)[0])

    def test_dash_leading_message_goes_through_the_relay(self):
        reply = self.ask("request", action="notify.admin", args={"message": "--help"})
        with patch.object(notify.os.path, "isfile", return_value=True):
            item = self.engine.run_request(reply["id"])
        self.assertEqual(item["state"], "done")
        argv = self.runner.calls[0]
        self.assertEqual(argv[1:4], ["-I", "-B", notify.kit_path()])
        relay = runpy.run_path(os.path.join(os.path.dirname(__file__), "..", "vendor", "cresset_notify.py"))
        parsed = relay["parse_args"](argv[4:])
        self.assertEqual(parsed.description, "--help")
        self.assertEqual(vars(parsed)["class"], "help-wanted")

    def test_message_without_a_notice_channel_is_in_the_action_log(self):
        reply = self.ask("request", action="notify.admin", args={"message": "Steam will not open"})
        item = self.engine.run_request(reply["id"])
        self.assertEqual(item["state"], "done")
        self.assertEqual(item["result"]["output"], "The message is in the action log.")
        self.assertEqual(json.loads(store.tail(paths.ACTION_LOG, 1)[0])["args"]["message"], "Steam will not open")
        self.assertEqual(self.runner.calls, [])

    def test_pending_request_uses_the_notice_command_without_changing_approval(self):
        command = [os.path.abspath("notice-hook"), "--body"]
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        self.engine.notifier = notify.Notifier({"notify_command": command}, run=runner)
        with patch.object(notify, "executable_problem", return_value=None):
            request = self.ask("request", action="run", args={"command": "id"}, reason="; $(id)\nsecond line")
        self.assertEqual(request["state"], "pending")
        self.assertTrue(store.load(request["id"])["notified"])
        argv = runner.call_args.args[0]
        self.assertEqual(argv[:-1], command)
        self.assertIn("Request ID: " + request["id"], argv[-1])
        self.assertIn("Requester says (untrusted): ; $(id) second line", argv[-1])
        self.assertEqual(runner.call_args.kwargs,
                         {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                          "shell": False, "cwd": "/", "timeout": 5, "creationflags": system.NO_WINDOW})
        self.assertFalse(self.ask("approve", id=request["id"])["ok"])
        self.assertEqual(self.ask("approve", uid=ROOT_UID, id=request["id"])["state"], "approved")
        self.assertEqual(self.launched, [request["id"]])

    def test_game_status_check_reads_the_status_file(self):
        reply = self.ask("request", action="diag.games")
        item = self.engine.run_request(reply["id"])
        self.assertEqual(item["state"], "done")
        argv = self.runner.calls[0]
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertIn("/run/game-gate/status.json", argv[2])

    def test_worker_finishes_the_started_step_and_skips_later_steps_while_paused(self):
        reply = self.ask("request", action="diag.os")

        def pause_during_step(argv, **kwargs):
            store.set_pause(0)
            return self.runner(argv, **kwargs)

        self.engine.run = pause_during_step
        item = self.engine.run_request(reply["id"])
        self.assertEqual(item["state"], "failed")
        self.assertEqual(item["result"]["output"], "ok")
        self.assertEqual(self.runner.calls, [["cat", "/etc/os-release"]])

    def test_worker_rechecks_current_argument_rules(self):
        reply = self.ask("request", action="diag.journal", args={"lines": "500"})
        with patch.dict(policy.ARG_RULES, {"diag.journal": {"lines": r"[0-9]{1,2}"}}):
            self.assertEqual(self.engine.run_request(reply["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])

    def test_worker_rechecks_policy_approval_and_self_approval(self):
        auto = self.ask("request", action="diag.disk")
        manual = self.ask("request", action="install.package", args={"name": "example"})
        self.ask("approve", id=manual["id"])
        self.engine.policy["auto_actions"].remove("diag.disk")
        self.engine.policy["never_self_approve"].append("install.package")
        for reply in (auto, manual):
            self.assertEqual(self.engine.run_request(reply["id"])["state"], "failed")
        self.assertEqual(self.runner.calls, [])

    def test_worker_only_runs_an_approved_request_once(self):
        reply = self.ask("request", action="install.package", args={"name": "example"})
        self.assertIsNone(self.engine.run_request(reply["id"]))
        self.ask("approve", id=reply["id"])

        def run(argv, **kwargs):
            self.assertIsNone(self.engine.run_request(reply["id"]))
            return self.runner(argv, **kwargs)

        self.engine.run = run
        with patch.object(system, "package_manager", return_value="apt-get"):
            self.assertEqual(self.engine.run_request(reply["id"])["state"], "done")
        self.assertIsNone(self.engine.run_request(reply["id"]))
        self.assertEqual(len(self.runner.calls), 1)

    def test_result_redaction_precedes_the_cap_and_notices_contain_only_metadata(self):
        sensitive = ("token dummy", "SECRET dummy", "Password dummy", "key=example",
                     "Bearer dummy", "0123456789abcdef" * 2, "Ab+/9" * 10,
                     "token " + "unmarked " * actions.OUTPUT_LIMIT)
        stdout = "\n".join(sensitive + ("ordinary diagnostic",))
        self.engine.run = lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=stdout, stderr="stderr line")
        reply = self.ask("request", action="diag.disk")
        self.engine.run_request(reply["id"])
        result = self.ask("status", id=reply["id"])["result"]
        self.assertEqual(result["output"].splitlines(), ["[redacted]"] * len(sensitive)
                         + ["ordinary diagnostic", "stderr line"])
        self.assertEqual(store.load(reply["id"])["result"], result)
        self.assertEqual(self.notifier.sent[-1][3], "diag.disk | exit 0 | 10 output lines")
        self.assertEqual(len(actions.redact_output("line\n" * actions.OUTPUT_LIMIT)), actions.OUTPUT_LIMIT)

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

    def test_admin_name_comes_from_config_or_policy(self):
        self.assertEqual(admin_name({}), "the administrator")
        self.assertEqual(admin_name({"admin_name": "  \n"}), "the administrator")
        self.assertEqual(admin_name({"admin_name": 4}), "the administrator")
        self.assertEqual(admin_name(None), "the administrator")
        self.assertEqual(admin_name({"admin_name": "  Casey\nLee "}), "Casey Lee")
        self.assertEqual(admin_name({"admin_name": "the administrator"}, start=True), "The administrator")
        self.assertEqual(admin_name({"admin_name": " "}, {"admin_name": "Pat"}), "Pat")
        self.assertEqual(admin_name({"admin_name": "Casey"}, {"admin_name": "Pat"}), "Casey")
        self.assertEqual(core.describe("notify.admin", {"message": "hi"}), "send the administrator a message")
        self.assertEqual(core.describe("notify.admin", {"message": "hi"}, {"admin_name": "Casey"}),
                         "send Casey a message")

        reply = self.ask("request", action="run", args={"command": "id"})
        self.assertIn("Waiting for the administrator to approve it.", store.tail(paths.ACTIVITY_LOG, 1)[0])
        self.assertEqual(self.ask("approve", id=reply["id"])["error"],
                         "Only the administrator can approve that one.")
        note = self.ask("request", action="notify.admin", args={"message": "hello"})
        self.assertEqual(note["what"], "send the administrator a message")

        self.engine.policy["admin_name"] = "Pat"
        waiting = self.ask("request", action="install.package", args={"name": "example"})
        self.assertIn("Waiting for Pat to approve it.", store.tail(paths.ACTIVITY_LOG, 1)[0])

        self.engine.config["admin_name"] = "Casey"
        self.engine.notifier.ask = lambda *args: None
        root_reply = self.ask("request", uid=ROOT_UID, action="install.flatpak", args={"app": "com.example.Thing"})
        self.assertEqual(store.tail(paths.ACTIVITY_LOG, 1)[0].split("  ", 1)[1],
                         "Casey asked to install com.example.Thing. Waiting for Casey to approve it. "
                         "The request ID is " + root_reply["id"] + ".")
        self.assertEqual(root_reply["what"], "install com.example.Thing")
        self.ask("grant", uid=ROOT_UID, id=waiting["id"])
        self.assertIn("Casey approved it.", store.tail(paths.ACTIVITY_LOG, 1)[0])

    def test_status_and_pending_views(self):
        reply = self.ask("request", action="install.flatpak", args={"app": "com.example.Thing"})
        self.assertEqual(self.ask("status", id=reply["id"])["what"], "install com.example.Thing")
        self.assertEqual(len(self.ask("pending")["items"]), 1)
        self.assertFalse(self.ask("status", id="../../etc/passwd")["ok"])

    def test_only_root_status_includes_the_complete_stored_arguments(self):
        args = {"command": "printf " + "x" * 1200 + "\n"}
        reply = self.ask("request", action="run", args=args, reason="Check uptime")
        user_status = self.ask("status", id=reply["id"])
        self.assertNotIn("args", user_status)
        self.assertEqual(user_status["reason"], "Check uptime")
        self.assertNotIn("args", self.ask("pending", uid=ROOT_UID)["items"][0])
        status = self.ask("status", uid=ROOT_UID, id=reply["id"])
        self.assertEqual(status["args"], args)
        self.assertNotIn("reason", status)
        self.assertEqual(status["requester_reason"], "Check uptime")


class SocketReadTests(unittest.TestCase):
    def test_read_completes_at_the_first_newline(self):
        connection = Mock()
        connection.recv.side_effect = [b'{"op":', b' "ping"}\nignored']
        self.assertEqual(hearthd.read_request(connection), b'{"op": "ping"}')

    def test_incomplete_requests_stop_at_the_total_deadline(self):
        connection = Mock()
        connection.recv.return_value = b" "
        with patch.object(hearthd.time, "monotonic", side_effect=[0, 1, 4, 5]):
            self.assertIsNone(hearthd.read_request(connection))
        self.assertEqual(connection.recv.call_count, 2)
        self.assertEqual([call.args[0] for call in connection.settimeout.call_args_list], [4, 1, 5])

    def test_idle_closed_and_oversized_requests_are_discarded(self):
        connection = Mock()
        connection.recv.side_effect = socket.timeout
        self.assertIsNone(hearthd.read_request(connection))
        connection.recv.side_effect = None
        connection.recv.return_value = b''
        self.assertIsNone(hearthd.read_request(connection))
        connection.recv.side_effect = lambda size: b" " * size
        self.assertIsNone(hearthd.read_request(connection))


class NoticeSettingsTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)

    def test_only_an_absolute_executable_and_string_arguments_are_accepted(self):
        program = os.path.abspath("notice-hook")
        self.assertEqual(notify.command_from({"notify_command": [program, ""]}), [program, ""])
        for value in (None, program, [], ["relative"], [""], [program, 3], [program, "bad\0arg"],
                      [program, "\ud800"]):
            with self.subTest(value=repr(value)):
                self.assertIsNone(notify.command_from({"notify_command": value}))

    def test_only_a_root_owned_protected_config_can_supply_the_command(self):
        os.makedirs(paths.ETC, exist_ok=True)
        with open(paths.CONFIG_FILE, "w", encoding="utf-8") as handle:
            command = [os.path.abspath("notice-hook")]
            json.dump({"notify_command": command, "device": "box"}, handle)
        self.addCleanup(os.remove, paths.CONFIG_FILE)
        for uid, mode, dir_uid, dir_mode, entry_mode, entry_ino, trusted in (
            (0, 0o644, 0, 0o755, stat.S_IFREG, 42, True),
            (1000, 0o644, 0, 0o755, stat.S_IFREG, 42, False),
            (0, 0o664, 0, 0o755, stat.S_IFREG, 42, False),
            (0, 0o644, 1000, 0o755, stat.S_IFREG, 42, False),
            (0, 0o644, 0, 0o757, stat.S_IFREG, 42, False),
            (0, 0o644, 0, 0o755, stat.S_IFLNK, 42, False),
            (0, 0o644, 0, 0o755, stat.S_IFREG, 43, False),
        ):
            file = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFREG | mode, st_ino=42, st_dev=1)
            entry = SimpleNamespace(st_mode=entry_mode | mode, st_ino=entry_ino, st_dev=1)
            parent = SimpleNamespace(st_uid=dir_uid, st_mode=stat.S_IFDIR | dir_mode)
            with self.subTest(file=file, entry=entry, parent=parent), \
                    patch.object(hearthd.os, "fstat", return_value=file), \
                    patch.object(hearthd.os, "lstat", side_effect=[entry, parent]):
                config = hearthd.load_config()
            self.assertEqual(config["device"], "box")
            self.assertEqual(notify.command_from(config), command if trusted else None)

    def test_the_relay_has_priority_and_the_command_runs_only_on_failure(self):
        command = [os.path.abspath("notice-hook")]
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        notifier = notify.Notifier({"notify_command": command}, run=runner)
        with patch.object(notify, "call", side_effect=[{"exit": 0}, {"exit": 1}]) as relay, \
                patch.object(notify, "executable_problem", return_value=None):
            notifier.ask("hearth-box", "Waiting", "Details", "hearth:box:abc")
            runner.assert_not_called()
            self.assertEqual(notifier.ask("hearth-box", "Waiting", "Details", "hearth:box:abc"), {"exit": 0})
        self.assertIn("approve=Approve", relay.call_args.args[0])
        self.assertIn("--description=Details", relay.call_args.args[0])
        self.assertIn("hearth:box:abc", relay.call_args.args[0])
        self.assertEqual(runner.call_args.args[0], command + ["Waiting\nRequest ID: abc\nDetails"])

    def test_notice_command_timeout_leaves_the_request_pending(self):
        command = [os.path.abspath("notice-hook")]
        runner = Mock(side_effect=subprocess.TimeoutExpired(command, 5))
        engine = core.Core({"notify_command": command}, policy.DEFAULT_POLICY,
                           notifier=notify.Notifier({"notify_command": command}, run=runner))
        with patch.object(notify, "executable_problem", return_value=None):
            request = engine.handle({"op": "request", "action": "run", "args": {"command": "id"}}, ROOT_UID)
        runner.assert_called_once()
        self.assertEqual(request["state"], "pending")
        self.assertFalse(store.load(request["id"])["notified"])
        self.assertIn(request["id"], store.tail(paths.ACTIVITY_LOG, 1)[0])

    def test_hook_checks_all_path_components_and_follows_trusted_links(self):
        directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        executable = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o755)
        link = SimpleNamespace(st_uid=0, st_mode=stat.S_IFLNK | 0o777)
        entries = {"/": directory, "/bin": link, "/usr": directory, "/usr/bin": directory,
                   "/usr/bin/notice": executable}

        def lstat(path):
            try:
                return entries[str(path)]
            except KeyError:
                raise FileNotFoundError from None

        program = "/bin/notice"
        with patch.object(notify.os, "lstat", side_effect=lstat), \
                patch.object(notify.os, "readlink", return_value="usr/bin"), \
                patch.object(notify.os, "access", return_value=True) as access:
            self.assertIsNone(notify.executable_problem(program))
            access.assert_called_once_with(program, os.X_OK)
            access.return_value = False
            self.assertEqual(notify.executable_problem(program), "doctor_hook_unusable")
            for path in ("/", "/usr", "/usr/bin", "/usr/bin/notice"):
                original = entries[path]
                for uid, mode in ((1000, 0), (0, 0o020), (0, 0o002)):
                    with self.subTest(path=path, uid=uid, mode=mode), patch.dict(entries, {
                        path: SimpleNamespace(st_uid=uid, st_mode=original.st_mode | mode),
                    }):
                        self.assertEqual(notify.executable_problem(program), "doctor_hook_unsafe")
            self.assertEqual(notify.executable_problem("/bin/missing"), "doctor_hook_unusable")
            self.assertEqual(notify.executable_problem("/usr/bin"), "doctor_hook_unusable")

    def test_unsafe_hook_is_never_launched(self):
        runner = Mock()
        command = [os.path.abspath("notice-hook")]
        notifier = notify.Notifier({"notify_command": command}, run=runner)
        with patch.object(notify, "executable_problem", return_value="doctor_hook_unsafe") as check:
            self.assertFalse(notify.sent_ok(notifier.send("box", "Title", "Body")))
        check.assert_called_once_with(command[0])
        runner.assert_not_called()


class RestartWindowTests(unittest.TestCase):
    def test_in_window_restart_runs_without_asking(self):
        shutil.rmtree(TEMP, ignore_errors=True)
        os.makedirs(TEMP)
        three = time.mktime(time.struct_time((2026, 12, 4, 3, 0, 0, 0, 0, -1)))
        launched = []
        engine = core.Core({"device": "t"}, policy.DEFAULT_POLICY, notifier=FakeNotifier(),
                           launch=launched.append, clock=lambda: three, run=FakeRun(), busy=lambda: False,
                           operator_uid=USER_UID)
        reply = engine.handle({"op": "request", "action": "system.restart"}, USER_UID)
        self.assertEqual(reply["state"], "approved")
        self.assertEqual(launched, [reply["id"]])


if __name__ == "__main__":
    unittest.main()
