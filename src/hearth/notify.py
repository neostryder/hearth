import os
import stat
import subprocess
from collections import deque
from pathlib import PurePosixPath

from . import system

COMMAND_TIMEOUT = 5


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

    def send(self, title, description):
        if self.command is None:
            return None
        if executable_problem(self.command[0]):
            return {"exit": -1}
        try:
            result = self.run(self.command + [title + "\n" + description], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              shell=False, cwd="/", timeout=COMMAND_TIMEOUT, creationflags=system.NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {"exit": -1}
        return {"exit": result.returncode}


def sent_ok(result):
    return result is not None and result.get("exit") == 0
