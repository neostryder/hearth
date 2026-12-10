import os
import stat
import subprocess
import sys
from collections import deque
from pathlib import PurePosixPath

from . import paths, system

COMMAND_TIMEOUT = 5


def kit_path():
    return os.path.join(paths.LIB, "cresset_notify.py")


def configured():
    return os.path.isfile(paths.CRESSET_CONFIG)


def adapter_present():
    return os.path.isfile(kit_path())


def call(arguments, run=subprocess.run):
    if not configured() or not adapter_present():
        return None
    env = dict(os.environ, CRESSET_CONFIG=paths.CRESSET_CONFIG)
    try:
        result = run(
            [sys.executable, "-I", "-B", kit_path()] + arguments,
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


def executable_problem(program):
    executable = PurePosixPath(program)
    if not executable.is_absolute():
        return "doctor_hook_unusable"
    parts = deque(executable.parts)
    parent = PurePosixPath(parts.popleft())
    links = 0
    try:
        root = os.lstat(parent)
        if not stat.S_ISDIR(root.st_mode) or root.st_uid != 0 or root.st_mode & 0o022:
            return "doctor_hook_unsafe"
        while parts:
            name = parts.popleft()
            if name == "..":
                parent = parent.parent
                continue
            path = parent / name
            info = os.lstat(path)
            if info.st_uid != 0:
                return "doctor_hook_unsafe"
            if stat.S_ISLNK(info.st_mode):
                # Every directory on the way through a link must be protected against replacement.
                links += 1
                if links > 40:
                    break
                target = PurePosixPath(os.readlink(path))
                names = target.parts
                if target.is_absolute():
                    parent = PurePosixPath(target.anchor)
                    names = names[1:]
                parts.extendleft(reversed(names))
                continue
            if info.st_mode & 0o022:
                return "doctor_hook_unsafe"
            if not parts:
                if stat.S_ISREG(info.st_mode) and os.access(program, os.X_OK):
                    return None
                break
            if not stat.S_ISDIR(info.st_mode):
                break
            parent = path
    except OSError:
        pass
    return "doctor_hook_unusable"


class Notifier:
    def __init__(self, config, run=subprocess.run):
        self.command = command_from(config)
        self.run = run

    def deliver(self, arguments, message):
        outcome = call(arguments, run=self.run)
        if sent_ok(outcome) or self.command is None:
            return outcome
        if executable_problem(self.command[0]):
            return {"exit": -1}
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
            "--description=" + description[:1000],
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
            "--description=" + description[:1000],
            "--project", "hearth",
            "--option", "approve=Approve",
            "--option", "deny=Deny",
            "--ref", ref,
        ]
        return self.deliver(arguments, title + "\nRequest ID: " + ref.rsplit(":", 1)[-1] + "\n" + description)


def sent_ok(result):
    return result is not None and result.get("exit") == 0
