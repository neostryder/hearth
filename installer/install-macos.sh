#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
umask 022

payload=$(dirname "${BASH_SOURCE[0]}")/..
prefix=""
device=$(hostname -s 2>/dev/null || echo device)
primary_user=""
install_hermes=auto
install_warp=auto
warp_org=""
warp_client_id=""
warp_secret_file=""
wireguard_config=""
minimax_key_file=""
enable_nightly=0
owner_approval_only=0
admin_key=""
cresset_url=""
cresset_token_file=""

usage() {
    cat <<'EOF'
usage: install-macos.sh [options]
  --user NAME              the person who uses this computer (required)
  --device NAME            short name for this computer (default: hostname)
  --payload DIR            folder holding src, vendor, hermes-skill and installer
  --cresset-url URL        Cresset address for approval requests
  --cresset-token-file F   file holding this device's Cresset send token
  --ssh-admin-key FILE     public key that may sign in as hearth-admin
  --enable-nightly         turn on nightly maintenance
  --owner-approval-only    only the owner can approve requests outside the auto list
  --hermes                 install Hermes and queue the low priority Desktop build
                           (this is the default; --no-hermes skips it)
  --minimax-key-file F     file holding a MiniMax API key; makes MiniMax-M4 the Hermes default
  --warp-org NAME          Cloudflare Zero Trust team name for WARP
  --warp-client-id ID      Access service token client id used to enroll WARP without a login
  --warp-secret-file F     file holding that service token's client secret
  --no-warp                do not install or start Cloudflare WARP
  --wireguard-config FILE  install a system WireGuard tunnel from FILE
  --prefix DIR             install under DIR without touching services (testing)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --user|--device|--payload|--cresset-url|--cresset-token-file|--ssh-admin-key|--minimax-key-file|--warp-org|--warp-client-id|--warp-secret-file|--wireguard-config|--prefix)
            case "${2-}" in
                ""|-h|--*) echo "missing value for $1" >&2; usage >&2; exit 2 ;;
            esac
            ;;
    esac
    case "$1" in
        --user) primary_user="$2"; shift 2 ;;
        --device) device="$2"; shift 2 ;;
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
        --wireguard-config) wireguard_config="$2"; shift 2 ;;
        --desktop) shift ;;
        --prefix) prefix="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

for path_var in payload cresset_token_file admin_key minimax_key_file warp_secret_file wireguard_config; do
    case "${!path_var}" in
        ""|/*) ;;
        *) printf -v "$path_var" '%s/%s' "$PWD" "${!path_var}" ;;
    esac
done

fail() { echo "error: $*" >&2; exit 1; }
say() { echo "-- $*"; }

case "$primary_user" in
    ""|[!A-Za-z0-9]*|*[!A-Za-z0-9_.-]*) fail "--user requires a valid account name" ;;
esac
[[ "$device" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$ ]] \
    || fail "--device requires 1 to 41 letters, digits, dots, underscores, or hyphens, starting with a letter or digit"
if [ -n "$cresset_url$cresset_token_file" ]; then
    [ -n "$cresset_url" ] && [ -n "$cresset_token_file" ] \
        || fail "--cresset-url and --cresset-token-file go together"
    [ -r "$cresset_token_file" ] || fail "cannot read the Cresset token file"
fi
if [ -n "$admin_key" ]; then
    [ -f "$admin_key" ] && [ -r "$admin_key" ] || fail "cannot read the admin public key"
    if ! awk '/PRIVATE KEY/ {exit 1} END {if (NR != 1) exit 1}' < "$admin_key" \
        || ! ssh-keygen -l -f "$admin_key" >/dev/null 2>&1; then
        fail "--ssh-admin-key requires a single-line SSH public key"
    fi
fi
[ "$(uname -s)" = Darwin ] || fail "this installer is for macOS"
if [ -z "$prefix" ]; then
    [ "$(id -u)" -eq 0 ] || fail "run as root, for example with sudo"
    primary_uid=$(id -u "$primary_user") || fail "no such user: $primary_user"
    [ "$primary_uid" -ne 0 ] || fail "the primary user must not be root"
    [ "$install_hermes" = auto ] && install_hermes=1
    [ "$install_warp" = auto ] && install_warp=1
else
    mkdir -p "$prefix"
    prefix=$(cd "$prefix" && pwd -P)
    [ "$prefix" != / ] || fail "--prefix must be a test directory"
fi
for input in "$minimax_key_file" "$warp_secret_file" "$wireguard_config"; do
    [ -z "$input" ] || { [ -r "$input" ] && [ -s "$input" ]; } || fail "cannot read a supplied secret file"
done
if [ -n "$warp_org$warp_client_id$warp_secret_file" ] && { [ -z "$warp_org" ] || [ -z "$warp_client_id" ] || [ -z "$warp_secret_file" ]; }; then
    fail "--warp-org, --warp-client-id, and --warp-secret-file go together"
fi
python3=/usr/bin/python3
"$python3" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || fail "install the Command Line Tools for Python 3.9 or newer"
for needed in src/hearth src/hearthd.py src/authkeys.py vendor/cresset_notify.py installer/launchd hermes-skill; do
    [ -e "$payload/$needed" ] || fail "payload is missing $needed"
done

lib="$prefix/usr/local/lib/hearth"
bin="$prefix/usr/local/bin"
etc="$prefix/etc/hearth"
var="$prefix/var/db/hearth"
logdir="$prefix/var/log/hearth"
units="$prefix/Library/LaunchDaemons"
wg_dir="$prefix/usr/local/etc/wireguard"

sshd_effective() {
    /usr/sbin/sshd -T "$@" | LC_ALL=C awk '
        match($0, /^[[:space:]]*[^[:space:]]+[[:space:]]+/) {
            value = substr($0, RLENGTH + 1)
            if (value ~ /^".*"$/) value = substr(value, 2, length(value) - 2)
            print tolower($1) " " value
        }'
}

directory_command() {
    local probe=0 output status=0
    if [ "$1" = --probe ]; then
        probe=1
        shift
    fi
    output=$("$@" 2>&1) || status=$?
    if [ "$probe" -eq 1 ]; then
        # dscl can report a missing key with exit status zero.
        case "$output" in
            'No such key:'*|*eDSAttributeNotFound*|*eDSAttributeDoesNotExist*|*eDSRecordNotFound*|*-14134*|*-14136*|*-14137*) return 1 ;;
        esac
    fi
    if [ "$status" -eq 0 ]; then
        [ -z "$output" ] || printf '%s\n' "$output"
        return 0
    fi
    [ -z "$output" ] || printf '%s\n' "$output" >&2
    if grep -Eqi 'eDSPermissionError|-14120|permission (denied|error)|operation not permitted|not authorized' <<< "$output"; then
        printf '%s failed. On recent macOS the calling process usually lacks Full Disk Access or App Management in System Settings > Privacy & Security. Grant Terminal Full Disk Access, then run the same command from Terminal at the Mac.\n' "$*" >&2
    fi
    [ "$probe" -eq 0 ] || return 2
    return "$status"
}

set_admin_attribute() {
    local account=/Users/hearth-admin attribute="$1" value="${2-}" current status=0
    current=$(directory_command --probe dscl . -read "$account" "$attribute") || status=$?
    [ "$status" -le 1 ] || return "$status"
    if [ "$status" -eq 0 ]; then
        case "$current" in
            "$attribute: "?*)
                # Existing IDs may already own files or be bound to the directory record.
                case "$attribute" in UniqueID|GeneratedUID) return 0 ;; esac
                [ "$current" != "$attribute: $value" ] || return 0
                ;;
            "$attribute:"|"$attribute: ") ;;
            *) echo "error: cannot read $attribute for hearth-admin" >&2; return 1 ;;
        esac
    fi
    case "$attribute" in
        UniqueID)
            value=499
            while id "$value" >/dev/null 2>&1; do
                value=$((value - 1))
                [ "$value" -ge 400 ] || fail "no unused system user ID for hearth-admin"
            done
            ;;
        GeneratedUID) value=$(uuidgen) || return "$?" ;;
        IsHidden) dscl . -create "$account" "$attribute" "$value" >/dev/null 2>&1; return "$?" ;;
    esac
    directory_command dscl . -create "$account" "$attribute" "$value"
}

is_admin() {
    local account="$1" uid
    case "$account" in
        ""|root|[!A-Za-z0-9]*|*[!A-Za-z0-9_.-]*) return 1 ;;
    esac
    directory_command --probe dscl . -read "/Users/$account" UniqueID >/dev/null || return 1
    uid=$(id -u "$account") && [ "$uid" -ne 0 ] || return 1
    directory_command dseditgroup -o checkmember -m "$account" admin | grep -q '^yes '
}

select_brew_user() {
    local owner uid path="$brew_prefix"
    if [ ! -d "$path" ] && [ "$brew_prefix" = /usr/local/Homebrew ]; then
        path="$brew"
    fi
    if [ -e "$path" ]; then
        owner=$(stat -L -f %Su "$path") && uid=$(id -u "$owner") && [ "$uid" -ne 0 ] || return 1
        printf '%s\n' "$owner"
    elif is_admin "${SUDO_USER-}"; then
        printf '%s\n' "$SUDO_USER"
    elif is_admin "$primary_user"; then
        printf '%s\n' "$primary_user"
    fi
}

as_primary() (
    cd / && sudo -n -u "$primary_user" -H env HOME="$user_home" PATH="$user_path" "$@"
)

as_brew() (
    cd / && sudo -n -u "$brew_user" -H env PATH=/usr/bin:/bin:/usr/sbin:/sbin "$@"
)

require_trusted_paths() {
    # These paths hold code or configuration that a system job uses as root.
    local runner=("$python3")
    if [ "${1-}" = --brew ]; then
        runner=(as_brew "$python3")
        shift
    fi
    "${runner[@]}" -s - "$@" <<'PY'
import grp, os, pwd, sys
from pathlib import Path

admin = grp.getgrnam("admin").gr_gid
trusted_groups = {admin, grp.getgrnam("wheel").gr_gid}
args = sys.argv[1:]
required = args[:1] == ["--required"]
if required:
    args = args[1:]
for arg in args:
    path = Path(arg)
    if required and not path.is_file():
        sys.exit("error: a system job needs a regular file at " + str(path))
    for base in (path, path.resolve()):
        for entry in (base, *base.parents):
            if not entry.exists():
                continue
            info = entry.stat()
            owner = pwd.getpwuid(info.st_uid)
            if ((info.st_uid and admin not in os.getgrouplist(owner.pw_name, owner.pw_gid))
                    or info.st_mode & 0o002
                    or (info.st_mode & 0o020 and info.st_gid not in trusted_groups)):
                sys.exit("error: a system job needs an administrator-controlled path: " + str(entry))
PY
}

install_shared_dirs() {
    local dir
    for dir in "$@"; do
        [ -d "$dir" ] || install -d -m 755 "$dir"
    done
}

if [ -z "$prefix" ]; then
    require_trusted_paths "$lib" "$bin" "$etc" "$var" "$logdir" "$units"
fi

brew_user=""
if [ -z "$prefix" ]; then
    user_home=$(directory_command dscl . -read "/Users/$primary_user" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
    [ -n "$user_home" ] || fail "cannot find the primary user's home"
    user_path="/opt/homebrew/bin:/usr/local/bin:$user_home/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

    if [ -z "${SUDO_USER-}" ]; then
        say "running as root without SUDO_USER"
    fi
    if [ "$(uname -m)" = arm64 ]; then
        brew_prefix=/opt/homebrew
        brew_bin="$brew_prefix/bin"
        brew_installer=https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh
    else
        brew_prefix=/usr/local/Homebrew
        brew_bin=/usr/local/bin
        # Homebrew/install#1140 removed Intel macOS from the upstream installer.
        brew_installer=https://raw.githubusercontent.com/Homebrew/install/df3c2556141c012eaba0453ede7a1bd4f05b824c/install.sh
    fi
    brew="$brew_bin/brew"
    brew_user=$(select_brew_user || true)
    brew_help="An administrator must set up Homebrew under their account, then rerun this installer through sudo."
    if [ -z "$brew_user" ]; then
        if [ -n "$wireguard_config" ]; then
            fail "WireGuard needs wireguard-tools. $brew_help"
        fi
        say "skipping Homebrew steps. $brew_help"
    elif [ -n "$wireguard_config" ]; then
        is_admin "$brew_user" || fail "the system WireGuard job needs an administrator-owned Homebrew installation"
        require_trusted_paths "$wg_dir" "$wg_dir/hearth.conf"
        if [ ! -x "$brew" ]; then
            say "installing Homebrew for WireGuard as $brew_user"
            as_brew bash -c '
                script=$(curl -fsSL "$1") && exec bash -c "$script"
            ' bash "$brew_installer" || fail "set up Homebrew as $brew_user, then rerun with --wireguard-config"
        fi
        require_trusted_paths --brew --required "$brew"
        as_brew "$brew" install wireguard-tools || fail "run brew install wireguard-tools as $brew_user, then rerun with --wireguard-config"
        require_trusted_paths --brew --required "$brew_bin/bash" "$brew_bin/wg" "$brew_bin/wg-quick" "$brew_bin/wireguard-go"
    fi
fi

install_shared_dirs "$(dirname "$lib")" "$bin" "$units"
install -d -m 755 "$etc" "$var" "$logdir"
install -d -m 700 "$etc/spool" "$var/requests"
install -d -m 750 "$var/sock"

backup="$lib.old"
stage=""
rollback=""
file_count=0
job_count=0
files=()
jobs=()
jobs_loaded=()
jobs_disabled=()

save_file() {
    local file="$1"
    if [ -L "$file" ] || { [ -e "$file" ] && [ ! -f "$file" ]; }; then
        fail "expected a regular file at $file"
    fi
    files[$file_count]="$file"
    if [ -f "$file" ]; then
        cp -p "$file" "$rollback/$file_count"
    fi
    file_count=$((file_count + 1))
}

finish_install() {
    local status="$1" i file label
    trap '' INT TERM
    trap - EXIT
    set +e
    if [ "$status" -ne 0 ]; then
        for ((i=job_count-1; i>=0; i--)); do
            launchctl bootout "system/${jobs[$i]}" >/dev/null 2>&1
        done
        for ((i=file_count-1; i>=0; i--)); do
            file=${files[$i]}
            if [ -f "$rollback/$i" ]; then
                cp -p "$rollback/$i" "$file" || echo "error: cannot restore $file" >&2
            else
                rm -f "$file"
            fi
        done
        # A signal can arrive after a rename completes and before the next shell command.
        if [ -n "$stage" ] && [ ! -e "$stage" ]; then
            rm -rf "$lib"
        fi
        if [ -e "$backup" ]; then
            mv "$backup" "$lib" || echo "error: cannot restore the previous helper from $backup" >&2
        fi
        for ((i=0; i<job_count; i++)); do
            label=${jobs[$i]}
            if [ "${jobs_disabled[$i]}" -eq 1 ]; then
                launchctl disable "system/$label"
            else
                launchctl enable "system/$label"
            fi
            if [ "${jobs_loaded[$i]}" -eq 1 ]; then
                launchctl bootstrap system "$units/$label.plist" || echo "error: cannot restore $label" >&2
            fi
        done
    elif [ -e "$backup" ]; then
        rm -rf "$backup" || status=$?
    fi
    if [ -n "$stage" ]; then
        rm -rf "$stage"
    fi
    if [ -n "$rollback" ]; then
        rm -rf "$rollback"
    fi
    exit "$status"
}

save_job() {
    local label="$1"
    jobs[$job_count]="$label"
    jobs_loaded[$job_count]=0
    jobs_disabled[$job_count]=0
    if launchctl print "system/$label" >/dev/null 2>&1; then
        jobs_loaded[$job_count]=1
    fi
    if launchctl print-disabled system | grep -E "\"$label\"[[:space:]]*=>[[:space:]]*(disabled|true)" >/dev/null; then
        jobs_disabled[$job_count]=1
    fi
    job_count=$((job_count + 1))
    if [ "${jobs_loaded[$((job_count - 1))]}" -eq 1 ]; then
        launchctl bootout "system/$label"
    fi
}

deploy_job() {
    local source="$1" enabled="$2" label
    label=$(basename "$source" .plist)
    save_file "$units/$label.plist"
    if [ -n "$prefix" ]; then
        install -m 644 "$source" "$units/$label.plist"
        return
    fi
    save_job "$label"
    install -m 644 -o root -g wheel "$source" "$units/$label.plist"
    if [ "$enabled" -eq 1 ]; then
        launchctl enable "system/$label"
        launchctl bootstrap system "$units/$label.plist"
    else
        launchctl disable "system/$label"
    fi
}

say "staging helper files"
if [ -e "$backup" ]; then
    [ ! -e "$lib" ] || fail "a previous install left a backup at $backup"
    mv "$backup" "$lib"
fi
trap 'finish_install "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
rollback=$(mktemp -d "$lib.rollback.XXXXXXXX")
stage=$(mktemp -d "$lib.new.XXXXXXXX")
chmod 755 "$stage"
cp -R "$payload/src/hearth" "$stage/hearth"
find "$stage/hearth" -name '__pycache__' -prune -exec rm -rf {} '+'
find "$stage/hearth" -type d -exec chmod 755 {} '+'
find "$stage/hearth" -type f -exec chmod 644 {} '+'
install -m 755 "$payload/src/hearthd.py" "$stage/hearthd.py"
install -m 755 "$payload/src/authkeys.py" "$stage/authkeys.py"
install -m 644 "$payload/vendor/cresset_notify.py" "$stage/cresset_notify.py"
chmod -R go-w "$stage"
(cd "$stage" && PYTHONPATH="$PWD" "$python3" -s -B -c 'import hearthd, authkeys, cresset_notify; from hearth import cli')

if [ -e "$lib" ]; then
    mv "$lib" "$backup"
fi
mv "$stage" "$lib"
save_file "$bin/hearth"
HEARTH_LIB="$lib" "$python3" - "$bin/hearth" <<'PY'
import os, shlex, sys
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write("#!/bin/sh\nPYTHONPATH=" + shlex.quote(os.environ["HEARTH_LIB"])
                 + ' exec /usr/bin/python3 -s -m hearth.cli "$@"\n')
os.chmod(sys.argv[1], 0o755)
PY

say "writing configuration"
save_file "$etc/config.json"
"$python3" - "$etc/config.json" "$device" "$primary_user" "$brew_user" "$prefix" <<'PY'
import json, sys
path, device, user, brew_user, prefix = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
except FileNotFoundError:
    config = {"device": device, "sender": "hearth-" + device}
updated = {**config, "primary_user": user}
if not prefix:
    if brew_user:
        updated["brew_user"] = brew_user
    else:
        updated.pop("brew_user", None)
if config != updated:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(updated, handle, indent=2)
PY

if [ "$owner_approval_only" -eq 1 ]; then
    save_file "$etc/policy.json"
    "$python3" - "$etc/policy.json" <<'PY'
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
PY
fi

if [ -n "$cresset_url" ] && [ -n "$cresset_token_file" ]; then
    for file in "$etc/cresset-token" "$etc/cresset.json"; do
        save_file "$file"
        if [ -f "$file" ]; then
            save_file "$file.old"
            install -m 600 "$file" "$file.old"
        fi
    done
    if ! [ "$cresset_token_file" -ef "$etc/cresset-token" ]; then
        install -m 600 "$cresset_token_file" "$etc/cresset-token"
    fi
    (umask 077
     "$python3" - "$etc/cresset.json" "$cresset_url" "$etc/cresset-token" <<'PY'
import json, os, sys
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
os.chmod(path, 0o600)
PY
    )
elif [ ! -f "$etc/cresset.json" ]; then
    say "no Cresset settings given, so approval requests will wait locally until they are set"
fi

if [ -n "$admin_key" ]; then
    save_file "$etc/admin_authorized_keys"
    if ! [ "$admin_key" -ef "$etc/admin_authorized_keys" ]; then
        install -m 644 "$admin_key" "$etc/admin_authorized_keys"
    fi
fi

if [ -n "$warp_client_id" ]; then
    # Newer macOS releases may require an MDM profile for Managed Preferences.
    # This plist path has not been verified on a real Mac.
    mdm_dir="$prefix/Library/Managed Preferences"
    mdm="$mdm_dir/com.cloudflare.warp.plist"
    install_shared_dirs "$mdm_dir"
    save_file "$mdm"
    "$python3" - "$warp_org" "$warp_client_id" "$warp_secret_file" "$rollback/warp.plist" <<'PY'
import os, plistlib, sys
org, client, source, destination = sys.argv[1:]
with open(source, encoding="utf-8") as handle:
    secret = handle.read().strip()
fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "wb") as handle:
    plistlib.dump({"organization": org, "auth_client_id": client, "auth_client_secret": secret,
                   "service_mode": "warp", "auto_connect": 1, "onboarding": False,
                   "switch_locked": False}, handle)
PY
    install -m 600 "$rollback/warp.plist" "$mdm"
fi

if [ -n "$prefix" ]; then
    for label in helper poll maintenance; do
        deploy_job "$payload/installer/launchd/com.hearth.$label.plist" 0
    done
    if [ -n "$wireguard_config" ]; then
        [ -d "$wg_dir" ] || install -d -m 700 "$wg_dir"
        save_file "$wg_dir/hearth.conf"
        if ! [ "$wireguard_config" -ef "$wg_dir/hearth.conf" ]; then
            install -m 600 "$wireguard_config" "$wg_dir/hearth.conf"
        fi
        deploy_job "$payload/installer/launchd/com.hearth.wireguard.plist" 0
    fi
    say "skipping the Hermes Desktop build under --prefix"
    say "prefix install done, services untouched"
    exit 0
fi

say "installing services"
directory_command --probe dscl . -read /Groups/hearth >/dev/null || {
    [ "$?" -eq 1 ] || exit 1
    directory_command dseditgroup -o create -q hearth
}
directory_command dseditgroup -o edit -a "$primary_user" -t user hearth
chown root:hearth "$var/sock"
chmod 750 "$var/sock"
deploy_job "$payload/installer/launchd/com.hearth.helper.plist" 1
poll=0
[ ! -f "$etc/cresset.json" ] || poll=1
deploy_job "$payload/installer/launchd/com.hearth.poll.plist" "$poll"
if [ "$enable_nightly" -eq 0 ] && [ -f "$units/com.hearth.maintenance.plist" ]; then
    nightly_state=$(launchctl print-disabled system)
    if grep -Eq '"com\.hearth\.maintenance"[[:space:]]*=>[[:space:]]*(enabled|false)[[:space:],]*$' <<< "$nightly_state"; then
        enable_nightly=1
    fi
fi
deploy_job "$payload/installer/launchd/com.hearth.maintenance.plist" "$enable_nightly"

if [ -n "$admin_key" ]; then
    say "setting up the administrator account"
    set_admin_attribute UniqueID
    set_admin_attribute PrimaryGroupID 20
    set_admin_attribute UserShell /bin/zsh
    set_admin_attribute NFSHomeDirectory /var/hearth-admin
    set_admin_attribute Password '*'
    set_admin_attribute GeneratedUID
    if ! set_admin_attribute IsHidden 1; then
        loginwindow=/Library/Preferences/com.apple.loginwindow
        if ! defaults read "$loginwindow" HiddenUsersList 2>/dev/null | grep -E '^[[:space:]]*"?hearth-admin"?,?[[:space:]]*$' >/dev/null \
            && ! defaults write "$loginwindow" HiddenUsersList -array-add hearth-admin >/dev/null 2>&1; then
            say "warning: could not add hearth-admin to the login window's hidden users"
        fi
    fi
    install -d -m 700 -o hearth-admin -g staff /var/hearth-admin
    if directory_command --probe dscl . -read /Groups/com.apple.access_ssh >/dev/null; then
        directory_command dseditgroup -o edit -a hearth-admin -t user com.apple.access_ssh
    else
        [ "$?" -eq 1 ]
    fi
    install_shared_dirs /etc/sudoers.d /etc/ssh/sshd_config.d
    sudoers=/etc/sudoers.d/hearth-admin
    save_file "$sudoers"
    (umask 077; printf 'hearth-admin ALL=(ALL) NOPASSWD: ALL\n' > "$rollback/sudoers")
    chmod 440 "$rollback/sudoers"
    visudo -cf "$rollback/sudoers" >/dev/null
    install -m 440 "$rollback/sudoers" "$sudoers"
    if ! awk '$1 ~ /^[@#]includedir$/ && $2 ~ /^\/(private\/)?etc\/sudoers\.d\/?$/ {found=1} END {exit !found}' /etc/sudoers; then
        save_file /etc/sudoers
        printf '\n#includedir /private/etc/sudoers.d\n' >> /etc/sudoers
    fi
    visudo -c >/dev/null

    sshd_config=/etc/ssh/sshd_config
    if ! awk 'tolower($1) == "include" {for (i=2; i<=NF && $i !~ /^#/; i++) if ($i == "/etc/ssh/sshd_config.d/*" || $i == "/private/etc/ssh/sshd_config.d/*") found=1} END {exit !found}' "$sshd_config"; then
        save_file "$sshd_config"
        { printf 'Include /etc/ssh/sshd_config.d/*\n'; cat "$sshd_config"; } > "$rollback/sshd_config"
        cat "$rollback/sshd_config" > "$sshd_config"
    fi
    dropin=/etc/ssh/sshd_config.d/50-hearth.conf
    save_file "$dropin"
    cat > "$dropin" <<'EOF'
Match User hearth-admin
    AuthorizedKeysFile none
    AuthorizedKeysCommand /usr/bin/python3 -s /usr/local/lib/hearth/authkeys.py
    AuthorizedKeysCommandUser root
    AuthenticationMethods publickey
    PasswordAuthentication no
EOF
    ssh-keygen -A
    /usr/sbin/sshd -t || fail "the sshd configuration check failed"
    sshd_effective -C user=hearth-admin,host=localhost,addr=127.0.0.1 \
        | grep -Fx 'authorizedkeyscommand /usr/bin/python3 -s /usr/local/lib/hearth/authkeys.py' >/dev/null \
        || fail "sshd is not using the Hearth key command"
    systemsetup -setremotelogin on >/dev/null 2>&1 \
        || say "turn on Remote Login in System Settings > General > Sharing"
fi

say "adding the Hermes skills"
for skill_dir in "$payload"/hermes-skill/*/; do
    [ -f "$skill_dir/SKILL.md" ] || continue
    if PYTHONPATH="$lib" "$python3" -s -B -c '
import sys
from hearth.system import skill_supports
with open(sys.argv[1], encoding="utf-8") as handle:
    sys.exit(not skill_supports(handle.read(), "macos"))
' "$skill_dir/SKILL.md"; then
        skill_dest="$user_home/.hermes/skills/devops/$(basename "$skill_dir")"
        skill_stage="$rollback/skill"
        cp -R "${skill_dir%/}" "$skill_stage"
        find "$skill_stage" -type d -exec chmod 755 {} '+'
        find "$skill_stage" -type f -exec chmod 644 {} '+'
        as_primary mkdir -p "$skill_dest"
        tar -cf - -C "$skill_stage" . | as_primary tar -xpf - -C "$skill_dest"
        rm -rf "$skill_stage"
    fi
done

queue_desktop() {
    local build=com.hearth.hermes-desktop-build cleanup=com.hearth.hermes-desktop-cleanup
    local state="$var/desktop-build"
    if launchctl list "$build" 2>/dev/null | grep -q '"PID"'; then
        say "a Hermes Desktop build is already queued"
        return
    fi
    say "queuing the Hermes Desktop build at low priority"
    install -d -m 700 -o "$primary_user" -g "$(id -gn "$primary_user")" "$state"
    as_primary rm -f "$state/done"
    "$python3" - "$rollback" "$units" "$state/done" "$primary_user" "$user_home" "$user_path" <<'PY'
import os, plistlib, sys
stage, units, done, user, home, path = sys.argv[1:]
build = "com.hearth.hermes-desktop-build"
cleanup = "com.hearth.hermes-desktop-cleanup"
jobs = [
    {"Label": build, "UserName": user, "Nice": 19, "LowPriorityIO": True, "RunAtLoad": True,
     "EnvironmentVariables": {"HOME": home, "PATH": path}, "WorkingDirectory": home,
     "ProgramArguments": ["/bin/sh", "-ec",
                          'trap \'status=$?; printf "%s\\n" "$status" > "$1.tmp" && mv -f "$1.tmp" "$1"\' EXIT; '
                          'mkdir -p .hermes/logs; hermes desktop --build-only >> .hermes/logs/desktop-build.log 2>&1',
                          build, done]},
    {"Label": cleanup, "StartInterval": 60,
     "ProgramArguments": ["/bin/sh", "-ec",
                          '[ -f "$1" ] || exit 0; /bin/launchctl bootout "system/$2" || true; '
                          '/bin/rm -f "$3/$2.plist" "$3/$4.plist"; exec /bin/launchctl bootout "system/$4"',
                          cleanup, done, build, units, cleanup]},
]
for job in jobs:
    with open(os.path.join(stage, job["Label"] + ".plist"), "wb") as handle:
        plistlib.dump(job, handle)
PY
    deploy_job "$rollback/$cleanup.plist" 1
    deploy_job "$rollback/$build.plist" 1
}

if [ "$install_hermes" -eq 1 ]; then
    say "installing Hermes for $primary_user with the upstream installer"
    hermes_install='cd "$HOME" && curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash -s -- --non-interactive'
    if ! as_primary bash -o pipefail -c "$hermes_install"; then
        echo "warning: the upstream Hermes installer failed for $primary_user" >&2
        printf "To retry as %s, run bash -o pipefail -c '%s'\n" "$primary_user" "$hermes_install" >&2
    fi
    if [ -n "$minimax_key_file" ]; then
        say "making MiniMax-M4 the Hermes default for $primary_user"
        as_primary "$python3" -c '
import os, re, sys
key = sys.stdin.read().strip()
path = os.path.join(os.environ["HOME"], ".hermes", ".env")
os.makedirs(os.path.dirname(path), exist_ok=True)
try:
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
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
        if ! as_primary hermes config set model.provider minimax; then
            echo "warning: setting the Hermes model provider failed for $primary_user" >&2
            printf 'To retry as %s, run hermes config set model.provider minimax\n' "$primary_user" >&2
        fi
        if ! as_primary hermes config set model.default MiniMax-M4; then
            echo "warning: setting the Hermes default model failed for $primary_user" >&2
            printf 'To retry as %s, run hermes config set model.default MiniMax-M4\n' "$primary_user" >&2
        fi
    fi
    queue_desktop
fi

if [ -n "$wireguard_config" ]; then
    [ -d "$wg_dir" ] || install -d -m 700 -o root -g wheel "$wg_dir"
    save_file "$wg_dir/hearth.conf"
    if ! [ "$wireguard_config" -ef "$wg_dir/hearth.conf" ]; then
        install -m 600 -o root -g wheel "$wireguard_config" "$wg_dir/hearth.conf"
    fi
    chmod 600 "$wg_dir/hearth.conf"
    chown root:wheel "$wg_dir/hearth.conf"
    "$python3" - "$payload/installer/launchd/com.hearth.wireguard.plist" "$rollback/com.hearth.wireguard.plist" "$brew_bin" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    job = plistlib.load(handle)
job["ProgramArguments"][-1] = sys.argv[3]
with open(sys.argv[2], "wb") as handle:
    plistlib.dump(job, handle)
PY
    deploy_job "$rollback/com.hearth.wireguard.plist" 1
fi

enroll_warp() {
    as_primary "$python3" - "$warp_cli" "$warp_org" <<'PY'
import re, subprocess, sys, time

cli, team = sys.argv[1:]


def run(*args, timeout=None):
    try:
        result = subprocess.run([cli, "--accept-tos", *args], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.decode("utf-8", errors="replace") if result.returncode == 0 else ""


def registration():
    output = run("registration", "show")
    orgs = re.findall(r"^[ \t]*Organization:[ \t]*(.*)$", output, re.IGNORECASE | re.MULTILINE)
    if orgs:
        org = orgs[0].strip()
        if len(orgs) == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", org):
            return org, False
        return "", False
    accounts = re.findall(r"^[ \t]*Account type:[ \t]*(.*)$", output, re.IGNORECASE | re.MULTILINE)
    return "", len(accounts) == 1 and accounts[0].strip().lower() in {"consumer", "free", "limited", "unlimited"}


run("mdm", "refresh")
org, consumer = registration()
if consumer:
    run("registration", "delete")
elif not org:
    print("-- WARP registration type is unknown, so the installer skipped registration delete")
run("connect")
deadline = time.monotonic() + 30
connected = False
while (remaining := deadline - time.monotonic()) > 0:
    status = run("status", timeout=remaining)
    if re.search(r"^[ \t]*(?:Status(?: update)?:[ \t]*)?Connected[ \t\r]*$", status, re.MULTILINE):
        connected = True
        break
    time.sleep(max(0, min(1, deadline - time.monotonic())))

org, _ = registration()
print(f"-- warp-cli registration show | Organization: {org or 'unavailable'}")
if org.lower() == team.lower():
    if connected:
        print("-- WARP is enrolled in the requested organization and connected")
    else:
        print("-- WARP is enrolled in the requested organization. Open Cloudflare One Client and turn on the connection.")
else:
    print("-- Open Cloudflare One Client > Preferences > Account, enroll in the requested team, and connect. Apply the managed profile if required.")
PY
}

if [ "$install_warp" -eq 1 ]; then
    warp_app="/Applications/Cloudflare WARP.app"
    warp_cli=$(as_primary sh -c 'command -v warp-cli' || true)
    if [ -n "$warp_cli" ] || [ -d "$warp_app" ]; then
        say "Cloudflare WARP is already installed"
    elif [ -n "$brew_user" ]; then
        if [ ! -x "$brew" ] || ! as_brew "$brew" install --cask cloudflare-warp; then
            say "download and install the Cloudflare One Client macOS package if this Mac supports it"
        fi
        warp_cli=$(as_primary sh -c 'command -v warp-cli' || true)
    fi
    if [ -z "$warp_cli" ] && [ -x "$warp_app/Contents/Resources/warp-cli" ]; then
        warp_cli="$warp_app/Contents/Resources/warp-cli"
    fi
    if [ -n "$warp_cli" ]; then
        if [ -n "$warp_client_id" ]; then
            enroll_warp || say "open Cloudflare One Client > Preferences > Account, enroll in the requested team, and connect"
        else
            as_primary "$warp_cli" --accept-tos connect >/dev/null 2>&1 || say "start WARP from the Cloudflare One Client"
        fi
    elif [ -n "$warp_client_id" ]; then
        say "install Cloudflare One Client, then open Preferences > Account, enroll in the requested team, and connect"
    fi
fi

"$bin/hearth" ping
say "done"
