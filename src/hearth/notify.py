import os
import subprocess
import sys

from . import paths, system

COMMAND_TIMEOUT = 5


def kit_path():
    return os.path.join(paths.LIB, "cresset_notify.py")


def configured():
    return os.path.isfile(paths.CRESSET_CONFIG)


def call(arguments, run=subprocess.run):
    if not configured() or not os.path.isfile(kit_path()):
        return None
    env = dict(os.environ, CRESSET_CONFIG=paths.CRESSET_CONFIG)
    try:
        result = run(
            [sys.executable, "-s", kit_path()] + arguments,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=40,
            env=env,
            creationflags=system.NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"exit": -1}
    return {"exit": result.returncode}


def command_from(config):
    command = config.get("notify_command")
    if (isinstance(command, list) and command
            and all(isinstance(arg, str) and "\0" not in arg for arg in command)
            and os.path.isabs(command[0])):
        try:
            for arg in command:
                arg.encode("utf-8")
        except UnicodeEncodeError:
            return None
        return command
    return None


class Notifier:
    def __init__(self, config, run=subprocess.run):
        self.command = command_from(config)
        self.run = run

    def deliver(self, arguments, message):
        outcome = call(arguments, run=self.run)
        if sent_ok(outcome) or self.command is None:
            return outcome
        try:
            result = self.run(self.command + [message], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              shell=False, cwd="/", timeout=COMMAND_TIMEOUT, creationflags=system.NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {"exit": -1}
        return {"exit": result.returncode}

    def send(self, sender, title, description, severity="info", fingerprint=None, event_class="helper"):
        arguments = [
            "send",
            "--sender", sender,
            "--title", title[:120],
            "--description", description[:1000],
            "--severity", severity,
            "--component", "hearth",
            "--class", event_class,
        ]
        if fingerprint:
            arguments += ["--fingerprint", fingerprint]
        return self.deliver(arguments, title + "\n" + description)

    def ask(self, sender, title, description, ref):
        arguments = [
            "ask",
            "--sender", sender,
            "--title", title[:120],
            "--description", description[:1000],
            "--project", "hearth",
            "--option", "approve=Approve",
            "--option", "deny=Deny",
            "--ref", ref,
        ]
        return self.deliver(arguments, title + "\nRequest ID: " + ref.rsplit(":", 1)[-1] + "\n" + description)


def sent_ok(result):
    return result is not None and result.get("exit") == 0
