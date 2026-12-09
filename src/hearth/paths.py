import os

from .system import IS_MAC

ROOT = os.environ.get("HEARTH_ROOT", "")


def under_root(path):
    if not ROOT:
        return path
    return os.path.join(ROOT, path.lstrip("/"))


ETC = under_root("/etc/hearth")
VAR = under_root("/var/db/hearth" if IS_MAC else "/var/lib/hearth")
LOG = under_root("/var/log/hearth")
SOCK = under_root("/var/db/hearth/sock/hearth.sock" if IS_MAC else "/run/hearth.sock")
LIB = under_root("/usr/local/lib/hearth")

CONFIG_FILE = os.path.join(ETC, "config.json")
POLICY_FILE = os.path.join(ETC, "policy.json")
CRESSET_CONFIG = os.path.join(ETC, "cresset.json")
REQUEST_DIR = os.path.join(VAR, "requests")
PAUSE_FILE = os.path.join(VAR, "pause")
HEALTH_FILE = os.path.join(VAR, "health.json")
ACTIVITY_LOG = os.path.join(LOG, "activity.log")
ACTION_LOG = os.path.join(LOG, "actions.jsonl")
