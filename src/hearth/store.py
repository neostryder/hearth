import json
import os
import re
import time
import uuid
from contextlib import contextmanager

from . import paths, policy, system

ID_PATTERN = re.compile(r"[0-9a-f]{10}")


def ensure_dirs():
    os.makedirs(paths.REQUEST_DIR, mode=0o700, exist_ok=True)
    os.makedirs(paths.LOG, mode=0o755, exist_ok=True)
    os.makedirs(paths.VAR, mode=0o755, exist_ok=True)


@contextmanager
def locked():
    ensure_dirs()
    fd = os.open(os.path.join(paths.VAR, "requests.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        system.lock_file(fd)
        yield
    finally:
        os.close(fd)


def new_id():
    return uuid.uuid4().hex[:10]


def valid_id(request_id):
    return isinstance(request_id, str) and ID_PATTERN.fullmatch(request_id) is not None


def request_path(request_id):
    return os.path.join(paths.REQUEST_DIR, request_id + ".json")


def save(request):
    ensure_dirs()
    path = request_path(request["id"])
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(request, handle, indent=2, sort_keys=True)
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def load(request_id):
    if not valid_id(request_id):
        return None
    try:
        with open(request_path(request_id), "r", encoding="utf-8") as handle:
            item = json.load(handle)
    except FileNotFoundError:
        return None
    if item and "action" in item:
        item["action"] = policy.canonical(item["action"])
    return item


def all_requests():
    ensure_dirs()
    found = []
    for name in sorted(os.listdir(paths.REQUEST_DIR)):
        if name.endswith(".json"):
            request = load(name[:-5])
            if request:
                found.append(request)
    return found


def pending():
    return [item for item in all_requests() if item["state"] == "pending"]


def stamp(now):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(now))


def activity(line, now=None):
    ensure_dirs()
    now = time.time() if now is None else now
    with open(paths.ACTIVITY_LOG, "a", encoding="utf-8") as handle:
        handle.write(stamp(now) + "  " + line + "\n")
    os.chmod(paths.ACTIVITY_LOG, 0o644)


def record(event, now=None):
    ensure_dirs()
    now = time.time() if now is None else now
    event = dict(event, ts=int(now))
    with open(paths.ACTION_LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")
    os.chmod(paths.ACTION_LOG, 0o640)


def tail(path, count):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().splitlines()[-count:]
    except FileNotFoundError:
        return []


def read_pause(now):
    try:
        with open(paths.PAUSE_FILE, "r", encoding="utf-8") as handle:
            until = int(handle.read().strip() or "0")
    except (FileNotFoundError, ValueError):
        return None
    if until and until <= now:
        return None
    return until


def set_pause(until):
    ensure_dirs()
    temp = paths.PAUSE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        handle.write(str(int(until)))
    os.chmod(temp, 0o644)
    os.replace(temp, paths.PAUSE_FILE)


def clear_pause():
    try:
        os.remove(paths.PAUSE_FILE)
    except FileNotFoundError:
        pass
