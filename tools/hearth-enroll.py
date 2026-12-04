#!/usr/bin/env python3
"""Enroll one Linux computer: mint its Cresset source, copy Hearth over SSH, install it, and check it.

Run this on the owner's computer. The token goes from Cresset to the device over SSH and is never printed.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$")


def fail(message):
    print("error: " + message, file=sys.stderr)
    sys.exit(1)


def admin_token(command):
    if command:
        result = subprocess.run(shlex.split(command), capture_output=True, text=True)
        token = result.stdout.strip()
        if result.returncode != 0 or not token:
            fail("the admin token command failed or printed nothing")
        return token
    token = os.environ.get("CRESSET_ADMIN_TOKEN", "").strip()
    if not token:
        fail("set CRESSET_ADMIN_TOKEN or pass --admin-token-command")
    return token


def mint_source(url, admin, name):
    body = json.dumps({"name": name, "scope": "send", "owner_only": True, "budget_per_day": 500}).encode("utf-8")
    request = urllib.request.Request(
        url.rstrip("/") + "/v1/sources", data=body, method="POST",
        headers={"Authorization": "Bearer " + admin, "Content-Type": "application/json",
                 "User-Agent": "hearth-enroll/1"})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return json.loads(reply.read())["token"]
    except urllib.error.HTTPError as error:
        if error.code == 409:
            fail("a Cresset source named " + name + " already exists; pick another --device or revoke it first")
        fail("Cresset refused the new source (HTTP " + str(error.code) + ")")
    except (OSError, ValueError, KeyError) as problem:
        fail("could not reach Cresset: " + str(problem))


def ssh(host, remote_command, data=None):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", host, remote_command], input=data,
                          capture_output=True)


def copy_payload(host):
    pack = subprocess.Popen(["tar", "--exclude=.git", "--exclude=__pycache__", "-cf", "-", "."],
                            cwd=ROOT, stdout=subprocess.PIPE)
    unpack = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", host, "rm -rf ~/hearth-payload && mkdir ~/hearth-payload && tar -xf - -C ~/hearth-payload"],
        stdin=pack.stdout, capture_output=True)
    pack.stdout.close()
    pack.wait()
    return pack.returncode == 0 and unpack.returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("host", help="SSH name or address of the device")
    parser.add_argument("--user", required=True, help="the person who uses the computer")
    parser.add_argument("--device", help="short device name (default: the SSH host name)")
    parser.add_argument("--cresset-url", default=os.environ.get("HEARTH_CRESSET_URL", ""), help="Cresset base URL")
    parser.add_argument("--admin-token-command", help="command that prints the Cresset admin token")
    parser.add_argument("--ssh-admin-key", help="public key file to allow for the optional hearth-admin account")
    parser.add_argument("--hermes", action="store_true", help="also install Hermes for the user")
    parser.add_argument("--plan", action="store_true", help="show the steps and change nothing")
    options = parser.parse_args()

    device = options.device or options.host.split("@")[-1].split(".")[0]
    if not NAME_PATTERN.match(device):
        fail("the device name may use letters, digits, dot, dash, and underscore")
    if not NAME_PATTERN.match(options.user):
        fail("the user name is not valid")
    if not options.cresset_url.startswith("https://"):
        fail("pass --cresset-url with an https address, or set HEARTH_CRESSET_URL")
    source = "hearth-" + device
    steps = [
        "mint the Cresset source " + source + " (send scope, owner only)",
        "copy Hearth to " + options.host,
        "install it for " + options.user + " as device " + device,
        "run hearth doctor, then delete the token copy and the payload",
    ]
    if options.plan:
        print("\n".join("- " + step for step in steps))
        return 0

    token = mint_source(options.cresset_url, admin_token(options.admin_token_command), source)
    print("minted " + source)
    write = ssh(options.host, "umask 077; cat > ~/hearth-cresset-token", token.encode("utf-8"))
    if write.returncode != 0:
        fail("could not place the token on " + options.host)
    if not copy_payload(options.host):
        fail("could not copy Hearth to " + options.host)
    print("copied Hearth")
    flags = "--user " + shlex.quote(options.user) + " --device " + shlex.quote(device) \
        + " --cresset-url " + shlex.quote(options.cresset_url) \
        + " --cresset-token-file ~/hearth-cresset-token --payload ~/hearth-payload"
    if options.ssh_admin_key:
        with open(options.ssh_admin_key, "rb") as handle:
            key = handle.read()
        ssh(options.host, "cat > ~/hearth-admin-key.pub", key)
        flags += " --ssh-admin-key ~/hearth-admin-key.pub"
    if options.hermes:
        flags += " --hermes"
    install = ssh(options.host, "cd ~/hearth-payload && sudo -n ./installer/install-linux.sh " + flags)
    sys.stdout.write(install.stdout.decode("utf-8", "replace"))
    if install.returncode != 0:
        sys.stderr.write(install.stderr.decode("utf-8", "replace"))
        fail("the installer failed; the token copy is still on the device, remove ~/hearth-cresset-token")
    check = ssh(options.host, "sudo -n -u " + shlex.quote(options.user) + " /usr/local/bin/hearth doctor")
    sys.stdout.write(check.stdout.decode("utf-8", "replace"))
    ssh(options.host, "shred -u ~/hearth-cresset-token ~/hearth-admin-key.pub 2>/dev/null; rm -rf ~/hearth-payload")
    return check.returncode


if __name__ == "__main__":
    sys.exit(main())
