import os
import platform
import shutil
import socket
import struct
import subprocess
import sys

IS_MAC = sys.platform == "darwin"
IS_WINDOWS = os.name == "nt"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
MAC_PATH = "/opt/homebrew/bin:/usr/local/bin"
BREW_ACTIONS = ("diag.updates", "update.brew", "install.brew", "install.package")
GAMES_REPORT = (
    "cat /run/game-gate/status.json 2>/dev/null || echo 'No game helper is installed on this computer.'; "
    "ls -t /var/log/game-crash-reports 2>/dev/null | head -5"
)


def busy_processes():
    return ("zoom.us", "steam_osx") if IS_MAC else ("gamescope", "reaper", "zoom")


def peer_uid(connection):
    if IS_MAC:
        layout = "IIh16I"
        data = connection.getsockopt(0, 1, struct.calcsize(layout))
    else:
        layout = "3i"
        data = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize(layout))
    return struct.unpack(layout, data)[1]


def user_name(uid):
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        return str(uid)


def user_uid(name):
    try:
        import pwd

        return pwd.getpwnam(name).pw_uid
    except (ImportError, KeyError, ValueError):
        return None


def user_home(name):
    import pwd

    return pwd.getpwnam(name).pw_dir


def group_exists(name):
    try:
        import grp

        grp.getgrnam(name)
    except (ImportError, KeyError):
        return False
    return True


def lock_file(fd):
    if IS_WINDOWS:
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)


def package_manager():
    if IS_MAC:
        path = "/opt/homebrew/bin" if platform.machine() == "arm64" else "/usr/local/bin"
        return shutil.which("brew", path=path)
    for name in ("rpm-ostree", "dnf", "apt-get"):
        if shutil.which(name):
            return name
    return None


def brew_user(config, brew):
    user = config.get("brew_user", config.get("primary_user"))
    if not isinstance(user, str) or not user:
        return None
    uid = user_uid(user)
    if not uid:
        return None
    if "brew_user" in config:
        return user
    if brew == "/opt/homebrew/bin/brew":
        path = "/opt/homebrew"
    else:
        path = "/usr/local/Homebrew" if os.path.isdir("/usr/local/Homebrew") else brew
    try:
        return user if os.stat(path).st_uid == uid else None
    except OSError:
        return None


def as_user(user, argv):
    home = user_home(user)
    if IS_MAC:
        path = MAC_PATH + ":" + home + "/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        return ["/usr/bin/sudo", "-n", "-u", user, "-H", "env", "HOME=" + home, "PATH=" + path] + argv
    path = home + "/.local/bin:/usr/local/bin:/usr/bin:/bin"
    return ["runuser", "-u", user, "--", "env", "HOME=" + home, "PATH=" + path] + argv


def linux_steps(action, args):
    if action == "diag.disk":
        return [["df", "-h", "-x", "tmpfs", "-x", "devtmpfs"]]
    if action == "diag.journal":
        return [["journalctl", "-p", "warning", "-n", args.get("lines", "100"), "--no-pager"]]
    if action == "diag.network":
        return [["ip", "-brief", "address"], ["ip", "route"], ["ping", "-c", "2", "-W", "2", "1.1.1.1"]]
    if action == "diag.services":
        return [["systemctl", "--failed", "--no-pager"]]
    if action == "diag.updates":
        found = [["flatpak", "remote-ls", "--updates"]]
        if package_manager() == "rpm-ostree":
            found.insert(0, ["rpm-ostree", "status"])
        return found
    if action == "diag.os":
        return [["cat", "/etc/os-release"], ["uname", "-r"]]
    if action == "diag.games":
        return [["sh", "-c", GAMES_REPORT]]
    if action == "update.os":
        manager = package_manager()
        if manager == "rpm-ostree":
            return [["rpm-ostree", "upgrade"]]
        if manager == "dnf":
            return [["dnf", "-y", "upgrade", "--security"]]
        if manager == "apt-get":
            return [["apt-get", "update"], ["apt-get", "-y", "upgrade"]]
    if action == "update.flatpak":
        return [["flatpak", "update", "-y", "--noninteractive"]]
    if action == "install.flatpak":
        return [["flatpak", "install", "-y", "--noninteractive", "flathub", args["app"]]]
    if action == "install.package":
        manager = package_manager()
        if manager == "rpm-ostree":
            return [["rpm-ostree", "install", "--idempotent", args["name"]]]
        if manager == "dnf":
            return [["dnf", "-y", "install", args["name"]]]
        if manager == "apt-get":
            return [["apt-get", "-y", "install", args["name"]]]
    return None


def mac_steps(action, args, config):
    if action == "diag.disk":
        return [["df", "-h"]]
    if action == "diag.journal":
        return [["sh", "-c", "log show --last 1h --style compact --predicate 'messageType >= 16' | tail -n \"$1\"",
                 "hearth", str(int(args.get("lines", "100")))]]
    if action == "diag.network":
        return [["ifconfig", "-a"], ["netstat", "-rn", "-f", "inet"], ["ping", "-c", "2", "-t", "2", "1.1.1.1"]]
    if action == "diag.services":
        return [["sh", "-c", "launchctl list | awk 'NR > 1 && $2 != 0'"]]
    if action == "diag.os":
        return [["sw_vers"], ["uname", "-r"]]
    if action == "diag.games":
        return [["printf", "%s\\n", "No game helper is installed on this Mac."]]
    if action == "update.os" and shutil.which("softwareupdate"):
        return [["softwareupdate", "--install", "--recommended"]]
    if action in BREW_ACTIONS:
        brew = package_manager()
        if not brew:
            return [["softwareupdate", "--list"]] if action == "diag.updates" else None
        user = brew_user(config, brew)
        if not user:
            return None
        if action == "diag.updates":
            return [["softwareupdate", "--list"], as_user(user, [brew, "outdated"])]
        if action == "update.brew":
            return [as_user(user, [brew, "update"]), as_user(user, [brew, "upgrade"])]
        return [as_user(user, [brew, "install", args["name"]])]
    return None


def skill_supports(header, platform):
    lines = iter(header.splitlines())
    if next(lines, "") != "---":
        return True
    for line in lines:
        if line == "---":
            break
        if line.startswith("platforms:"):
            value = line.partition(":")[2].strip()
            if value:
                names = value.strip("[]").split(",")
            else:
                names = []
                for item in lines:
                    item = item.lstrip()
                    if not item.startswith("- ") or item == "---":
                        break
                    names.append(item[2:])
            return any(name.strip().strip("\"'") == platform for name in names)
    return True
