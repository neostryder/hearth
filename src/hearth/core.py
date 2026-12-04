import os
import pwd
import shutil
import subprocess
import sys
import time

from . import actions, notify as notify_module, paths, policy as policy_module, store
from .strings import TEXT, WHAT

EXPIRE_SECONDS = 86400
PAUSE_LIMIT = 7 * 86400
LOG_LIMIT = 200


def describe(action, args):
    template = WHAT.get(action, action)
    try:
        return template.format(**args)
    except (KeyError, IndexError):
        return template


def local_minutes(now):
    stamp = time.localtime(now)
    return stamp.tm_hour * 60 + stamp.tm_min


def until_text(until):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(until))


def user_name(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


class Core:
    def __init__(self, config, policy, notifier=notify_module, launch=None, clock=time.time,
                 run=subprocess.run, busy=actions.is_busy):
        self.config = config
        self.policy = policy
        self.notifier = notifier
        self.launch = launch or self.spawn
        self.clock = clock
        self.run = run
        self.busy = busy
        self.sender = config.get("sender") or "hearth-" + config.get("device", "device")
        self.device = config.get("device", "device")
        self.operations = {
            "ping": self.op_ping,
            "request": self.op_request,
            "status": self.op_status,
            "pending": self.op_pending,
            "approve": self.op_approve,
            "grant": self.op_grant,
            "deny": self.op_deny,
            "pause": self.op_pause,
            "resume": self.op_resume,
            "log": self.op_log,
        }

    def handle(self, message, peer_uid):
        if not isinstance(message, dict):
            return {"ok": False, "error": "bad message"}
        operation = self.operations.get(message.get("op"))
        if operation is None:
            return {"ok": False, "error": "unknown operation"}
        now = self.clock()
        self.expire(now)
        return operation(message, peer_uid, now)

    def expire(self, now):
        for item in store.pending():
            if now - item["ts"] > EXPIRE_SECONDS:
                item["state"] = "expired"
                store.save(item)
                store.activity(self.line(item, TEXT["expired"]), now)

    def who_label(self, item):
        return TEXT["who_" + item["who"]]

    def line(self, item, tail):
        asked = TEXT["asked"].format(who=self.who_label(item), what=describe(item["action"], item["args"]))
        return asked + " " + tail

    def view(self, item):
        return {
            "id": item["id"],
            "action": item["action"],
            "what": describe(item["action"], item["args"]),
            "state": item["state"],
            "who": item["who"],
            "self_approvable": item["self_approvable"],
            "reason": item["reason"],
            "result": item.get("result"),
        }

    def paused_reply(self, now):
        until = store.read_pause(now)
        if until is None:
            return None
        if until == 0:
            message = TEXT["paused_forever"]
        else:
            message = TEXT["paused"].format(until=until_text(until))
        return {"ok": False, "paused": True, "error": message}

    def op_ping(self, message, peer_uid, now):
        return {"ok": True, "device": self.device, "paused": store.read_pause(now) is not None}

    def op_request(self, message, peer_uid, now):
        action = message.get("action")
        args = message.get("args") or {}
        problem = policy_module.validate_args(action, args)
        if problem == "unknown action":
            return {"ok": False, "error": TEXT["unknown_action"]}
        if problem:
            return {"ok": False, "error": TEXT["bad_args"].format(why=problem)}
        paused = self.paused_reply(now)
        if paused:
            return paused
        decision = policy_module.evaluate(self.policy, action, args, local_minutes(now))
        who = "admin" if peer_uid == 0 else ("hermes" if message.get("via") == "hermes" else "user")
        item = {
            "id": store.new_id(),
            "ts": int(now),
            "action": action,
            "args": args,
            "reason": str(message.get("reason", ""))[:300],
            "who": who,
            "self_approvable": decision.self_approvable,
            "state": "approved" if decision.kind == "auto" else "pending",
            "approver": "policy" if decision.kind == "auto" else None,
        }
        store.save(item)
        if decision.kind == "auto":
            store.activity(self.line(item, TEXT["auto"]), now)
            self.launch(item["id"])
            return {"ok": True, **self.view(item)}
        store.activity(self.line(item, TEXT["waiting"]), now)
        title = self.sender + ": " + describe(action, args)
        detail = self.device + " | " + self.who_label(item) + " asked | " + describe(action, args)
        if action == "run":
            detail += " | " + args["command"][:300]
        if item["reason"]:
            detail += " | " + item["reason"]
        if not decision.self_approvable:
            detail += " | only you can approve this"
        outcome = self.notifier.ask(self.sender, title, detail, "hearth:" + self.device + ":" + item["id"])
        if outcome is None:
            store.activity(TEXT["notify_skipped"], now)
        item["notified"] = outcome is not None and outcome.get("exit") == 0
        store.save(item)
        return {"ok": True, **self.view(item)}

    def op_status(self, message, peer_uid, now):
        item = store.load(message.get("id"))
        if item is None:
            return {"ok": False, "error": TEXT["no_request"]}
        return {"ok": True, **self.view(item)}

    def op_pending(self, message, peer_uid, now):
        return {"ok": True, "items": [self.view(item) for item in store.pending()]}

    def settle(self, message, peer_uid, now, by_admin):
        item = store.load(message.get("id"))
        if item is None:
            return None, {"ok": False, "error": TEXT["no_request"]}
        if item["state"] != "pending":
            return None, {"ok": False, "error": TEXT["not_pending"]}
        paused = self.paused_reply(now)
        if paused:
            return None, paused
        if not by_admin and not item["self_approvable"]:
            return None, {"ok": False, "error": TEXT["only_admin"]}
        return item, None

    def op_approve(self, message, peer_uid, now):
        by_admin = peer_uid == 0
        item, failure = self.settle(message, peer_uid, now, by_admin)
        if failure:
            return failure
        item["state"] = "approved"
        item["approver"] = "admin" if by_admin else "self:" + user_name(peer_uid)
        store.save(item)
        tail = TEXT["approved_admin"] if by_admin else TEXT["approved_self"]
        store.activity(self.line(item, tail), now)
        self.launch(item["id"])
        return {"ok": True, **self.view(item)}

    def op_grant(self, message, peer_uid, now):
        if peer_uid != 0:
            return {"ok": False, "error": TEXT["need_root"]}
        return self.op_approve(message, peer_uid, now)

    def op_deny(self, message, peer_uid, now):
        item = store.load(message.get("id"))
        if item is None:
            return {"ok": False, "error": TEXT["no_request"]}
        if item["state"] != "pending":
            return {"ok": False, "error": TEXT["not_pending"]}
        item["state"] = "denied"
        item["approver"] = "admin" if peer_uid == 0 else "self:" + user_name(peer_uid)
        store.save(item)
        store.activity(self.line(item, TEXT["denied"]), now)
        return {"ok": True, **self.view(item)}

    def op_pause(self, message, peer_uid, now):
        try:
            seconds = int(message.get("seconds", 0))
        except (TypeError, ValueError):
            return {"ok": False, "error": TEXT["bad_args"].format(why="seconds")}
        if seconds < 0:
            return {"ok": False, "error": TEXT["bad_args"].format(why="seconds")}
        if seconds:
            until = int(now) + min(seconds, PAUSE_LIMIT)
            text = TEXT["paused_now"].format(until=until_text(until))
        else:
            until = 0
            text = TEXT["paused_now_forever"]
        store.set_pause(until)
        store.activity(text, now)
        return {"ok": True, "message": text}

    def op_resume(self, message, peer_uid, now):
        store.clear_pause()
        store.activity(TEXT["resumed"], now)
        return {"ok": True, "message": TEXT["resumed"]}

    def op_log(self, message, peer_uid, now):
        try:
            count = max(1, min(int(message.get("count", 20)), LOG_LIMIT))
        except (TypeError, ValueError):
            count = 20
        return {"ok": True, "lines": store.tail(paths.ACTIVITY_LOG, count)}

    def spawn(self, request_id):
        script = os.path.join(paths.LIB, "hearthd.py")
        command = [sys.executable, script, "--exec", request_id]
        if not paths.ROOT and shutil.which("systemd-run"):
            command = ["systemd-run", "--quiet", "--no-block", "--collect",
                       "--unit", "hearth-exec-" + request_id] + command
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)

    def run_request(self, request_id):
        item = store.load(request_id)
        if item is None or item["state"] != "approved":
            return None
        item["state"] = "running"
        store.save(item)
        now = self.clock()
        result = actions.execute(item["action"], item["args"], self.config, run=self.run, busy=self.busy)
        item["result"] = result
        item["state"] = "done" if result["ok"] else "failed"
        store.save(item)
        if result["ok"]:
            tail = TEXT["done"]
        elif result["reason"] == "busy":
            tail = TEXT["restart_busy"]
        else:
            tail = TEXT["failed"].format(why=result["reason"])
        store.activity(self.line(item, tail), now)
        store.record({"id": item["id"], "action": item["action"], "args": item["args"],
                      "who": item["who"], "approver": item["approver"], "ok": result["ok"]}, now)
        severity = "transactional" if item["approver"] == "policy" else "info"
        summary = describe(item["action"], item["args"]) + ": " + ("done" if result["ok"] else "failed")
        self.notifier.send(self.sender, self.device + " " + summary, tail + " " + result["output"][-400:],
                           severity=severity, fingerprint="hearth:" + self.device + ":" + item["action"])
        return item
