import json
import urllib.error
import urllib.parse
import urllib.request

from . import health, notify, paths, store

TIMEOUT_SECONDS = 10
LIST_LIMIT = 200


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "The notification relay redirect was refused.", headers, fp)


def read_settings():
    try:
        with open(paths.CRESSET_CONFIG, "r", encoding="utf-8") as handle:
            settings = json.load(handle)
        token_path = settings["secret_command"][1]
        with open(token_path, "r", encoding="utf-8") as handle:
            return settings["url"].rstrip("/"), handle.read().strip()
    except (OSError, KeyError, IndexError, ValueError, AttributeError, TypeError):
        return None


def fetch_decisions():
    settings = read_settings()
    if settings is None:
        return None
    url, token = settings
    try:
        parts = urllib.parse.urlsplit(url)
        if not parts.hostname or parts.username is not None or parts.query or parts.fragment:
            return None
        if parts.scheme == "https":
            opener = urllib.request.build_opener(NoRedirect())
        elif parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1"):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        else:
            return None
        request = urllib.request.Request(
            url + "/v1/decisions?limit=" + str(LIST_LIMIT),
            headers={"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": "hearth-device/1"},
        )
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            body = json.load(response)
        decisions = body.get("decisions") if isinstance(body, dict) else None
        if isinstance(decisions, list):
            return decisions
    except urllib.error.HTTPError as error:
        error.close()
        return None
    except (OSError, ValueError):
        return None


def reference(device, request_id):
    return "hearth:" + device + ":" + request_id


def poll(engine, fetch=fetch_decisions, drain=True):
    outcome = settle(engine, fetch, drain) if notify.configured() and notify.adapter_present() else None
    if outcome is not None:
        health.track(engine, outcome, engine.clock())
    else:
        command = notify.command_from(engine.config)
        if command and notify.executable_problem(command[0]) is None:
            now = engine.clock()
            engine.expire(now)
            health.track(engine, None, now)
    return outcome


def settle(engine, fetch, drain):
    engine.expire(engine.clock())
    if drain and notify.configured():
        notify.call(["drain", "--sender", engine.sender])
    waiting = store.pending()
    if not waiting:
        return {"checked": 0, "settled": 0}
    decisions = fetch()
    if decisions is None:
        return {"checked": len(waiting), "settled": 0, "error": "The notification relay did not answer."}
    by_ref = {item["external_ref"]: item for item in decisions
              if isinstance(item, dict) and isinstance(item.get("external_ref"), str)}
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
            result = engine.op_deny({"id": item["id"]}, 0, now, via_relay=True)
        else:
            continue
        if result.get("ok"):
            settled += 1
    return {"checked": len(waiting), "settled": settled}
