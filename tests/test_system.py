import os
import socket
import struct
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import sandbox  # noqa: E402

from hearth import actions, core, paths, policy, system  # noqa: E402
from hearth.strings import WHAT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class SystemTests(unittest.TestCase):
    def test_peer_credentials(self):
        for mac, layout, fields, level, option in (
            (False, "3i", (321, 502, 20), socket.SOL_SOCKET, 17),
            (True, "IIh16I", (0, 502, 1, 20) + (0,) * 15, 0, 1),
        ):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac), \
                    patch.object(socket, "SO_PEERCRED", 17, create=True):
                connection = Mock()
                connection.getsockopt.return_value = struct.pack(layout, *fields)
                self.assertEqual(system.peer_uid(connection), 502)
                connection.getsockopt.assert_called_once_with(level, option, struct.calcsize(layout))

    def test_as_user(self):
        for mac, home, expected in (
            (False, "/home/test", ["runuser", "-u", "test", "--", "env", "HOME=/home/test",
                                   "PATH=/home/test/.local/bin:/usr/local/bin:/usr/bin:/bin"]),
            (True, "/Users/test", ["/usr/bin/sudo", "-n", "-u", "test", "-H", "env", "HOME=/Users/test",
                                   "PATH=/opt/homebrew/bin:/usr/local/bin:/Users/test/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"]),
        ):
            with self.subTest(mac=mac), patch.object(system, "IS_MAC", mac), \
                    patch.object(system, "user_home", return_value=home):
                self.assertEqual(system.as_user("test", ["hermes", "update"]), expected + ["hermes", "update"])

    def test_steps_for_every_action_on_both_platforms(self):
        brew = "/opt/homebrew/bin/brew"
        as_test = ["as", "test"]
        notice = [["env", "CRESSET_CONFIG=" + paths.CRESSET_CONFIG, "python3",
                   os.path.join(paths.LIB, "cresset_notify.py"), "send",
                   "--sender", "hearth", "--title", "Help wanted on this computer",
                   "--description", "hello", "--severity", "warning",
                   "--component", "hearth", "--class", "help-wanted"]]
        update_hermes = [as_test + ["hermes", "update", "--no-backup", "--yes"]]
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
            ("notify.aaron", {"message": "hello"}, notice, notice),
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
                        patch.object(system.shutil, "which", return_value="/usr/sbin/softwareupdate"), \
                        patch.object(system, "as_user", side_effect=lambda user, argv: ["as", user] + argv):
                    self.assertEqual(actions.steps_for(action, args, {"primary_user": "test"}), expected)

    def test_missing_mac_tools(self):
        with patch.object(system, "IS_MAC", True), patch.object(system.shutil, "which", return_value=None):
            for action, args in (("update.os", {}), ("update.brew", {}), ("install.brew", {"name": "firefox"}),
                                 ("install.package", {"name": "firefox"})):
                with self.subTest(action=action):
                    self.assertEqual(actions.execute(action, args, {"primary_user": "test"})["reason"], "unsupported")
            self.assertEqual(actions.steps_for("diag.updates", {}, {"primary_user": "test"}),
                             [["softwareupdate", "--list"]])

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
