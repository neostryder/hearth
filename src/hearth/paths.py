import os

from . import system

ROOT = os.environ.get("HEARTH_ROOT", "")


def under_root(path):
    if not ROOT:
        return path
    return os.path.join(ROOT, path.lstrip("/"))


ETC = under_root("/etc/hearth")
LOG = under_root("/var/log/hearth")
LIB = under_root("/usr/local/lib/hearth")

CONFIG_FILE = os.path.join(ETC, "config.json")
POLICY_FILE = os.path.join(ETC, "policy.json")
CRESSET_CONFIG = os.path.join(ETC, "cresset.json")
ACTIVITY_LOG = os.path.join(LOG, "activity.log")
ACTION_LOG = os.path.join(LOG, "actions.jsonl")

_VAR_FILES = {"REQUEST_DIR": "requests", "PAUSE_FILE": "pause", "HEALTH_FILE": "health.json"}


def __getattr__(name):
    if name == "SOCK":
        return under_root("/var/db/hearth/sock/hearth.sock" if system.IS_MAC else "/run/hearth.sock")
    if name == "VAR" or name in _VAR_FILES:
        var = under_root("/var/db/hearth" if system.IS_MAC else "/var/lib/hearth")
        return var if name == "VAR" else os.path.join(var, _VAR_FILES[name])
    raise AttributeError(name)
