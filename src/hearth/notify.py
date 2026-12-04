import os
import subprocess
import sys

from . import paths


def kit_path():
    return os.path.join(paths.LIB, "cresset_notify.py")


def configured():
    return os.path.exists(paths.CRESSET_CONFIG) and os.path.exists(kit_path())


def call(arguments):
    if not configured():
        return None
    env = dict(os.environ, CRESSET_CONFIG=paths.CRESSET_CONFIG)
    try:
        result = subprocess.run(
            [sys.executable, kit_path()] + arguments,
            capture_output=True,
            text=True,
            timeout=40,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"exit": -1, "out": ""}
    return {"exit": result.returncode, "out": result.stdout[-500:]}


def send(sender, title, description, severity="info", fingerprint=None):
    arguments = [
        "send",
        "--sender", sender,
        "--title", title[:120],
        "--description", description[:1000],
        "--severity", severity,
        "--component", "hearth",
        "--class", "helper",
    ]
    if fingerprint:
        arguments += ["--fingerprint", fingerprint]
    return call(arguments)


def ask(sender, title, description, ref):
    arguments = [
        "ask",
        "--sender", sender,
        "--title", title[:120],
        "--description", description[:1000],
        "--project", "hearth",
        "--option", "approve=Approve",
        "--option", "deny=Deny",
        "--ref", ref,
    ]
    return call(arguments)
