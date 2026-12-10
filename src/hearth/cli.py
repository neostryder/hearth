import argparse
import json
import os
import socket
import sys
import time

if not __package__:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hearth import paths  # noqa: E402

DURATIONS = {"m": 60, "h": 3600, "d": 86400}
POLL_SECONDS = 3
TERMINAL = {"done", "failed", "denied", "expired"}


def send(message):
    if paths.ROOT and os.environ.get("HEARTH_DEV_ROOT"):
        message = dict(message, dev_root=True)
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(paths.SOCK)
    except PermissionError:
        return {"ok": False, "error": "this account is not allowed to use Hearth (it must be in the hearth group)"}
    except OSError:
        return {"ok": False, "error": "the helper is not running"}
    connection.sendall((json.dumps(message) + "\n").encode("utf-8"))
    data = connection.makefile("rb").readline()
    connection.close()
    return json.loads(data) if data else {"ok": False, "error": "no answer"}


def parse_duration(text):
    if text in ("off", "forever", "0"):
        return 0
    unit = text[-1:]
    if unit not in DURATIONS or not text[:-1].isdigit():
        raise ValueError("use a number and m, h, or d, such as 30m or 2h")
    return int(text[:-1]) * DURATIONS[unit]


def show(reply):
    print(json.dumps(reply, indent=2))
    return 0 if reply.get("ok") else 1


def wait_for(request_id, limit):
    deadline = time.time() + limit
    while True:
        reply = send({"op": "status", "id": request_id})
        if not reply.get("ok") or reply.get("state") in TERMINAL or time.time() >= deadline:
            return reply
        time.sleep(POLL_SECONDS)


def build_parser():
    parser = argparse.ArgumentParser(prog="hearth")
    sub = parser.add_subparsers(dest="command", required=True)
    request = sub.add_parser("request")
    request.add_argument("action")
    request.add_argument("--arg", action="append", default=[])
    request.add_argument("--reason", default="")
    request.add_argument("--via", default="user", choices=["user", "hermes"])
    request.add_argument("--wait", type=int, default=0)
    for name in ("status", "approve", "deny", "grant"):
        item = sub.add_parser(name)
        if name == "status":
            item.add_argument("id", nargs="?", help="request ID (omit it to list pending requests)")
        else:
            item.add_argument("id")
    sub.add_parser("pending")
    sub.add_parser("ping")
    sub.add_parser("resume")
    sub.add_parser("doctor")
    pause = sub.add_parser("pause")
    pause.add_argument("duration", nargs="?", default="1h")
    log = sub.add_parser("log")
    log.add_argument("-n", type=int, default=20)
    return parser


def main(argv=None):
    options = build_parser().parse_args(argv)
    command = options.command
    if command == "request":
        args = {}
        for pair in options.arg:
            key, _, value = pair.partition("=")
            args[key] = value
        reply = send({"op": "request", "action": options.action, "args": args,
                      "reason": options.reason, "via": options.via})
        if reply.get("ok") and options.wait:
            reply = wait_for(reply["id"], options.wait)
        return show(reply)
    if command == "status" and options.id is None:
        return show(send({"op": "pending"}))
    if command in ("status", "approve", "deny", "grant"):
        return show(send({"op": command, "id": options.id}))
    if command == "pause":
        try:
            seconds = parse_duration(options.duration)
        except ValueError as problem:
            print(problem, file=sys.stderr)
            return 2
        return show(send({"op": "pause", "seconds": seconds}))
    if command == "log":
        reply = send({"op": "log", "count": options.n})
        if reply.get("ok"):
            print("\n".join(reply["lines"]))
            return 0
        return show(reply)
    if command == "doctor":
        reply = send({"op": "doctor"})
        if not reply.get("ok"):
            return show(reply)
        for level, text in reply["checks"]:
            print(level.upper().ljust(5) + text)
        return 1 if any(level == "fail" for level, _ in reply["checks"]) else 0
    return show(send({"op": command}))


if __name__ == "__main__":
    sys.exit(main())
