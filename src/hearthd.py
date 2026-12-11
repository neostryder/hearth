import argparse
import json
import os
import socket
import socketserver
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hearth import core, health, paths, policy, store, system  # noqa: E402

MESSAGE_LIMIT = 65536
READ_TIMEOUT = 5


def load_config():
    try:
        with open(paths.CONFIG_FILE, "r", encoding="utf-8") as handle:
            config = json.load(handle)
            if isinstance(config, dict) and "notify_command" in config and not trusted_command_config(handle):
                config["notify_command"] = None
            return config
    except FileNotFoundError:
        return {}


def trusted_command_config(handle):
    try:
        file = os.fstat(handle.fileno())
        entry = os.lstat(paths.CONFIG_FILE)
        parent = os.lstat(os.path.dirname(paths.CONFIG_FILE))
    except OSError:
        return False
    return (stat.S_ISREG(entry.st_mode) and os.path.samestat(file, entry)
            and stat.S_ISDIR(parent.st_mode) and file.st_uid == 0 and parent.st_uid == 0
            and not (file.st_mode | parent.st_mode) & 0o022)


def build_core():
    return core.Core(load_config(), policy.load_policy(paths.POLICY_FILE))


def answer(engine, raw, uid):
    try:
        message = json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "bad message"}
    return engine.handle(message, uid)


def read_request(connection):
    deadline = time.monotonic() + READ_TIMEOUT
    raw = bytearray()
    try:
        while len(raw) < MESSAGE_LIMIT:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            connection.settimeout(remaining)
            chunk = connection.recv(min(4096, MESSAGE_LIMIT - len(raw)))
            if not chunk:
                break
            line, newline, _ = chunk.partition(b"\n")
            raw.extend(line)
            if newline:
                return raw
    except (socket.timeout, ConnectionError):
        pass
    finally:
        connection.settimeout(READ_TIMEOUT)
    return None


def serve_stdio():
    with socket.socket(fileno=os.dup(0)) as connection:
        raw = read_request(connection)
        if raw is not None:
            reply = answer(build_core(), raw, system.peer_uid(connection))
            connection.sendall((json.dumps(reply) + "\n").encode("utf-8"))


def serve_dev(fake_root_uid):
    store.ensure_dirs()
    engine = build_core()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            raw = read_request(self.request)
            if raw is None:
                return
            uid = system.peer_uid(self.request)
            if fake_root_uid is not None and uid == fake_root_uid:
                try:
                    wants_root = bool(json.loads(raw).get("dev_root"))
                except (ValueError, AttributeError):
                    wants_root = False
                if wants_root:
                    uid = 0
            reply = answer(engine, raw, uid)
            self.wfile.write((json.dumps(reply) + "\n").encode("utf-8"))

    try:
        os.remove(paths.SOCK)
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(paths.SOCK), exist_ok=True)
    with socketserver.UnixStreamServer(paths.SOCK, Handler) as server:
        os.chmod(paths.SOCK, 0o666)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--exec", dest="request_id")
    parser.add_argument("--poll", action="store_true", help="expire old requests and send the daily heartbeat when due")
    parser.add_argument("--fake-root-uid", type=int)
    options = parser.parse_args()
    if options.request_id:
        build_core().run_request(options.request_id)
    elif options.poll:
        engine = build_core()
        now = engine.clock()
        engine.expire(now)
        health.heartbeat(engine, now)
    elif options.stdio:
        serve_stdio()
    elif options.serve:
        if options.fake_root_uid is not None and not paths.ROOT:
            sys.exit("fake root is only allowed under HEARTH_ROOT")
        serve_dev(options.fake_root_uid)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
