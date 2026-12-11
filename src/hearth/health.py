import json
import os
import time

from . import notify, paths, store, system
from .strings import TEXT

HEARTBEAT_EVERY_SECONDS = 86400


def load():
    try:
        with open(paths.HEALTH_FILE, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save(state):
    store.ensure_dirs()
    temp = paths.HEALTH_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.chmod(temp, 0o600)
    os.replace(temp, paths.HEALTH_FILE)


def age_text(seconds):
    seconds = max(0, int(seconds))
    if seconds < 90:
        return "under a minute"
    if seconds < 5400:
        return str(seconds // 60) + " minutes"
    if seconds < 172800:
        return str(seconds // 3600) + " hours"
    return str(seconds // 86400) + " days"


def heartbeat(engine, now):
    if notify.command_from(engine.config) is None:
        return
    previous = load().get("heartbeat", 0)
    if now - previous < HEARTBEAT_EVERY_SECONDS:
        return
    result = engine.notifier.send(
        TEXT["heartbeat_title"].format(device=engine.device),
        TEXT["heartbeat_body"].format(pending=len(store.pending())),
    )
    if notify.sent_ok(result):
        save({"heartbeat": now})


def checks(engine, now):
    """Plain-language health lines as (level, text) pairs, level being ok, warn, or fail."""
    lines = [("ok", TEXT["doctor_running"].format(device=engine.device))]
    until = store.read_pause(now)
    if until is None:
        lines.append(("ok", TEXT["doctor_not_paused"]))
    else:
        lines.append(("warn", TEXT["doctor_paused"].format(
            until="you resume it" if until == 0 or until is True else time.strftime("%H:%M", time.localtime(until)))))
    if system.group_exists("hearth"):
        lines.append(("ok", TEXT["doctor_group_ok"]))
    else:
        lines.append(("warn", TEXT["doctor_group_missing"]))
    command = notify.command_from(engine.config)
    if "notify_command" in engine.config:
        problem = "doctor_hook_invalid" if command is None else notify.executable_problem(command[0])
        if problem:
            lines.append(("warn", TEXT[problem]))
            command = None
    if command:
        beat = load().get("heartbeat")
        if not beat:
            lines.append(("warn", TEXT["doctor_heartbeat_none"]))
        else:
            age = now - beat
            level = "ok" if age < HEARTBEAT_EVERY_SECONDS * 2 else "warn"
            key = "doctor_heartbeat_ok" if level == "ok" else "doctor_heartbeat_stale"
            lines.append((level, TEXT[key].format(age=age_text(age))))
    waiting = len(store.pending())
    lines.append(("ok" if waiting == 0 else "warn", TEXT["doctor_pending"].format(count=waiting)))
    return lines
