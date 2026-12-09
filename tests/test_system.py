import io
import os
import socket
import struct
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import sandbox  # noqa: E402

from hearth import actions, core, paths, policy, system  # noqa: E402
from hearth.strings import WHAT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class SystemTests(unittest.TestCase):
    def test_peer_credentials(self):
        for mac, layout, fields, level, option in (
            (False, "3i", (321, 502, 20), 1, 17),
            (True, "IIh16I", (0, 502, 1, 20) + (0,) * 15, 0, 1),
        ):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac), \
                    patch.object(socket, "SOL_SOCKET", 1), \
                    patch.object(socket, "SO_PEERCRED", 17, create=True):
                connection = Mock()
                connection.getsockopt.return_value = struct.pack(layout, *fields)
                self.assertEqual(system.peer_uid(connection), 502)
                connection.getsockopt.assert_called_once_with(level, option, struct.calcsize(layout))

    def test_as_user(self):
        for mac, home, expected in (
            (False, "/home/test", ["runuser", "-u", "test", "--", "env", "HOME=/home/test",
                                   "PATH=/home/test/.local/bin:/usr/local/bin:/usr/bin:/bin"]),
            (True, "/var/test-home", ["/usr/bin/sudo", "-n", "-u", "test", "-H", "env", "HOME=/var/test-home",
                                   "PATH=/opt/homebrew/bin:/usr/local/bin:/var/test-home/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"]),
        ):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac), \
                    patch.object(system, "user_home", return_value=home):
                self.assertEqual(system.as_user("test", ["hermes", "update"]), expected + ["hermes", "update"])

    def test_package_manager_lookup(self):
        with patch.object(system, "IS_MAC", False), \
                patch.object(system.shutil, "which", side_effect=(None, None, "/usr/bin/apt-get")) as which:
            self.assertEqual(system.package_manager(), "apt-get")
            self.assertEqual(which.call_args_list, [call("rpm-ostree"), call("dnf"), call("apt-get")])
        for machine, directory in (("arm64", "/opt/homebrew/bin"), ("x86_64", "/usr/local/bin")):
            brew = directory + "/brew"
            with self.subTest(machine=machine), patch.object(system, "IS_MAC", True), \
                    patch.object(system.platform, "machine", return_value=machine), \
                    patch.object(system.shutil, "which", return_value=brew) as which:
                self.assertEqual(system.package_manager(), brew)
                which.assert_called_once_with("brew", path=directory)

    def test_busy_processes_follow_the_platform(self):
        for mac, names in ((False, ("gamescope", "reaper", "zoom")), (True, ("zoom.us", "steam_osx"))):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac):
                run = Mock(return_value=SimpleNamespace(returncode=1))
                self.assertFalse(actions.is_busy(run))
                self.assertEqual(run.call_args_list, [call(["pgrep", "-x", name], capture_output=True, text=True)
                                                      for name in names])

    def test_paths_follow_the_platform(self):
        for mac, var, sock in ((False, "/var/lib/hearth", "/run/hearth.sock"),
                               (True, "/var/db/hearth", "/var/db/hearth/sock/hearth.sock")):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac):
                self.assertEqual(paths.SOCK, paths.under_root(sock))
                self.assertEqual(paths.VAR, paths.under_root(var))
                self.assertEqual(paths.REQUEST_DIR, os.path.join(paths.VAR, "requests"))
                self.assertEqual(paths.PAUSE_FILE, os.path.join(paths.VAR, "pause"))
                self.assertEqual(paths.HEALTH_FILE, os.path.join(paths.VAR, "health.json"))

    def test_steps_for_every_action_on_both_platforms(self):
        brew = "/opt/homebrew/bin/brew"
        as_test = ["as", "test"]
        notice = [["env", "CRESSET_CONFIG=" + paths.CRESSET_CONFIG, "python3",
                   os.path.join(paths.LIB, "cresset_notify.py"), "send",
                   "--sender", "hearth", "--title", "Help wanted on this computer",
                   "--description", "hello", "--severity", "warning",
                   "--component", "hearth", "--class", "help-wanted"]]
        update_hermes = [as_test + ["hermes", "update", "--no-backup", "--yes"],
                         as_test + [os.path.join(paths.LIB, "place-desktop.sh")]]
        restart = [["shutdown", "-r", "+1", "Hearth restart in one minute"]]
        run = [["/bin/sh", "-c", "id"]]
        install_brew = [as_test + [brew, "install", "firefox"]]
        cases = [
            ("diag.disk", {}, [["df", "-h", "-x", "tmpfs", "-x", "devtmpfs"]], [["df", "-h"]]),
            ("diag.uptime", {}, [["uptime"]], [["uptime"]]),
            ("diag.journal", {"lines": "010"}, [["journalctl", "-p", "warning", "-n", "010", "--no-pager"]],
             [["sh", "-c", "log show --last 1h --style compact --predicate 'messageType >= 16' | tail -n \"$1\"",
               "hearth", "10"]]),
            ("diag.network", {}, [["ip", "-brief", "address"], ["ip", "route"], ["ping", "-c", "2", "-W", "2", "1.1.1.1"]],
             [["ifconfig", "-a"], ["netstat", "-rn", "-f", "inet"], ["ping", "-c", "2", "-t", "2", "1.1.1.1"]]),
            ("diag.services", {}, [["systemctl", "--failed", "--no-pager"]],
             [["sh", "-c", "launchctl list | awk 'NR > 1 && $2 != 0'"]]),
            ("diag.updates", {}, [["rpm-ostree", "status"], ["flatpak", "remote-ls", "--updates"]],
             [["softwareupdate", "--list"], as_test + [brew, "outdated"]]),
            ("diag.os", {}, [["cat", "/etc/os-release"], ["uname", "-r"]], [["sw_vers"], ["uname", "-r"]]),
            ("diag.games", {}, [["sh", "-c", system.GAMES_REPORT]],
             [["printf", "%s\\n", "No game helper is installed on this Mac."]]),
            ("notify.admin", {"message": "hello"}, notice, notice),
            ("update.os", {}, [["rpm-ostree", "upgrade"]], [["softwareupdate", "--install", "--recommended"]]),
            ("update.flatpak", {}, [["flatpak", "update", "-y", "--noninteractive"]], None),
            ("update.brew", {}, None, [as_test + [brew, "update"], as_test + [brew, "upgrade"]]),
            ("update.hermes", {}, update_hermes, update_hermes),
            ("install.flatpak", {"app": "org.mozilla.firefox"},
             [["flatpak", "install", "-y", "--noninteractive", "flathub", "org.mozilla.firefox"]], None),
            ("install.brew", {"name": "firefox"}, None, install_brew),
            ("install.package", {"name": "firefox"}, [["rpm-ostree", "install", "--idempotent", "firefox"]], install_brew),
            ("system.restart", {}, restart, restart),
            ("run", {"command": "id"}, run, run),
        ]
        self.assertEqual({action for action, *_ in cases}, policy.KNOWN_ACTIONS)
        for action, args, linux, mac in cases:
            for is_mac, manager, expected in ((False, "rpm-ostree", linux), (True, brew, mac)):
                with self.subTest(mac=is_mac, action=action), patch.object(system, "IS_MAC", is_mac), \
                        patch.object(system, "package_manager", return_value=manager), \
                        patch.object(system, "user_uid", return_value=501), \
                        patch.object(system.shutil, "which", return_value="/usr/sbin/softwareupdate"), \
                        patch.object(system, "as_user", side_effect=lambda user, argv: ["as", user] + argv):
                    config = {"primary_user": "test", "brew_user": "test"}
                    self.assertEqual(actions.steps_for(action, args, config), expected)

    def test_hermes_update_keeps_its_status_when_placement_fails(self):
        config = {"primary_user": "test"}
        updated = SimpleNamespace(returncode=0, stdout="updated", stderr="")
        failed = SimpleNamespace(returncode=1, stdout="", stderr="failed")
        for mac, home in ((False, "/home/test"), (True, "/var/test-home")):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac), \
                    patch.object(system, "user_home", return_value=home):
                update, placement = actions.steps_for("update.hermes", {}, config)
                for failure in (failed, FileNotFoundError(), subprocess.TimeoutExpired(placement, 3600)):
                    run = Mock(side_effect=[updated, failure])
                    result = actions.execute("update.hermes", {}, config, run=run)
                    self.assertEqual((result["ok"], result["exit"], result["reason"]), (True, 0, None))
                    self.assertEqual([entry.args[0] for entry in run.call_args_list], [update, placement])
                for failure, status in ((failed, 1), (FileNotFoundError(), 127)):
                    run = Mock(side_effect=[failure])
                    result = actions.execute("update.hermes", {}, config, run=run)
                    self.assertEqual((result["ok"], result["exit"], result["reason"]),
                                     (False, status, "exit " + str(status)))
                    self.assertEqual([entry.args[0] for entry in run.call_args_list], [update])

    def test_brew_user_selection(self):
        brew = "/opt/homebrew/bin/brew"
        for overrides, prefix_uid, owner in (
            ({"brew_user": "admin"}, 502, "admin"),
            ({"brew_user": "admin"}, 501, "admin"),
            ({}, 501, "standard"),
            ({}, 502, None),
            ({}, 0, None),
            ({"brew_user": ""}, 501, None),
            ({"brew_user": "root"}, 501, None),
            ({"brew_user": "missing"}, 501, None),
        ):
            with self.subTest(overrides=overrides, prefix_uid=prefix_uid), \
                    patch.object(system, "IS_MAC", True), \
                    patch.object(system, "package_manager", return_value=brew), \
                    patch.object(system, "user_uid", side_effect={"standard": 501, "admin": 502, "root": 0}.get), \
                    patch.object(system.os, "stat", return_value=SimpleNamespace(st_uid=prefix_uid)), \
                    patch.object(system, "as_user", side_effect=lambda user, argv: ["as", user] + argv):
                config = {"primary_user": "standard", **overrides}
                for action in system.BREW_ACTIONS:
                    if owner:
                        steps = actions.steps_for(action, {"name": "example"}, config)
                        brew_steps = steps[1:] if action == "diag.updates" else steps
                        self.assertTrue(brew_steps)
                        self.assertTrue(all(step[:3] == ["as", owner, brew] for step in brew_steps))
                    else:
                        run = Mock()
                        result = actions.execute(action, {"name": "example"}, config, run=run)
                        self.assertEqual(result, {"ok": False, "exit": None, "reason": "unsupported",
                                                  "output": "This action needs Homebrew and a Homebrew owner.", "lines": 1})
                        run.assert_not_called()
                self.assertEqual(actions.steps_for("update.hermes", {}, config),
                                 [["as", "standard", "hermes", "update", "--no-backup", "--yes"],
                                  ["as", "standard", os.path.join(paths.LIB, "place-desktop.sh")]])

    def test_legacy_intel_brew_owner(self):
        brew = "/usr/local/bin/brew"
        for has_prefix, path in ((True, "/usr/local/Homebrew"), (False, brew)):
            with self.subTest(path=path), patch.object(system, "IS_MAC", True), \
                    patch.object(system, "user_uid", return_value=501), \
                    patch.object(system.os.path, "isdir", return_value=has_prefix), \
                    patch.object(system.os, "stat", return_value=SimpleNamespace(st_uid=501)) as stat:
                self.assertEqual(system.brew_user({"primary_user": "test"}, brew), "test")
                stat.assert_called_once_with(path)

    def test_missing_mac_tools(self):
        with patch.object(system, "IS_MAC", True), patch.object(system.platform, "machine", return_value="arm64"), \
                patch.object(system.shutil, "which", return_value=None):
            for action, args in (("update.os", {}), ("update.brew", {}), ("install.brew", {"name": "firefox"}),
                                 ("install.package", {"name": "firefox"})):
                with self.subTest(action=action):
                    self.assertEqual(actions.execute(action, args, {"primary_user": "test"})["reason"], "unsupported")
            self.assertEqual(actions.steps_for("diag.updates", {}, {"primary_user": "test"}),
                             [["softwareupdate", "--list"]])

    def test_managed_warp_preserves_team_and_unknown_registrations(self):
        installer = (ROOT / "installer" / "install-macos.sh").read_text(encoding="utf-8")
        helper = installer.split("\nenroll_warp() {\n", 1)[1].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        cli = "/Applications/Cloudflare WARP.app/Contents/Resources/warp-cli"
        for registration, status, org, elapsed in (
            (b"Account type: Team\nOrganization: testteam\n", b"Status update: Connected\n", "testteam", 0),
            (b"Account type: Team\nOrganization: testteam\n", b"Status update: Disconnected\n", "testteam", 30),
            (b"Account type: Team\nOrganization: otherteam\n", b"Status update: Connected\n", "otherteam", 0),
            (b"Account type: Free\nOrganization: invalid test-only-secret\n", b"Status update: Disconnected\n", "unavailable", 30),
        ):
            with self.subTest(org=org, status=status):
                output = io.StringIO()
                now = 0

                def sleep(seconds):
                    nonlocal now
                    now += seconds

                def warp(argv, **kwargs):
                    command = tuple(argv[2:])
                    content = {("registration", "show"): registration, ("status",): status}.get(command, b"")
                    return SimpleNamespace(returncode=0, stdout=content)

                with patch("sys.argv", ["-", cli, "testteam"]), patch("subprocess.run", side_effect=warp) as run, \
                        patch("time.monotonic", side_effect=lambda: now), patch("time.sleep", side_effect=sleep), \
                        redirect_stdout(output):
                    exec(helper, {})

                self.assertEqual(now, elapsed)
                commands = [invocation.args[0] for invocation in run.call_args_list]
                self.assertIn([cli, "--accept-tos", "connect"], commands)
                self.assertNotIn([cli, "--accept-tos", "registration", "delete"], commands)
                self.assertEqual(commands[-1], [cli, "--accept-tos", "registration", "show"])
                self.assertIn(f"Organization: {org}\n", output.getvalue())
                self.assertNotIn("test-only-secret", output.getvalue())
                self.assertEqual("skipped registration delete" in output.getvalue(), org == "unavailable")
                self.assertEqual("and connected" in output.getvalue(), org == "testteam" and elapsed == 0)
                self.assertEqual("turn on the connection" in output.getvalue(), org == "testteam" and elapsed == 30)
                self.assertEqual("enroll in the requested team" in output.getvalue(), org != "testteam")

    def test_brew_approval_and_descriptions(self):
        self.assertIsNone(policy.validate_args("update.brew", {}))
        self.assertIsNotNone(policy.validate_args("update.brew", {"name": "firefox"}))
        self.assertEqual(policy.evaluate(policy.DEFAULT_POLICY, "update.brew", {}, 0).kind, "auto")
        for name, expected in (("firefox", "auto"), ("example", "ask")):
            args = {"name": name}
            self.assertIsNone(policy.validate_args("install.brew", args))
            self.assertEqual(policy.evaluate(policy.DEFAULT_POLICY, "install.brew", args, 0).kind, expected)
            self.assertEqual(core.describe("install.brew", args), "install " + name + " with Homebrew")
        self.assertIsNotNone(policy.validate_args("install.brew", {"name": "--cask"}))
        self.assertEqual(WHAT["update.brew"], "update Homebrew apps and packages")

    def test_skill_platforms(self):
        for name, mac in (("family-helper", True), ("hearth", True), ("linux-gaming", False)):
            header = (ROOT / "hermes-skill" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(system.skill_supports(header, "macos"), mac)
            self.assertTrue(system.skill_supports(header, "linux"))
        self.assertTrue(system.skill_supports("---\nname: sample\n---\nplatforms: [linux]", "macos"))
        self.assertTrue(system.skill_supports("---\nplatforms:\n  - linux\n  - macos\n---", "macos"))
        self.assertFalse(system.skill_supports("---\nplatforms: [linux]\n---", "macos"))
