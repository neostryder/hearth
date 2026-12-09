#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
installer="$here/installer/install-macos.sh"
bash -n "$installer"
if grep -nE '(^|[[:space:]])[+][[:space:]]*$' "$installer"; then
    echo "the macOS installer has a bare trailing plus"
    exit 1
fi
for plist in "$here"/installer/launchd/*.plist; do
    python3 -c 'import plistlib,sys; plistlib.load(open(sys.argv[1],"rb"))' "$plist"
done
echo "macOS installer syntax and launchd plist checks passed"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root="$work/test root"
lib="$root/usr/local/lib/hearth"
etc="$root/etc/hearth"
user=$(id -un)
printf 'test value\n' > "$work/input"
printf '[Interface]\n' > "$work/wg.conf"
ssh-keygen -q -t ed25519 -N '' -C test -f "$work/key"
printf 'ssh-ed25519 AAAATESTKEY test\n' > "$work/invalid.pub"
cat "$work/key.pub" "$work/key.pub" > "$work/multiple.pub"
awk '{$0 = $0 " PRIVATE KEY"; print}' "$work/key.pub" > "$work/private-marker.pub"

reject() {
    local expected="$1" status=0
    shift
    bash "$installer" --prefix "$root" --user "$user" --device testbox "$@" >"$work/rejected.log" 2>&1 || status=$?
    [ "$status" -ne 0 ]
    grep -qF -- "$expected" "$work/rejected.log"
    [ ! -e "$root" ]
}

for flag in --user --device --payload --prefix --cresset-url --cresset-token-file --ssh-admin-key \
    --minimax-key-file --warp-org --warp-client-id --warp-secret-file --wireguard-config; do
    reject 'usage: install-macos.sh' "$flag"
done
reject 'usage: install-macos.sh' --device --enable-nightly
reject '--device requires' --device '.bad'
reject '--device requires' --device 'foo/bar'
reject '--device requires' --device "$(printf '%042d' 0)"
reject '--device requires' --device $'testbox\n'
reject '--cresset-url and --cresset-token-file go together' --cresset-url https://example.test
reject '--cresset-url and --cresset-token-file go together' --cresset-token-file "$work/input"
for key in key invalid.pub multiple.pub private-marker.pub; do
    reject '--ssh-admin-key requires a single-line SSH public key' --ssh-admin-key "$work/$key"
done
echo "macOS installer input validation checks passed"

(
    eval "$(sed -n '/^queue_desktop() {$/,/^}$/p' "$installer")"
    primary_user="$user"
    user_home="$work/desktop"
    user_path="$user_home/bin:/usr/bin:/bin"
    python3=$(command -v python3)
    rollback="$work"
    units="$work/units"
    var="$work/var"
    as_primary() { "$@"; }
    launchctl() { return 1; }
    deploy_job() { [ -f "$1" ]; }
    say() { :; }
    mkdir -p "$user_home/bin"
    printf '#!/bin/sh\nexit "$BUILD_STATUS"\n' > "$user_home/bin/hermes"
    chmod +x "$user_home/bin/hermes"
    queue_desktop
    "$python3" - "$work" <<'PY'
import os, plistlib, subprocess, sys
from pathlib import Path

work = Path(sys.argv[1])
with (work / "com.hearth.hermes-desktop-build.plist").open("rb") as handle:
    build = plistlib.load(handle)
with (work / "com.hearth.hermes-desktop-cleanup.plist").open("rb") as handle:
    cleanup = plistlib.load(handle)
marker = work / "var/desktop-build/done"
assert cleanup["ProgramArguments"][4] == str(marker)
for status in (0, 7):
    env = {**os.environ, **build["EnvironmentVariables"], "BUILD_STATUS": str(status)}
    result = subprocess.run(build["ProgramArguments"], cwd=build["WorkingDirectory"], env=env)
    assert result.returncode == status
    assert marker.read_text() == str(status) + "\n"
    marker.unlink()
PY
)
echo "Hermes Desktop job writes a completion status on success and failure"

if [ "$(uname -s)" != Darwin ]; then
    echo "SKIP: macOS --prefix installation requires Darwin"
    exit 0
fi

mkdir -p "$root/usr/local/lib" "$root/usr/local/bin"
chmod 775 "$root/usr/local/lib" "$root/usr/local/bin"
out=$(bash "$installer" --prefix "$root" --user "$user" --device testbox \
    --ssh-admin-key "$work/key.pub" --owner-approval-only \
    --cresset-url https://example.test --cresset-token-file "$work/input" \
    --warp-org testteam --warp-client-id test.access --warp-secret-file "$work/input" \
    --wireguard-config "$work/wg.conf")
case "$out" in *"test value"*) echo "the installer printed a secret"; exit 1 ;; esac
case "$out" in *"skipping the Hermes Desktop build"*) ;; *) exit 1 ;; esac
[ -x "$root/usr/local/bin/hearth" ]
[ -f "$lib/hearthd.py" ]
[ "$(stat -f %Lp "$root/usr/local/lib")" = 775 ]
[ "$(stat -f %Lp "$root/usr/local/bin")" = 775 ]
[ "$(stat -f %Lp "$root/var/db/hearth/sock")" = 750 ]
for plist in helper poll maintenance wireguard; do
    [ -f "$root/Library/LaunchDaemons/com.hearth.$plist.plist" ]
done
mdm="$root/Library/Managed Preferences/com.cloudflare.warp.plist"
for private in "$etc/cresset-token" "$etc/cresset.json" "$mdm" "$root/usr/local/etc/wireguard/hearth.conf"; do
    [ "$(stat -f %Lp "$private")" = 600 ]
done
python3 - "$mdm" "$work/input" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    settings = plistlib.load(handle)
with open(sys.argv[2], encoding="utf-8") as handle:
    expected = handle.read().strip()
assert settings == {"organization": "testteam", "auth_client_id": "test.access",
                    "auth_client_secret": expected, "service_mode": "warp",
                    "auto_connect": 1, "onboarding": False, "switch_locked": False}
PY
cmp -s "$root/usr/local/etc/wireguard/hearth.conf" "$work/wg.conf"
HEARTH_ROOT="$root" python3 -B "$lib/authkeys.py" | cmp -s - "$work/key.pub"
printf '0\n' > "$root/var/db/hearth/pause"
[ -z "$(HEARTH_ROOT="$root" python3 -B "$lib/authkeys.py")" ]

mkdir -p "$work/payload/src"
cp -R "$here/src/hearth" "$here/src/authkeys.py" "$work/payload/src/"
cp -R "$here/installer" "$here/vendor" "$here/hermes-skill" "$work/payload/"
printf 'def invalid syntax\n' > "$work/payload/src/hearthd.py"
touch "$lib/previous-tree"
if bash "$installer" --prefix "$root" --user "$user" --device testbox \
    --payload "$work/payload" >"$work/stage.log" 2>&1; then
    echo "the installer accepted a broken helper"
    exit 1
fi
grep -q SyntaxError "$work/stage.log"
[ -f "$lib/previous-tree" ]
[ ! -e "$lib.old" ]

mv "$root/Library/LaunchDaemons/com.hearth.poll.plist" "$work/poll.plist"
mkdir "$root/Library/LaunchDaemons/com.hearth.poll.plist"
printf 'test replacement\n' > "$work/replacement"
new_user="${user}_other"
cp "$etc/config.json" "$work/config.json"
if bash "$installer" --prefix "$root" --user "$new_user" --device testbox \
    --cresset-url https://other.example.test --cresset-token-file "$work/replacement" >"$work/rollback.log" 2>&1; then
    echo "the installer accepted a directory in place of a plist"
    exit 1
fi
[ -f "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
cmp -s "$etc/cresset-token" "$work/input"
cmp -s "$etc/config.json" "$work/config.json"
grep -q 'https://example.test' "$etc/cresset.json"
rmdir "$root/Library/LaunchDaemons/com.hearth.poll.plist"
mv "$work/poll.plist" "$root/Library/LaunchDaemons/com.hearth.poll.plist"

cat > "$work/signal-test.sh" <<'EOF'
mv() {
    command mv "$@" || return "$?"
    if [ "$1" = "$lib.old" ]; then
        echo restored >> "$TEST_RESTORES"
    elif [ "$2" = "$lib" ]; then
        kill -s "$TEST_SIGNAL" "$$"
    fi
}
EOF
for signal in INT TERM; do
    status=0
    restores="$work/$signal-restores"
    BASH_ENV="$work/signal-test.sh" TEST_SIGNAL="$signal" TEST_RESTORES="$restores" \
        bash "$installer" --prefix "$root" --user "$new_user" --device testbox >"$work/$signal.log" 2>&1 || status=$?
    case "$signal" in
        INT) [ "$status" -eq 130 ] ;;
        TERM) [ "$status" -eq 143 ] ;;
    esac
    [ "$(cat "$restores")" = restored ]
    [ -f "$lib/previous-tree" ]
    [ ! -e "$lib.old" ]
done

bash "$installer" --prefix "$root" --user "$new_user" --device "$(printf '%041d' 0)" \
    --cresset-url https://example.test --cresset-token-file "$etc/cresset-token" >/dev/null
python3 - "$etc/config.json" "$work/config.json" "$new_user" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    actual = json.load(handle)
with open(sys.argv[2], encoding="utf-8") as handle:
    previous = json.load(handle)
assert actual == {**previous, "primary_user": sys.argv[3]}
PY
cmp -s "$etc/cresset-token" "$work/input"
[ ! -e "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
echo "macOS prefix install, idempotence, and rollback checks passed"
