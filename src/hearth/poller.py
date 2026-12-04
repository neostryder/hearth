import json
import os
import urllib.request

from . import notify, paths, store

TIMEOUT_SECONDS = 10
LIST_LIMIT = 200


def read_settings():
    try:
        with open(paths.CRESSET_CONFIG, "r", encoding="utf-8") as handle:
            settings = json.load(handle)
        token_path = settings["secret_command"][1]
        with open(token_path, "r", encoding="utf-8") as handle:
            return settings["url"].rstrip("/"), handle.read().strip()
    except (OSError, KeyError, IndexError, ValueError):
        return None


def fetch_decisions():
    settings = read_settings()
    if settings is None:
        return None
    url, token = settings
    request = urllib.request.Request(
        url + "/v1/decisions?limit=" + str(LIST_LIMIT),
        headers={"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": "hearth-device/1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response).get("decisions", [])
    except (OSError, ValueError):
        return None


def reference(device, request_id):
    return "hearth:" + device + ":" + request_id


def poll(engine, fetch=fetch_decisions, drain=True):
    if drain and notify.configured():
        notify.call(["drain", "--sender", engine.sender])
    waiting = store.pending()
    if not waiting:
        return {"checked": 0, "settled": 0}
    decisions = fetch()
    if decisions is None:
        return {"checked": len(waiting), "settled": 0, "error": "no answer from Cresset"}
    by_ref = {item.get("external_ref"): item for item in decisions}
    settled = 0
    for item in waiting:
        decision = by_ref.get(reference(engine.device, item["id"]))
        if decision is None:
            continue
        state = decision.get("state")
        now = engine.clock()
        if state == "answered" and decision.get("option_id") == "approve":
            result = engine.op_approve({"id": item["id"]}, 0, now)
        elif state == "dismissed" or (state == "answered" and decision.get("option_id") == "deny"):
            result = engine.op_deny({"id": item["id"]}, 0, now)
        else:
            continue
        if result.get("ok"):
            settled += 1
    return {"checked": len(waiting), "settled": settled}
