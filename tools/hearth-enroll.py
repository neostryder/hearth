#!/usr/bin/env python3
"""The script copies Hearth over SSH, installs it, and checks it."""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$")
STAGING_DIRS = {"Linux": "/tmp", "Darwin": "/private/tmp"}
PAYLOAD_PATHS = ("src", "installer", "hermes-skill", "vendor", "README.md", "LICENSE")
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def fail(message):
    print("error: " + message, file=sys.stderr)
    sys.exit(1)


def admin_token(command):
    if command:
        result = subprocess.run(shlex.split(command), capture_output=True, text=True, creationflags=NO_WINDOW)
        token = result.stdout.strip()
        if result.returncode != 0 or not token:
            fail("the admin token command failed or printed nothing")
        return token
    token = os.environ.get("CRESSET_ADMIN_TOKEN", "").strip()
    if not token:
        fail("the notification relay needs an administrator token")
    return token


def secret_from(command, label):
    result = subprocess.run(shlex.split(command), capture_output=True, text=True, creationflags=NO_WINDOW)
    value = result.stdout.strip()
    if result.returncode != 0 or not value:
        fail("the " + label + " command failed or printed nothing")
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "The notification relay redirect was refused.", headers, fp)


def require_cresset_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        parts = None
    if (parts is None or parts.scheme != "https" or not parts.hostname
            or parts.username is not None or parts.query or parts.fragment):
        fail("the notification relay needs an HTTPS address without credentials, a query, or a fragment")


def mint_source(url, admin, name):
    require_cresset_url(url)
    body = json.dumps({"name": name, "scope": "send", "owner_only": True, "budget_per_day": 500}).encode("utf-8")
    request = urllib.request.Request(
        url.rstrip("/") + "/v1/sources", data=body, method="POST",
        headers={"Authorization": "Bearer " + admin, "Content-Type": "application/json",
                 "User-Agent": "hearth-enroll/1"})
    try:
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=20) as reply:
            return json.loads(reply.read())["token"]
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 409:
            fail("a notification relay source named " + name + " already exists. Use another --device or revoke the source first.")
        fail("the notification relay refused the new source (HTTP " + str(error.code) + ")")
    except (OSError, ValueError, KeyError):
        fail("the notification relay did not return a source token")


def ssh(host, remote_command, data=None, *, stdin=None):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", host, remote_command], input=data, stdin=stdin,
                          capture_output=True, creationflags=NO_WINDOW)


def copy_payload(host, destination):
    files = [path for path in PAYLOAD_PATHS if os.path.exists(os.path.join(ROOT, path))]
    directory = shlex.quote(destination)
    with subprocess.Popen(["tar", "--exclude=.*", "--exclude=__pycache__", "-cf", "-"] + files,
                          cwd=ROOT, stdout=subprocess.PIPE, creationflags=NO_WINDOW) as pack:
        unpack = ssh(host, "mkdir " + directory + " && tar -xf - -C " + directory, stdin=pack.stdout)
    return pack.returncode == 0 and unpack.returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("host", help="SSH name or address of the device")
    parser.add_argument("--user", required=True, help="the person who uses the computer")
    parser.add_argument("--device", help="short device name (default: the SSH host name)")
    parser.add_argument("--admin-name", help="how messages refer to the person who approves requests (default: the administrator)")
    parser.add_argument("--cresset-url", default=os.environ.get("HEARTH_CRESSET_URL", ""), help=argparse.SUPPRESS)
    parser.add_argument("--admin-token-command", help=argparse.SUPPRESS)
    parser.add_argument("--ssh-admin-key", help="public key file to allow for the optional hearth-admin account")
    parser.add_argument("--hermes", action="store_true", help="install Hermes for the user (the default)")
    parser.add_argument("--no-hermes", action="store_true", help="skip the Hermes install")
    parser.add_argument("--minimax-key-command", help="command that prints the MiniMax API key for Hermes")
    parser.add_argument("--warp-org", help="Cloudflare Zero Trust team name for WARP")
    parser.add_argument("--warp-client-id", help="Access service token client id for WARP enrollment")
    parser.add_argument("--warp-secret-command", help="command that prints that service token's client secret")
    parser.add_argument("--no-warp", action="store_true", help="skip the WARP install")
    parser.add_argument("--plan", action="store_true", help="show the steps and change nothing")
    options = parser.parse_args()

    device = options.device or options.host.split("@")[-1].split(".")[0]
    if not NAME_PATTERN.match(device):
        fail("the device name may use letters, digits, dot, dash, and underscore")
    if not NAME_PATTERN.match(options.user):
        fail("the user name is not valid")
    if options.cresset_url:
        require_cresset_url(options.cresset_url)
    elif options.admin_token_command:
        fail("the admin token command requires a notification relay address")
    source = "hearth-" + device
    if options.plan:
        if options.cresset_url:
            print("- The script creates the notification relay source " + source + " (send scope, owner only).")
        print("- The script copies Hearth to " + options.host + ".")
        print("- The script installs Hearth for " + options.user + " as device " + device + ".")
        print("- The script runs hearth doctor, then removes the private staging directory.")
        return 0

    warp_given = [options.warp_org, options.warp_client_id, options.warp_secret_command]
    if any(warp_given) and not all(warp_given):
        fail("--warp-org, --warp-client-id, and --warp-secret-command go together")
    secrets = {}
    if options.minimax_key_command:
        secrets["minimax-key"] = secret_from(options.minimax_key_command, "MiniMax key")
    if options.warp_secret_command:
        secrets["warp-secret"] = secret_from(options.warp_secret_command, "WARP secret")

    key = None
    if options.ssh_admin_key:
        try:
            with open(options.ssh_admin_key, "rb") as handle:
                key = handle.read()
        except OSError as error:
            fail("could not read the admin public key: " + str(error))

    if options.cresset_url:
        token = mint_source(options.cresset_url, admin_token(options.admin_token_command), source)
        print("The script created notification relay source " + source + ".")
    create = ssh(options.host, 'umask 077; os=$(uname -s) || exit; printf "%s\\n" "$os"; '
                 'case "$os" in Linux) tmp=/tmp;; Darwin) tmp=/private/tmp;; *) exit 1;; esac; '
                 'mktemp -d "$tmp/hearth-enroll.XXXXXXXXXX"')
    remote_os, _, staging = create.stdout.decode("utf-8", "replace").strip().partition("\n")
    staging_dir = STAGING_DIRS.get(remote_os)
    if staging_dir is None:
        fail("could not detect a supported OS on " + options.host)
    if not re.fullmatch(staging_dir + r"/hearth-enroll\.[A-Za-z0-9]{10}", staging):
        fail("could not create a private staging directory on " + options.host)
    is_mac = remote_os == "Darwin"
    try:
        if create.returncode != 0:
            fail("could not create a private staging directory on " + options.host)
        payload_path = staging + "/payload"
        flags = ["--user", options.user, "--device", device, "--payload", payload_path]
        if options.admin_name:
            flags += ["--admin-name", options.admin_name]
        if options.cresset_url:
            token_path = staging + "/cresset-token"
            write = ssh(options.host, "umask 077; cat > " + shlex.quote(token_path), token.encode("utf-8"))
            if write.returncode != 0:
                fail("the script could not upload the notification relay token to " + options.host)
            flags += ["--cresset-url", options.cresset_url, "--cresset-token-file", token_path]
        if not copy_payload(options.host, payload_path):
            fail("could not copy Hearth to " + options.host)
        print("copied Hearth")

        if key is not None:
            key_path = staging + "/admin-key.pub"
            upload = ssh(options.host, "cat > " + shlex.quote(key_path), key)
            if upload.returncode != 0:
                fail("could not upload the admin public key to " + options.host)
            checksum_command = "shasum -a 256 " if is_mac else "sha256sum -- "
            checksum = ssh(options.host, checksum_command + shlex.quote(key_path))
            if checksum.returncode != 0:
                fail("could not verify the admin public key on " + options.host)
            if checksum.stdout.partition(b" ")[0] != hashlib.sha256(key).hexdigest().encode("ascii"):
                fail("the admin public key checksum did not match on " + options.host)
            flags += ["--ssh-admin-key", key_path]
        for name, value in secrets.items():
            path = staging + "/" + name
            put = ssh(options.host, "umask 077; cat > " + shlex.quote(path), value.encode("utf-8"))
            if put.returncode != 0:
                fail("could not place the " + name + " on " + options.host)
            if name == "minimax-key":
                flags += ["--minimax-key-file", path]
            else:
                flags += ["--warp-org", options.warp_org, "--warp-client-id", options.warp_client_id,
                          "--warp-secret-file", path]
        if options.no_hermes:
            flags.append("--no-hermes")
        if options.no_warp:
            flags.append("--no-warp")
        installer = "install-macos.sh" if is_mac else "install-linux.sh"
        bash = "/bin/bash" if is_mac else "bash"
        install = ssh(options.host, "cd " + shlex.quote(payload_path) + " && sudo -n " + bash + " ./installer/" + installer + " "
                      + shlex.join(flags))
        sys.stdout.write(install.stdout.decode("utf-8", "replace"))
        if install.returncode != 0:
            sys.stderr.write(install.stderr.decode("utf-8", "replace"))
            fail("the installer failed")
        check = ssh(options.host, "sudo -n -u " + shlex.quote(options.user) + " /usr/local/bin/hearth doctor")
        sys.stdout.write(check.stdout.decode("utf-8", "replace"))
        if check.returncode != 0:
            sys.stderr.write(check.stderr.decode("utf-8", "replace"))
    finally:
        remove = "rm -rf " if is_mac else "rm -rf -- "
        cleanup = ssh(options.host, remove + shlex.quote(staging))
        if cleanup.returncode != 0:
            print("error: could not remove the staging directory " + staging + " on " + options.host, file=sys.stderr)
    return check.returncode or cleanup.returncode


if __name__ == "__main__":
    sys.exit(main())
