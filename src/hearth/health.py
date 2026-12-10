import json
import os
import time
from urllib.parse import urlsplit

from . import notify, paths, store, system
from .strings import TEXT

ALERT_AFTER_SECONDS = 1800
HEARTBEAT_EVERY_SECONDS = 86400
STALE_POLL_SECONDS = 600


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


def track_poll(engine, state, outcome, now):
    state["last_poll"] = {
        "time": now,
        "checked": outcome.get("checked", 0),
        "settled": outcome.get("settled", 0),
        "error": outcome.get("error"),
    }
    device = engine.device
    if outcome.get("error"):
        since = state.get("error_since") or now
        state["error_since"] = since
        if now - since >= ALERT_AFTER_SECONDS and not state.get("alerted"):
            result = engine.notifier.send(
                engine.sender,
                TEXT["unreachable_title"].format(device=device),
                TEXT["unreachable_body"].format(device=device, minutes=int((now - since) // 60)),
                severity="warning",
                fingerprint="hearth-unreachable-" + device,
            )
            if notify.sent_ok(result):
                state["alerted"] = True
    else:
        if state.get("alerted"):
            engine.notifier.send(
                engine.sender,
                TEXT["recovered_title"].format(device=device),
                TEXT["recovered_body"].format(device=device),
                severity="info",
                fingerprint="hearth-unreachable-" + device,
            )
        state.pop("error_since", None)
        state["alerted"] = False


def track(engine, outcome, now):
    state = load()
    if outcome is not None:
        track_poll(engine, state, outcome, now)
    if now - state.get("heartbeat", 0) >= HEARTBEAT_EVERY_SECONDS:
        body = TEXT["heartbeat_body"].format(pending=len(store.pending()))
        if outcome is not None:
            body += " " + TEXT["heartbeat_poll"].format(poll_age="under a minute")
        result = engine.notifier.send(
            engine.sender,
            TEXT["heartbeat_title"].format(device=engine.device),
            body,
            severity="transactional",
            fingerprint="hearth-heartbeat-" + engine.device,
        )
        if notify.sent_ok(result):
            state["heartbeat"] = now
    save(state)


def relay_checks(state, now):
    if not notify.adapter_present():
        return [("fail", TEXT["doctor_relay_adapter"])]
    lines = []
    try:
        with open(paths.CRESSET_CONFIG, "r", encoding="utf-8") as handle:
            settings = json.load(handle)
    except (OSError, ValueError):
        settings = None
    if not isinstance(settings, dict):
        lines.append(("fail", TEXT["doctor_relay_config"]))
    else:
        try:
            parts = urlsplit(str(settings.get("url", "")))
            url_ok = (parts.hostname and parts.username is None and not parts.query and not parts.fragment
                      and (parts.scheme == "https"
                           or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1"))))
        except ValueError:
            url_ok = False
        token_ok = False
        try:
            token_ok = os.path.getsize(settings["secret_command"][1]) > 0
        except (OSError, KeyError, IndexError, TypeError):
            pass
        if not url_ok:
            lines.append(("fail", TEXT["doctor_relay_url"]))
        elif not token_ok:
            lines.append(("fail", TEXT["doctor_token_missing"]))
        else:
            lines.append(("ok", TEXT["doctor_relay_ok"]))
    poll = state.get("last_poll")
    if not poll:
        lines.append(("warn", TEXT["doctor_poll_none"]))
    else:
        age = now - poll.get("time", 0)
        if poll.get("error"):
            lines.append(("fail", TEXT["doctor_poll_error"].format(age=age_text(age))))
        elif age > STALE_POLL_SECONDS:
            lines.append(("warn", TEXT["doctor_poll_stale"].format(age=age_text(age))))
        else:
            lines.append(("ok", TEXT["doctor_poll_ok"].format(age=age_text(age))))
    return lines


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
    relay = notify.configured()
    command = notify.command_from(engine.config)
    if "notify_command" in engine.config:
        problem = "doctor_hook_invalid" if command is None else notify.executable_problem(command[0])
        if problem:
            lines.append(("warn", TEXT[problem]))
            command = None
    if relay or command:
        state = load()
        if relay:
            lines.extend(relay_checks(state, now))
        beat = state.get("heartbeat")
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
