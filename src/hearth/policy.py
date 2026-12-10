import copy
import json
import os
import re

DEFAULT_POLICY = {
    "version": 1,
    "auto_actions": [
        "diag.disk",
        "diag.uptime",
        "diag.journal",
        "diag.network",
        "diag.services",
        "diag.updates",
        "diag.os",
        "diag.games",
        "notify.admin",
        "update.os",
        "update.flatpak",
        "update.brew",
        "update.hermes",
    ],
    "vetted_installs": {
        "flatpak": [
            "org.mozilla.firefox",
            "com.google.Chrome",
            "us.zoom.Zoom",
            "org.videolan.VLC",
            "org.libreoffice.LibreOffice",
            "com.discordapp.Discord",
        ],
        "brew": ["firefox", "google-chrome", "zoom", "vlc", "libreoffice", "discord"],
    },
    "restart_window": {"start": "02:00", "end": "05:00"},
    "self_approve": True,
    "never_self_approve": [
        "run",
        "install.remote_tool",
        "security.change",
        "account.change",
        "password.change",
        "hearth.disable",
        "hearth.remove",
    ],
}

ARG_RULES = {
    "diag.journal": {"lines": r"[0-9]{1,3}"},
    "notify.admin": {"message": r"[^\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]{1,500}"},
    "install.flatpak": {"app": r"[A-Za-z0-9][A-Za-z0-9_.-]{2,119}"},
    "install.package": {"name": r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,79}"},
    "install.brew": {"name": r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,79}"},
    "update.brew": {},
    "run": {"command": r"[^\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]{1,2000}"},
}

KNOWN_ACTIONS = {
    "diag.disk",
    "diag.uptime",
    "diag.journal",
    "diag.network",
    "diag.services",
    "diag.updates",
    "diag.os",
    "diag.games",
    "notify.admin",
    "update.os",
    "update.flatpak",
    "update.brew",
    "update.hermes",
    "install.flatpak",
    "install.brew",
    "install.package",
    "system.restart",
    "run",
}


class Decision:
    def __init__(self, kind, self_approvable=True, why=""):
        self.kind = kind
        self.self_approvable = self_approvable
        self.why = why


# Names that earlier versions used for an action. Requests and saved policy files that still use one keep working.
ACTION_ALIASES = {"notify.aaron": "notify.admin"}


def canonical(action):
    return ACTION_ALIASES.get(action, action) if isinstance(action, str) else action


def load_policy(path):
    policy = copy.deepcopy(DEFAULT_POLICY)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            policy.update(json.load(handle))
    except FileNotFoundError:
        pass
    for key in ("auto_actions", "never_self_approve"):
        if isinstance(policy.get(key), list):
            policy[key] = [canonical(name) for name in policy[key]]
    return policy


def validate_args(action, args):
    if not isinstance(action, str) or action not in KNOWN_ACTIONS:
        return "unknown action"
    rules = ARG_RULES.get(action, {})
    if not isinstance(args, dict):
        return "args must be an object"
    for key in args:
        if key not in rules:
            return "unexpected argument " + str(key)[:40]
    for key, pattern in rules.items():
        value = args.get(key)
        if key not in args:
            if action == "diag.journal" and key == "lines":
                continue
            return "missing argument " + key
        if not isinstance(value, str) or not re.fullmatch(pattern, value, re.S):
            return "bad value for " + key
        if action == "diag.journal" and not 1 <= int(value) <= 500:
            return "lines must be 1 to 500"
    return None


def minutes(clock):
    hours, mins = clock.split(":")
    return int(hours) * 60 + int(mins)


def in_window(window, now_minutes):
    start = minutes(window["start"])
    end = minutes(window["end"])
    if start <= end:
        return start <= now_minutes < end
    return now_minutes >= start or now_minutes < end


def evaluate(policy, action, args, now_minutes):
    if action not in KNOWN_ACTIONS:
        return Decision("deny", False, "unknown action")
    if action == "run" or action in policy["never_self_approve"]:
        return Decision("ask", False)
    if action in policy["auto_actions"]:
        return Decision("auto")
    if action == "install.flatpak" and args.get("app") in policy["vetted_installs"].get("flatpak", []):
        return Decision("auto")
    if action == "install.brew" and args.get("name") in policy["vetted_installs"].get("brew", []):
        return Decision("auto")
    if action == "system.restart" and in_window(policy["restart_window"], now_minutes):
        return Decision("auto")
    return Decision("ask", policy.get("self_approve", True) is True)
