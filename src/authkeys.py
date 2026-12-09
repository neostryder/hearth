#!/usr/bin/python3 -s
import os
import sys
import time

from hearth import paths


def paused(now):
    try:
        with open(paths.PAUSE_FILE, "r", encoding="utf-8") as handle:
            until = int(handle.read().strip() or "0")
    except (FileNotFoundError, ValueError):
        return False
    return until == 0 or until > now


def main():
    if paused(time.time()):
        return 0
    try:
        with open(os.path.join(paths.ETC, "admin_authorized_keys"), "r", encoding="utf-8") as handle:
            sys.stdout.write(handle.read())
    except FileNotFoundError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
