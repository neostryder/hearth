import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

from . import actions, health, notify as notify_module, paths, policy as policy_module, store, system
from .strings import TEXT, WHAT, admin_name

EXPIRE_SECONDS = 86400
PAUSE_LIMIT = 7 * 86400
LOG_LIMIT = 200
DESCRIPTION_LIMIT = 1000


def describe(action, args, config=None, policy=None):
    template = WHAT.get(action, action)
    values = dict(args)
    values["admin"] = admin_name(config, policy)
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template


def local_minutes(now):
    stamp = time.localtime(now)
    return stamp.tm_hour * 60 + stamp.tm_min


def until_text(until):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(until))


def decision_detail(item):
    reason = " ".join(item["reason"].splitlines())[:200]
    reason = reason.encode("utf-8", errors="replace").decode("utf-8")
    suffix = "\nRequester says (untrusted): " + reason if reason else ""
    action, args = item["action"], item["args"]
    if action != "run":
        return action + " " + json.dumps(args, sort_keys=True) + suffix
    command = args["command"]
    header = "run command:\n"
    if len(header + command + suffix) > DESCRIPTION_LIMIT:
        digest = hashlib.sha256(command.encode("utf-8")).hexdigest()[:12]
        command = command[:600] + "\n[Truncated: {} characters, sha256 {}]".format(len(command), digest)
    return header + command + suffix


class Core:
    def __init__(self, config, policy, notifier=None, launch=None, clock=time.time,
                 run=subprocess.run, busy=actions.is_busy, operator_uid=None):
        self.config = config
        self.policy = policy
        self.notifier = notify_module.Notifier(config) if notifier is None else notifier
        self.launch = launch or self.spawn
        self.clock = clock
        self.run = run
        self.busy = busy
        self.sender = config.get("sender") or "hearth-" + config.get("device", "device")
        self.device = config.get("device", "device")
        self.operator_uid = operator_uid
        primary_user = config.get("primary_user")
        if self.operator_uid is None and isinstance(primary_user, str) and primary_user:
            self.operator_uid = system.user_uid(primary_user)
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
            "doctor": self.op_doctor,
        }

    def handle(self, message, peer_uid):
        if not isinstance(message, dict):
            return {"ok": False, "error": "bad message"}
        name = message.get("op")
        operation = self.operations.get(name) if isinstance(name, str) else None
        if operation is None:
            return {"ok": False, "error": "unknown operation"}
        if peer_uid != 0 and name != "ping":
            if name == "grant":
                return {"ok": False, "error": TEXT["need_root"]}
            if self.operator_uid is None or peer_uid != self.operator_uid:
                return {"ok": False, "error": "not allowed"}
        now = self.clock()
        self.expire(now)
        return operation(message, peer_uid, now)

    def expire(self, now):
        with store.locked():
            for item in store.pending():
                self.expire_item(item, now)

    def expire_item(self, item, now):
        if now - item["ts"] > EXPIRE_SECONDS:
            item["state"] = "expired"
            store.save(item)
            store.activity(self.line(item, TEXT["expired"]), now)

    def who_label(self, item):
        if item["who"] == "admin":
            return admin_name(self.config, self.policy, start=True)
        return TEXT["who_" + item["who"]]

    def phrase(self, key, start=False):
        return TEXT[key].format(admin=admin_name(self.config, self.policy, start=start))

    def line(self, item, tail):
        asked = TEXT["asked"].format(
            who=self.who_label(item),
            what=describe(item["action"], item["args"], self.config, self.policy))
        return asked + " " + tail

    def view(self, item, include_args=False):
        result = item.get("result")
        if result is not None and "lines" not in result:
            result = dict(result, output=actions.redact_output(result["output"]))
        reply = {
            "id": item["id"],
            "action": item["action"],
            "what": describe(item["action"], item["args"], self.config, self.policy),
            "state": item["state"],
            "who": item["who"],
            "self_approvable": item["action"] != "run" and item["self_approvable"],
            "reason": item["reason"],
            "result": result,
        }
        if include_args:
            reply["args"] = item["args"]
            reply["requester_reason"] = reply.pop("reason")
        if item["state"] == "denied":
            reply["denied_by"] = item.get("approver")
        return reply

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
        with store.locked():
            paused = self.paused_reply(now)
            if paused:
                return paused
            while store.load(item["id"]) is not None:
                item["id"] = store.new_id()
            store.save(item)
        if decision.kind == "auto":
            store.activity(self.line(item, TEXT["auto"]), now)
            self.launch(item["id"])
            return {"ok": True, **self.view(item)}
        waiting = self.phrase("waiting") + " " + TEXT["waiting_id"].format(id=item["id"])
        store.activity(self.line(item, waiting), now)
        title = self.sender + ": " + describe(action, args, self.config, self.policy)
        outcome = self.notifier.ask(self.sender, title, decision_detail(item),
                                    "hearth:" + self.device + ":" + item["id"])
        if outcome is not None and not notify_module.sent_ok(outcome):
            store.activity(TEXT["notice_failed"].format(id=item["id"]), now)
        with store.locked():
            item = store.load(item["id"])
            item["notified"] = notify_module.sent_ok(outcome)
            store.save(item)
        return {"ok": True, **self.view(item)}

    def op_status(self, message, peer_uid, now):
        item = store.load(message.get("id"))
        if item is None:
            return {"ok": False, "error": TEXT["no_request"]}
        return {"ok": True, **self.view(item, include_args=peer_uid == 0)}

    def op_pending(self, message, peer_uid, now):
        return {"ok": True, "items": [self.view(item) for item in store.pending()]}

    def pending_item(self, message, now):
        item = store.load(message.get("id"))
        if item is None:
            return None, {"ok": False, "error": TEXT["no_request"]}
        if item["state"] == "pending":
            self.expire_item(item, now)
        if item["state"] != "pending":
            return None, {"ok": False, "error": TEXT["not_pending"]}
        return item, None

    def can_self_decide(self, item, now):
        decision = policy_module.evaluate(self.policy, item["action"], item["args"], local_minutes(now))
        return (item["self_approvable"] and decision.self_approvable
                and self.policy.get("self_approve", True) is True)

    def op_approve(self, message, peer_uid, now):
        by_admin = peer_uid == 0
        approver = "admin" if by_admin else "self:" + system.user_name(peer_uid)
        with store.locked():
            item, failure = self.pending_item(message, now)
            if failure:
                return failure
            paused = self.paused_reply(now)
            if paused:
                return paused
            if not by_admin and not self.can_self_decide(item, now):
                return {"ok": False, "error": self.phrase("only_admin")}
            item["state"] = "approved"
            item["approver"] = approver
            store.save(item)
            tail = self.phrase("approved_admin", start=True) if by_admin else TEXT["approved_self"]
            store.activity(self.line(item, tail), now)
        self.launch(item["id"])
        return {"ok": True, **self.view(item)}

    def op_grant(self, message, peer_uid, now):
        if peer_uid != 0:
            return {"ok": False, "error": TEXT["need_root"]}
        return self.op_approve(message, peer_uid, now)

    def op_deny(self, message, peer_uid, now, *, via_relay=False):
        with store.locked():
            item, failure = self.pending_item(message, now)
            if failure:
                return failure
            if peer_uid != 0:
                if item["who"] == "admin" or not self.can_self_decide(item, now):
                    return {"ok": False, "error": self.phrase("only_admin_deny")}
                user = system.user_name(peer_uid)
                actor = "self:" + user
                tail = TEXT["denied_self"].format(user=user)
            elif via_relay:
                actor = "relay"
                tail = TEXT["denied_relay"]
            else:
                actor = "admin"
                tail = self.phrase("denied_admin", start=True)
            item["state"] = "denied"
            item["approver"] = actor
            store.save(item)
            store.activity(self.line(item, tail), now)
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
        with store.locked():
            store.set_pause(until)
            store.activity(text, now)
        return {"ok": True, "message": text}

    def op_resume(self, message, peer_uid, now):
        with store.locked():
            store.clear_pause()
            store.activity(TEXT["resumed"], now)
        return {"ok": True, "message": TEXT["resumed"]}

    def op_log(self, message, peer_uid, now):
        try:
            count = max(1, min(int(message.get("count", 20)), LOG_LIMIT))
        except (TypeError, ValueError):
            count = 20
        return {"ok": True, "lines": store.tail(paths.ACTIVITY_LOG, count)}

    def op_doctor(self, message, peer_uid, now):
        return {"ok": True, "checks": [list(line) for line in health.checks(self, now)]}

    def spawn(self, request_id):
        script = os.path.join(paths.LIB, "hearthd.py")
        command = [sys.executable] + (["-s"] if system.IS_MAC else []) + [script, "--exec", request_id]
        if not (system.IS_MAC or paths.ROOT) and shutil.which("systemd-run"):
            command = ["systemd-run", "--quiet", "--no-block", "--collect",
                       "--unit", "hearth-exec-" + request_id] + command
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, creationflags=system.NO_WINDOW)

    def execution_problem(self, item, now):
        if store.read_pause(now) is not None:
            return actions.PAUSED_REASON
        problem = policy_module.validate_args(item["action"], item["args"])
        if problem:
            return problem
        decision = policy_module.evaluate(self.policy, item["action"], item["args"], local_minutes(now))
        if ((item["action"] == "run" and item["approver"] != "admin")
                or decision.kind == "deny"
                or (item["approver"] == "policy" and decision.kind != "auto")
                or (item["approver"].startswith("self:") and not decision.self_approvable)):
            return "the current policy requires a different approval"
        return None

    def run_request(self, request_id):
        with store.locked():
            item = store.load(request_id)
            if item is None or item["state"] != "approved":
                return None
            now = self.clock()
            problem = self.execution_problem(item, now)
            if problem:
                result = {"ok": False, "exit": None, "output": "", "reason": problem, "lines": 0}
                item["result"] = result
                item["state"] = "failed"
            else:
                item["state"] = "running"
            store.save(item)
        if not problem:
            result = actions.execute(item["action"], item["args"], self.config, run=self.run, busy=self.busy,
                                     paused=lambda: store.read_pause(self.clock()) is not None)
            with store.locked():
                item = store.load(request_id)
                if item is None or item["state"] != "running":
                    return None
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
        summary = "{} | exit {} | {} output lines".format(item["action"], result["exit"], result["lines"])
        self.notifier.send(self.sender, self.device + " " + item["action"], summary,
                           severity=severity, fingerprint="hearth:" + self.device + ":" + item["action"])
        return item
