#!/usr/bin/env bash
set -euo pipefail

payload=$(dirname "${BASH_SOURCE[0]}")/..
prefix=""
device=$(hostname -s 2>/dev/null || echo device)
primary_user=""
admin_name=""
install_hermes=auto
install_warp=auto
warp_org=""
warp_client_id=""
warp_secret_file=""
minimax_key_file=""
enable_nightly=0
owner_approval_only=0
admin_key=""
cresset_url=""
cresset_token_file=""

usage() {
    cat <<'EOF'
usage: install-linux.sh [options]
  --user NAME              the person who uses this computer (required)
  --device NAME            short name for this computer (default: hostname)
  --admin-name NAME        how messages refer to the person who approves requests (default: the administrator)
  --payload DIR            folder holding src, vendor, hermes-skill and installer
  --ssh-admin-key FILE     public key that may sign in as hearth-admin
  --enable-nightly         turn on the nightly maintenance timer
  --owner-approval-only    only the owner can approve a request (the person at the computer and Hermes cannot)
  --hermes                 install Hermes for that person with the upstream installer,
                           then build Hermes Desktop at low priority once reaper is not
                           launching a Steam app (this is the default; --no-hermes skips it)
  --minimax-key-file F     file holding a MiniMax API key; makes MiniMax-M4 the Hermes default
  --warp-org NAME          Cloudflare Zero Trust team name for WARP
  --warp-client-id ID      Access service token client id used to enroll WARP without a login
  --warp-secret-file F     file holding that service token's client secret
  --no-warp                do not install Cloudflare WARP (it is installed by default)
  --prefix DIR             install under DIR without touching services (testing)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --user|--device|--payload|--cresset-url|--cresset-token-file|--ssh-admin-key|--minimax-key-file|--warp-org|--warp-client-id|--warp-secret-file|--prefix)
            if [ $# -lt 2 ] || [[ "$2" = --* ]]; then
                usage >&2
                exit 2
            fi
            ;;
    esac
    case "$1" in
        --user) primary_user="$2"; shift 2 ;;
        --device) device="$2"; shift 2 ;;
        --admin-name) admin_name="$2"; shift 2 ;;
        --payload) payload="$2"; shift 2 ;;
        --cresset-url) cresset_url="$2"; shift 2 ;;
        --cresset-token-file) cresset_token_file="$2"; shift 2 ;;
        --ssh-admin-key) admin_key="$2"; shift 2 ;;
        --enable-nightly) enable_nightly=1; shift ;;
        --owner-approval-only) owner_approval_only=1; shift ;;
        --hermes) install_hermes=1; shift ;;
        --no-hermes) install_hermes=0; shift ;;
        --minimax-key-file) minimax_key_file="$2"; shift 2 ;;
        --warp-org) warp_org="$2"; shift 2 ;;
        --warp-client-id) warp_client_id="$2"; shift 2 ;;
        --warp-secret-file) warp_secret_file="$2"; shift 2 ;;
        --no-warp) install_warp=0; shift ;;
        --desktop) shift ;;  # accepted for older scripts: the desktop app is always built with --hermes
        --prefix) prefix="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

for path_var in payload cresset_token_file admin_key minimax_key_file warp_secret_file; do
    case "${!path_var}" in
        ""|/*) ;;
        *) printf -v "$path_var" '%s/%s' "$PWD" "${!path_var}" ;;
    esac
done

fail() { echo "error: $*" >&2; exit 1; }
say() { echo "-- $*"; }

[ -n "$primary_user" ] || { usage >&2; fail "--user is required"; }
if [ -n "$cresset_url$cresset_token_file" ]; then
    [ -n "$cresset_url" ] && [ -n "$cresset_token_file" ] \
        || fail "the notification relay address and token file go together"
    [ -r "$cresset_token_file" ] || fail "the installer cannot read the notification relay token file"
    [ -f "$payload/vendor/cresset_notify.py" ] || fail "the payload is missing the notification relay adapter"
fi
[ "$(uname -s)" = "Linux" ] || fail "this installer is for Linux"
if [ -z "$prefix" ]; then
    [ "$(id -u)" -eq 0 ] || fail "run as root, for example with sudo"
    command -v systemctl >/dev/null || fail "systemd is required"
    id "$primary_user" >/dev/null 2>&1 || fail "no such user: $primary_user"
fi
if [ -z "$prefix" ]; then
    [ "$install_hermes" = auto ] && install_hermes=1
    [ "$install_warp" = auto ] && install_warp=1
else
    [ "$install_hermes" = auto ] && install_hermes=0
    [ "$install_warp" = auto ] && install_warp=0
fi
for secret_file in "$minimax_key_file" "$warp_secret_file"; do
    [ -z "$secret_file" ] || [ -s "$secret_file" ] || fail "cannot read the secret file $secret_file"
done
if [ -n "$warp_org$warp_client_id$warp_secret_file" ] && { [ -z "$warp_org" ] || [ -z "$warp_client_id" ] || [ -z "$warp_secret_file" ]; }; then
    fail "--warp-org, --warp-client-id, and --warp-secret-file go together"
fi
command -v python3 >/dev/null || fail "python3 is required"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || fail "python 3.9 or newer is required"
for needed in src/hearth src/hearthd.py src/authkeys.py installer/systemd installer/place-desktop.sh; do
    [ -e "$payload/$needed" ] || fail "payload is missing $needed"
done

lib="$prefix/usr/local/lib/hearth"
bin="$prefix/usr/local/bin"
etc="$prefix/etc/hearth"
var="$prefix/var/lib/hearth"
logdir="$prefix/var/log/hearth"
units="$prefix/etc/systemd/system"

say "installing helper files"
install -d -m 755 "$(dirname "$lib")" "$bin" "$etc" "$logdir"
install -d -m 755 "$var"
install -d -m 700 "$etc/spool"
install -d -m 700 "$var/requests"

backup="$lib.old"
stage=""
launcher_stage=""
launcher_replaced=0
installed=0
backed_up=0
socket_restarted=0
cresset_changed=0
cresset_config_saved=0
cresset_token_saved=0
restore_cresset_file() {
    local file="$1" saved="$2"
    if [ "$saved" -eq 1 ]; then
        install -m 600 -T -- "$file.old" "$file"
    else
        rm -f -- "$file"
    fi || echo "error: cannot restore $file" >&2
}

finish_install() {
    local status="$1"
    trap - ERR EXIT
    set +e
    if [ "$status" -ne 0 ]; then
        if [ "$launcher_replaced" -eq 1 ]; then
            if [ -e "$launcher_stage/previous" ] || [ -L "$launcher_stage/previous" ]; then
                mv -fT -- "$launcher_stage/previous" "$bin/hearth"
            else
                rm -f -- "$bin/hearth"
            fi
        fi
        if [ "$cresset_changed" -eq 1 ]; then
            restore_cresset_file "$etc/cresset-token" "$cresset_token_saved"
            restore_cresset_file "$etc/cresset.json" "$cresset_config_saved"
        fi
        if [ "$installed" -eq 1 ]; then
            rm -rf -- "$lib"
        fi
        if [ "$backed_up" -eq 1 ]; then
            if ! mv -T -- "$backup" "$lib"; then
                echo "error: cannot restore the previous helper from $backup" >&2
            elif [ "$socket_restarted" -eq 1 ]; then
                systemctl restart hearth.socket
            fi
        fi
    elif [ "$backed_up" -eq 1 ]; then
        rm -rf -- "$backup" || status=$?
    fi
    if [ -n "$stage" ]; then
        rm -rf -- "$stage"
    fi
    if [ -n "$launcher_stage" ]; then
        rm -rf -- "$launcher_stage"
    fi
    exit "$status"
}

if [ -e "$backup" ]; then
    [ ! -e "$lib" ] || fail "a previous install left a backup at $backup"
    mv -T -- "$backup" "$lib"
fi
trap 'finish_install "$?"' ERR EXIT
stage=$(mktemp -d "$lib.new.XXXXXXXX")
chmod 755 "$stage"
cp -r "$payload/src/hearth" "$stage/hearth"
find "$stage/hearth" -name '__pycache__' -prune -exec rm -rf {} +
find "$stage/hearth" -type d -exec chmod 755 {} +
find "$stage/hearth" -type f -exec chmod 644 {} +
install -m 755 "$payload/src/hearthd.py" "$stage/hearthd.py"
install -m 755 "$payload/src/authkeys.py" "$stage/authkeys.py"
install -m 755 "$payload/installer/place-desktop.sh" "$stage/place-desktop.sh"
adapter="$payload/vendor/cresset_notify.py"
if [ ! -f "$adapter" ] && [ -f "$etc/cresset.json" ]; then
    adapter="$lib/cresset_notify.py"
    [ -f "$adapter" ] || fail "the existing notification relay needs an adapter in the payload"
fi
if [ -f "$adapter" ]; then
    install -m 644 "$adapter" "$stage/cresset_notify.py"
    (cd "$stage" && PYTHONPATH="$PWD" python3 -s -B -c 'import cresset_notify')
fi
chmod -R go-w "$stage"
(cd "$stage" && PYTHONPATH="$PWD" python3 -s -B -c 'import hearthd, authkeys; from hearth import cli')

if [ -e "$lib" ]; then
    mv -T -- "$lib" "$backup"
    backed_up=1
fi
mv -T -- "$stage" "$lib"
installed=1

launcher_stage=$(mktemp -d "$bin/.hearth.XXXXXXXX")
if [ -e "$bin/hearth" ] || [ -L "$bin/hearth" ]; then
    cp -pP -- "$bin/hearth" "$launcher_stage/previous"
fi
python3 -I -B - "$launcher_stage/hearth" "$lib/hearth/cli.py" <<'PY'
import os, shlex, sys
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write("#!/bin/sh\nexec /usr/bin/python3 -I -B " + shlex.quote(sys.argv[2]) + ' "$@"\n')
os.chmod(sys.argv[1], 0o755)
PY
mv -fT -- "$launcher_stage/hearth" "$bin/hearth"
launcher_replaced=1

say "writing configuration"
if [ ! -f "$etc/config.json" ]; then
    python3 - "$etc/config.json" "$device" "$primary_user" "$admin_name" <<'EOF'
import json, sys
path, device, user, admin = sys.argv[1:5]
config = {"device": device, "primary_user": user, "sender": "hearth-" + device}
if admin:
    config["admin_name"] = admin
with open(path, "w", encoding="utf-8") as handle:
    json.dump(config, handle, indent=2)
EOF
    chmod 644 "$etc/config.json"
elif [ -n "$admin_name" ]; then
    python3 - "$etc/config.json" "$admin_name" <<'EOF'
import json, sys
path, admin = sys.argv[1:3]
with open(path, encoding="utf-8") as handle:
    config = json.load(handle)
config["admin_name"] = admin
with open(path, "w", encoding="utf-8") as handle:
    json.dump(config, handle, indent=2)
EOF
fi

if [ "$owner_approval_only" -eq 1 ]; then
    python3 - "$etc/policy.json" <<'EOF'
import json, os, sys
path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as handle:
        policy = json.load(handle)
except FileNotFoundError:
    policy = {}
policy["self_approve"] = False
with open(path, "w", encoding="utf-8") as handle:
    json.dump(policy, handle, indent=2)
os.chmod(path, 0o644)
EOF
fi

if [ -n "$cresset_url" ] && [ -n "$cresset_token_file" ]; then
    if [ -f "$etc/cresset.json" ]; then
        install -m 600 -T -- "$etc/cresset.json" "$etc/cresset.json.old"
        cresset_config_saved=1
    fi
    if [ -f "$etc/cresset-token" ]; then
        install -m 600 -T -- "$etc/cresset-token" "$etc/cresset-token.old"
        cresset_token_saved=1
    fi
    cresset_changed=1
    if ! [ "$cresset_token_file" -ef "$etc/cresset-token" ]; then
        install -m 600 "$cresset_token_file" "$etc/cresset-token"
    fi
    python3 - "$etc/cresset.json" "$cresset_url" "$etc/cresset-token" <<'EOF'
import json, sys
path, url, token_path = sys.argv[1:4]
config = {
    "url": url,
    "token_key": "hearth",
    "secret_command": ["cat", token_path],
    "default_mode": "cresset",
    "timeout_seconds": 6,
}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(config, handle, indent=2)
EOF
    chmod 600 "$etc/cresset.json"
fi

if [ -n "$admin_key" ]; then
    [ -r "$admin_key" ] || fail "cannot read the admin public key"
    install -m 644 "$admin_key" "$etc/admin_authorized_keys"
fi

mdm_dir="$prefix/var/lib/cloudflare-warp"
if [ -n "$warp_client_id" ]; then
    say "writing the WARP enrollment for team $warp_org"
    install -d -m 755 "$mdm_dir"
    WARP_ORG="$warp_org" WARP_ID="$warp_client_id" python3 - "$warp_secret_file" "$mdm_dir/mdm.xml" <<'PY'
import os, sys
from xml.sax.saxutils import escape

secret = open(sys.argv[1], encoding="utf-8").read().strip()
strings = [("organization", os.environ["WARP_ORG"]), ("auth_client_id", os.environ["WARP_ID"]),
           ("auth_client_secret", secret), ("service_mode", "warp")]
lines = ["<dict>"]
lines += ["  <key>%s</key><string>%s</string>" % (key, escape(value)) for key, value in strings]
lines += ["  <key>auto_connect</key><integer>1</integer>", "  <key>onboarding</key><false/>",
          "  <key>switch_locked</key><false/>", "</dict>", ""]
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines))
os.chmod(sys.argv[2], 0o600)
PY
fi

if [ -n "$prefix" ]; then
    say "prefix install done, services untouched"
    exit 0
fi

say "installing services"
operator=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["primary_user"])' "$etc/config.json")
getent group hearth >/dev/null || groupadd --system hearth
usermod -a -G hearth -- "$operator"
install -m 644 "$payload/installer/systemd/hearth.socket" "$units/hearth.socket"
install -m 644 "$payload/installer/systemd/hearth@.service" "$units/hearth@.service"
install -m 644 "$payload/installer/systemd/hearth-maintenance.service" "$units/hearth-maintenance.service"
install -m 644 "$payload/installer/systemd/hearth-maintenance.timer" "$units/hearth-maintenance.timer"
install -m 644 "$payload/installer/systemd/hearth-poll.service" "$units/hearth-poll.service"
install -m 644 "$payload/installer/systemd/hearth-poll.timer" "$units/hearth-poll.timer"
systemctl daemon-reload
systemctl enable hearth.socket
socket_restarted=1
systemctl restart hearth.socket
systemctl enable --now hearth-poll.timer
if [ "$enable_nightly" -eq 1 ]; then
    systemctl enable --now hearth-maintenance.timer
fi

if [ -n "$admin_key" ]; then
    say "setting up the administrator account"
    id hearth-admin >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash hearth-admin
    printf 'hearth-admin ALL=(ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/hearth-admin
    chmod 440 /etc/sudoers.d/hearth-admin
    visudo -cf /etc/sudoers.d/hearth-admin >/dev/null || { rm -f /etc/sudoers.d/hearth-admin; fail "sudoers check failed"; }
    dropin=/etc/ssh/sshd_config.d/50-hearth.conf
    cat > "$dropin" <<'EOF'
Match User hearth-admin
    AuthorizedKeysFile none
    AuthorizedKeysCommand /usr/local/lib/hearth/authkeys.py
    AuthorizedKeysCommandUser root
    AuthenticationMethods publickey
    PasswordAuthentication no
EOF
    if sshd -t 2>/dev/null; then
        systemctl reload sshd 2>/dev/null || systemctl reload ssh
    else
        rm -f "$dropin"
        fail "the sshd check failed, so the sign-in rule was removed"
    fi
fi

as_primary() (
    cd / && runuser -u "$primary_user" -- "$@"
)

skills_root="$(getent passwd "$primary_user" | cut -d: -f6)/.hermes/skills/devops"
say "adding the Hermes skills"
for skill_dir in "$payload"/hermes-skill/*/; do
    skill_dest="$skills_root/$(basename "$skill_dir")"
    as_primary install -d -m 755 "$skill_dest"
    as_primary sh -c '
        temp=$(mktemp "$1/.SKILL.XXXXXXXX") || exit
        trap '\''rm -f -- "$temp"'\'' EXIT
        cat > "$temp" && chmod 644 "$temp" && mv -fT -- "$temp" "$1/SKILL.md"
    ' sh "$skill_dest" < "$skill_dir/SKILL.md"
done

if [ "$install_warp" -eq 1 ]; then
    if command -v warp-cli >/dev/null; then
        say "Cloudflare WARP is already installed"
    else
        say "installing Cloudflare WARP"
        . /etc/os-release 2>/dev/null || true
        if command -v rpm-ostree >/dev/null; then
            curl -fsSL https://pkg.cloudflareclient.com/cloudflare-warp-ascii.repo -o /etc/yum.repos.d/cloudflare-warp.repo
            rpm-ostree install --idempotent cloudflare-warp
            say "WARP is layered into the next system image: restart this computer (when no game is running) to finish"
        elif command -v dnf >/dev/null; then
            curl -fsSL https://pkg.cloudflareclient.com/cloudflare-warp-ascii.repo -o /etc/yum.repos.d/cloudflare-warp.repo
            dnf -y install cloudflare-warp
        elif command -v apt-get >/dev/null; then
            curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | gpg --yes --dearmor --output /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
            echo "deb [signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ ${VERSION_CODENAME:-stable} main" > /etc/apt/sources.list.d/cloudflare-client.list
            apt-get update
            apt-get -y install cloudflare-warp
        else
            say "no supported package manager for WARP; install it by hand"
        fi
    fi
    if command -v warp-cli >/dev/null; then
        systemctl enable --now warp-svc.service || say "could not start the WARP service"
        warp-cli --accept-tos connect >/dev/null 2>&1 || true
    fi
fi

if [ "$install_hermes" -eq 1 ]; then
    say "installing Hermes for $primary_user with the upstream installer"
    as_primary bash -c 'cd "$HOME" && curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash -s -- --non-interactive'
    if [ -n "$minimax_key_file" ]; then
        say "making MiniMax-M4 the Hermes default for $primary_user"
        user_home=$(getent passwd "$primary_user" | cut -d: -f6)
        as_primary env HOME="$user_home" python3 -c '
import os, re, sys
key = sys.stdin.read().strip()
path = os.path.join(os.environ["HOME"], ".hermes", ".env")
os.makedirs(os.path.dirname(path), exist_ok=True)
try:
    lines = open(path, encoding="utf-8").read().split("\n")
except FileNotFoundError:
    lines = []
lines = [line for line in lines if not re.match(r"MINIMAX_API_KEY=", line)]
while lines and lines[-1] == "":
    lines.pop()
lines.append("MINIMAX_API_KEY=" + key)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines) + "\n")
os.chmod(path, 0o600)
' < "$minimax_key_file"
        as_primary env HOME="$user_home" bash -lc 'cd "$HOME" && hermes config set model.provider minimax && hermes config set model.default MiniMax-M4'
    fi
    # Hermes Desktop is part of a normal install. Its build is heavy, so it runs after the install
    # at nice 19 with idle I/O, and it waits until pgrep no longer sees reaper launching a Steam app.
    # Progress: ~/.hermes/logs/desktop-build.log
    if [ -z "$prefix" ] && command -v systemd-run >/dev/null; then
        say "queuing the Hermes Desktop build (low priority, waits until reaper is not launching a Steam app)"
        unit=hearth-hermes-desktop-build
        systemctl reset-failed "$unit.service" 2>/dev/null || true
        if systemctl is-active --quiet "$unit.service"; then
            say "a Hermes Desktop build is already queued"
        else
            systemd-run --unit="$unit" --uid="$primary_user" --working-directory=/ --nice=19 -p CPUWeight=10 -p IOSchedulingClass=idle \
                -p TimeoutStartSec=infinity --description="Build Hermes Desktop once reaper is not launching a Steam app" \
                bash -lc 'until ! pgrep -f "reaper SteamLaunch [A]ppId=" >/dev/null; do sleep 300; done
                    cd "$HOME"; mkdir -p .hermes/logs
                    {
                        echo "start $(date)"
                        hermes desktop --build-only
                        status=$?
                        echo "exit $status $(date)"
                        if [ "$status" -eq 0 ]; then /usr/local/lib/hearth/place-desktop.sh || true; fi
                    } >> .hermes/logs/desktop-build.log 2>&1' >/dev/null
        fi
    else
        say "skipping the Hermes Desktop build (no systemd here); run: hermes desktop --build-only"
    fi
fi

/usr/local/bin/hearth ping
say "done"
