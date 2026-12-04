#!/usr/bin/python3 -s
import os
import sys
import time

ROOT = os.environ.get("HEARTH_ROOT", "")
VAR = os.path.join(ROOT, "var/lib/hearth") if ROOT else "/var/lib/hearth"
ETC = os.path.join(ROOT, "etc/hearth") if ROOT else "/etc/hearth"


def paused(now):
    try:
        with open(os.path.join(VAR, "pause"), "r", encoding="utf-8") as handle:
            until = int(handle.read().strip() or "0")
    except (FileNotFoundError, ValueError):
        return False
    return until == 0 or until > now


def main():
    if paused(time.time()):
        return 0
    try:
        with open(os.path.join(ETC, "admin_authorized_keys"), "r", encoding="utf-8") as handle:
            sys.stdout.write(handle.read())
    except FileNotFoundError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
