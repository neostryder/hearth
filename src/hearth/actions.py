import os
import re
import subprocess

from . import notify, paths, policy, system
from .strings import TEXT

OUTPUT_LIMIT = 4000
SECRET_LINE = re.compile(r"token|secret|password|key\s*=|bearer|[a-z0-9+/_-]{32,}", re.I)
PAUSED_REASON = "remote help was paused"


def steps_for(action, args, config):
    if action == "diag.uptime":
        return [["uptime"]]
    if action == "update.hermes":
        user = config.get("primary_user")
        if not user:
            return None
        return [system.as_user(user, ["hermes", "update", "--no-backup", "--yes"]),
                system.as_user(user, [os.path.join(paths.LIB, "place-desktop.sh")])]
    if action == "system.restart":
        return [["shutdown", "-r", "+1", "Hearth restart in one minute"]]
    if action == "run":
        return [["/bin/sh", "-c", args["command"]]]
    if system.IS_MAC:
        return system.mac_steps(action, args, config)
    return system.linux_steps(action, args)


def is_busy(run=subprocess.run):
    for name in system.busy_processes():
        result = run(["pgrep", "-x", name], capture_output=True, text=True)
        if result.returncode == 0:
            return True
    return False


def redact_output(output):
    return "\n".join("[redacted]" if SECRET_LINE.search(line) else line
                     for line in output.splitlines())[-OUTPUT_LIMIT:]


def execute(action, args, config, run=subprocess.run, busy=is_busy, paused=lambda: False):
    action = policy.canonical(action)
    if action == "system.restart" and busy():
        return {"ok": False, "exit": None, "output": "", "reason": "busy", "lines": 0}
    if action == "notify.admin":
        if paused():
            return {"ok": False, "exit": None, "output": "", "reason": PAUSED_REASON, "lines": 0}
        device = config.get("device", "this computer")
        result = notify.Notifier(config, run=run).send(
            config.get("sender", "hearth"), "Help wanted on " + device, args["message"],
            severity="warning", event_class="help-wanted")
        message = "" if notify.sent_ok(result) else TEXT["notice_logged"]
        return {"ok": True, "exit": 0, "output": message, "reason": None, "lines": int(bool(message))}
    steps = steps_for(action, args, config)
    if steps is None:
        message = ""
        if system.IS_MAC and action in system.BREW_ACTIONS:
            message = "This action needs Homebrew and a Homebrew owner."
        return {"ok": False, "exit": None, "output": message, "reason": "unsupported", "lines": int(bool(message))}
    collected = []
    last = 0
    reason = None
    for index, argv in enumerate(steps):
        placing_desktop = action == "update.hermes" and index == 1
        if placing_desktop and last != 0:
            break
        if paused():
            if not placing_desktop:
                last = None
                reason = PAUSED_REASON
            break
        try:
            result = run(argv, capture_output=True, text=True, errors="replace", timeout=3600)
        except FileNotFoundError:
            collected.append(argv[0] + ": not installed")
            if not placing_desktop:
                last = 127
            continue
        except subprocess.TimeoutExpired:
            collected.append(argv[0] + ": timed out")
            if not placing_desktop:
                last = 124
            break
        except OSError:
            if not placing_desktop:
                raise
            collected.append("Could not run Hermes Desktop launcher placement")
            break
        collected.extend(text for text in (result.stdout, result.stderr) if text)
        if placing_desktop:
            continue
        last = result.returncode
        if result.returncode != 0 and not action.startswith("diag."):
            break
    if last is not None and last != 0:
        reason = "exit " + str(last)
    output = "\n".join(text.rstrip("\n") for text in collected)
    return {"ok": last == 0, "exit": last, "output": redact_output(output),
            "reason": reason,
            "lines": sum(len(text.splitlines()) for text in collected)}
