import os
import pwd
import re
import shutil
import subprocess

from . import paths

OUTPUT_LIMIT = 4000
SECRET_LINE = re.compile(r"token|secret|password|key\s*=|bearer|[a-z0-9+/_-]{32,}", re.I)
BUSY_PROCESSES = ("gamescope", "reaper", "zoom")
PAUSED_REASON = "remote help was paused"
GAMES_REPORT = (
    "cat /run/game-gate/status.json 2>/dev/null || echo 'No game helper is installed on this computer.'; "
    "ls -t /var/log/game-crash-reports 2>/dev/null | head -5"
)


def package_manager():
    for name in ("rpm-ostree", "dnf", "apt-get"):
        if shutil.which(name):
            return name
    return None


def as_user(user, argv):
    home = pwd.getpwnam(user).pw_dir
    path = home + "/.local/bin:/usr/local/bin:/usr/bin:/bin"
    return ["runuser", "-u", user, "--", "env", "HOME=" + home, "PATH=" + path] + argv


def steps_for(action, args, config):
    if action == "diag.disk":
        return [["df", "-h", "-x", "tmpfs", "-x", "devtmpfs"]]
    if action == "diag.uptime":
        return [["uptime"]]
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
    if action == "notify.aaron":
        device = config.get("device", "this computer")
        return [["env", "CRESSET_CONFIG=" + paths.CRESSET_CONFIG, "python3",
                 os.path.join(paths.LIB, "cresset_notify.py"), "send",
                 "--sender", config.get("sender", "hearth"),
                 "--title", "Help wanted on " + device,
                 "--description", args["message"], "--severity", "warning",
                 "--component", "hearth", "--class", "help-wanted"]]
    if action == "update.os":
        manager = package_manager()
        if manager == "rpm-ostree":
            return [["rpm-ostree", "upgrade"]]
        if manager == "dnf":
            return [["dnf", "-y", "upgrade", "--security"]]
        if manager == "apt-get":
            return [["apt-get", "update"], ["apt-get", "-y", "upgrade"]]
        return None
    if action == "update.flatpak":
        return [["flatpak", "update", "-y", "--noninteractive"]]
    if action == "update.hermes":
        user = config.get("primary_user")
        if not user:
            return None
        return [as_user(user, ["hermes", "update", "--no-backup", "--yes"])]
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
    if action == "system.restart":
        return [["shutdown", "-r", "+1", "Hearth restart in one minute"]]
    if action == "run":
        return [["/bin/sh", "-c", args["command"]]]
    return None


def is_busy(run=subprocess.run):
    for name in BUSY_PROCESSES:
        result = run(["pgrep", "-x", name], capture_output=True, text=True)
        if result.returncode == 0:
            return True
    return False


def redact_output(output):
    return "\n".join("[redacted]" if SECRET_LINE.search(line) else line
                     for line in output.splitlines())[-OUTPUT_LIMIT:]


def execute(action, args, config, run=subprocess.run, busy=is_busy, paused=lambda: False):
    if action == "system.restart" and busy():
        return {"ok": False, "exit": None, "output": "", "reason": "busy", "lines": 0}
    steps = steps_for(action, args, config)
    if steps is None:
        return {"ok": False, "exit": None, "output": "", "reason": "unsupported", "lines": 0}
    collected = []
    last = 0
    reason = None
    for argv in steps:
        if paused():
            last = None
            reason = PAUSED_REASON
            break
        try:
            result = run(argv, capture_output=True, text=True, errors="replace", timeout=3600)
        except FileNotFoundError:
            collected.append(argv[0] + ": not installed")
            last = 127
            continue
        except subprocess.TimeoutExpired:
            collected.append(argv[0] + ": timed out")
            last = 124
            break
        collected.extend(text for text in (result.stdout, result.stderr) if text)
        last = result.returncode
        if result.returncode != 0 and not action.startswith("diag."):
            break
    if last is not None and last != 0:
        reason = "exit " + str(last)
    output = "\n".join(text.rstrip("\n") for text in collected)
    return {"ok": last == 0, "exit": last, "output": redact_output(output),
            "reason": reason,
            "lines": sum(len(text.splitlines()) for text in collected)}
