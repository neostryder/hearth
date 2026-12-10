#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bash -n "$here/installer/install-linux.sh"
echo "syntax ok"
if bash "$here/installer/install-linux.sh" --help | grep -qi cresset; then
    echo "ordinary installer help shows a private option"
    exit 1
fi
grep -qx 'SocketGroup=hearth' "$here/installer/systemd/hearth.socket"
grep -qx 'SocketMode=0660' "$here/installer/systemd/hearth.socket"
printf 'ssh-ed25519 AAAATESTKEY test\n' > "$work/key.pub"
printf 'initial-token\n' > "$work/initial-token"
payload="$work/payload"
mkdir "$payload"
cp -r "$here/src" "$here/installer" "$here/vendor" "$here/hermes-skill" "$payload/"
mkdir "$payload/src/hearth/test-data"
touch "$payload/src/hearth/test-data/fixture"
find "$payload" -type d -exec chmod 700 {} +
find "$payload" -type f -exec chmod 600 {} +
(
    cd "$payload"
    bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --device testbox \
        --payload . --ssh-admin-key ../key.pub \
        --cresset-url https://old.example --cresset-token-file ../initial-token
)
etc="$work/root/etc/hearth"
lib="$work/root/usr/local/lib/hearth"
cp "$etc/cresset.json" "$work/initial.json"
for f in usr/local/lib/hearth/hearthd.py usr/local/lib/hearth/hearth/core.py usr/local/lib/hearth/cresset_notify.py usr/local/bin/hearth etc/hearth/config.json etc/hearth/admin_authorized_keys; do
    [ -e "$work/root/$f" ] || { echo "missing $f"; exit 1; }
done
grep -q '"device": "testbox"' "$work/root/etc/hearth/config.json"
echo "files ok"
launcher="$work/root/usr/local/bin/hearth"
(cd "$payload" && PYTHONHOME="$work/missing" PYTHONPATH="$payload/src" "$launcher" --help) | grep -q '^usage: hearth'
cp "$launcher" "$work/initial-launcher"
bad_modes=$(find "$lib/hearth" \( -type d ! -perm 755 -o -type f ! -perm 644 \) -print)
[ -z "$bad_modes" ] || { printf 'wrong package modes:\n%s\n' "$bad_modes"; exit 1; }
for executable in "$lib" "$lib/hearthd.py" "$lib/authkeys.py" "$lib/place-desktop.sh"; do
    [ "$(stat -c %a "$executable")" = 755 ]
done
[ "$(stat -c %a "$lib/cresset_notify.py")" = 644 ]
echo "restricted payload package modes passed"
import_cli='import os, sys; assert os.geteuid() != 0; sys.path.insert(0, sys.argv[1]); from hearth import cli'
if [ "$(id -u)" -ne 0 ]; then
    python3 -I -B -c "$import_cli" "$lib"
    echo "unprivileged CLI import passed"
elif command -v runuser >/dev/null && id nobody >/dev/null 2>&1; then
    chmod o+x "$work"
    runuser -u nobody -- python3 -I -B -c "$import_cli" "$lib"
    echo "unprivileged CLI import passed"
else
    echo "SKIP: unprivileged CLI import requires runuser and nobody when run as root"
fi
out=$(HEARTH_ROOT="$work/root" python3 "$work/root/usr/local/lib/hearth/authkeys.py")
[ "$out" = "ssh-ed25519 AAAATESTKEY test" ] || { echo "authkeys did not print the key"; exit 1; }
mkdir -p "$work/root/var/lib/hearth"
echo 0 > "$work/root/var/lib/hearth/pause"
out=$(HEARTH_ROOT="$work/root" python3 "$work/root/usr/local/lib/hearth/authkeys.py")
[ -z "$out" ] || { echo "authkeys printed a key while paused"; exit 1; }
echo $(( $(date +%s) - 10 )) > "$work/root/var/lib/hearth/pause"
out=$(HEARTH_ROOT="$work/root" python3 "$work/root/usr/local/lib/hearth/authkeys.py")
[ -n "$out" ] || { echo "authkeys stayed blocked after the pause expired"; exit 1; }
echo "authkeys pause ok"
touch "$lib/previous-tree"
printf 'replacement-token\n' > "$work/replacement-token"
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" \
    --cresset-url https://new.example --cresset-token-file "$work/replacement-token" \
    --ssh-admin-key "$work/missing.pub" >"$work/rollback.log" 2>&1; then
    echo "install unexpectedly accepted a missing public key"
    exit 1
fi
grep -q 'cannot read the admin public key' "$work/rollback.log"
[ -f "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
cmp "$launcher" "$work/initial-launcher"
echo "rollback restored the previous helper"
cmp "$work/initial.json" "$etc/cresset.json"
cmp "$work/initial-token" "$etc/cresset-token"
cmp "$work/initial.json" "$etc/cresset.json.old"
cmp "$work/initial-token" "$etc/cresset-token.old"
for f in cresset.json cresset-token cresset.json.old cresset-token.old; do
    [ "$(stat -c '%a:%u' "$etc/$f")" = "600:$(id -u)" ]
done
echo "rollback restored the previous Cresset settings"

sed -E \
    -e 's@^(lib|bin|etc|var|logdir|units|mdm_dir)="\$prefix@\1="$TEST_ROOT$prefix@' \
    -e 's|^/usr/local/bin/hearth ping$|test -x "$bin/hearth"|' \
    "$here/installer/install-linux.sh" > "$work/linux-installer.sh"
cat > "$work/linux-shims.sh" <<'EOF'
id() {
    if [ "$1" = -u ]; then echo 0; else command id "$@"; fi
}
getent() {
    case "$1:$2" in
        group:hearth) ;;
        passwd:"$TEST_USER") printf '%s:x:1000:1000::%s:/bin/bash\n' "$TEST_USER" "$TEST_HOME" ;;
        *) return 1 ;;
    esac
}
usermod() { :; }
systemctl() { [ "$1" != is-active ]; }
systemd-run() {
    [[ " $* " = *" --uid=$TEST_USER --working-directory=/ "* &&
        "${!#}" = *'hermes desktop --build-only'*'/usr/local/lib/hearth/place-desktop.sh'* ]]
}
install() {
    if [[ "${!#}" = "$TEST_HOME/"* && "${TEST_PRIMARY-}" != 1 ]]; then
        echo 'the installer wrote a skill outside the primary user runner' >&2
        return 1
    fi
    command install "$@"
}
runuser() {
    if [ "$(find . -prune -perm -001 -print)" != . ]; then
        echo 'runuser inherited a directory that another user cannot search' >&2
        return 1
    fi
    [ "$1 $2 $3" = "-u $TEST_USER --" ] || return 1
    shift 3
    case "$1:$3" in
        bash:*) [[ "$3" = *'--non-interactive' ]] ;;
        env:bash) [[ "$5" = *'hermes config set model.default MiniMax-M4'* ]] ;;
        install:*|sh:*|env:python3) TEST_PRIMARY=1 "$@" ;;
        *) return 1 ;;
    esac
}
EOF
mkdir -p "$work/linux/etc/systemd/system"
(
    cd "$payload"
    [ "$(stat -c '%a:%u' .)" = "700:$(id -u)" ] || exit 1
    BASH_ENV="$work/linux-shims.sh" TEST_ROOT="$work/linux" TEST_USER="$(id -un)" TEST_HOME="$work/home" \
        bash "$work/linux-installer.sh" --user "$(id -un)" --device testbox --payload . \
        --no-warp --minimax-key-file ../initial-token > "$work/linux.log"
)
grep -qxF -- '-- done' "$work/linux.log"
[ ! -e "$work/linux/etc/hearth/cresset.json" ]
if grep -qi cresset "$work/linux.log"; then
    echo "ordinary installer output mentions a private option"
    exit 1
fi
[ -f "$work/home/.hermes/skills/devops/hearth/SKILL.md" ]
cmp "$payload/hermes-skill/hearth/SKILL.md" "$work/home/.hermes/skills/devops/hearth/SKILL.md"
printf 'MINIMAX_API_KEY=%s\n' "$(cat "$work/initial-token")" | cmp -s - "$work/home/.hermes/.env"
echo "Linux installer ran user commands from a searchable directory"

printf 'def invalid syntax\n' > "$payload/src/hearthd.py"
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" \
    --payload "$payload" >"$work/stage.log" 2>&1; then
    echo "install unexpectedly accepted a broken helper"
    exit 1
fi
grep -q SyntaxError "$work/stage.log"
[ -f "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
echo "invalid stage left the installed helper in place"

bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --device other >/dev/null
grep -q '"device": "testbox"' "$work/root/etc/hearth/config.json" || { echo "rerun overwrote config"; exit 1; }
[ ! -e "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
echo "rerun keeps config"

cp "$here/src/hearthd.py" "$payload/src/hearthd.py"
mv "$payload/vendor/cresset_notify.py" "$work/adapter.py"
bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --payload "$payload" >/dev/null
cmp "$work/initial.json" "$etc/cresset.json"
cmp "$work/initial-token" "$etc/cresset-token"
cmp "$work/adapter.py" "$lib/cresset_notify.py"
mv "$lib/cresset_notify.py" "$work/installed-adapter.py"
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --payload "$payload" >"$work/adapter.log" 2>&1; then
    echo "the installer accepted a relay without an adapter"
    exit 1
fi
grep -q 'the existing notification relay needs an adapter in the payload' "$work/adapter.log"
cmp "$work/initial.json" "$etc/cresset.json"
mv "$work/installed-adapter.py" "$lib/cresset_notify.py"
echo "rerun preserves the relay settings and adapter"

tok_before=$(cat "$etc/cresset-token")
bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)"     --cresset-url https://old.example --cresset-token-file "$etc/cresset-token" >/dev/null
[ "$(cat "$etc/cresset-token")" = "$tok_before" ] || { echo "token changed when its own file was passed"; exit 1; }
echo "rerun accepts the installed token file"
printf 'test-warp-secret-value
' > "$work/warp-secret"
out=$(
    cd "$payload"
    bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" \
        --warp-org testteam --warp-client-id test.access --warp-secret-file ../warp-secret 2>&1
)
mdm="$work/root/var/lib/cloudflare-warp/mdm.xml"
grep -q '<key>organization</key><string>testteam</string>' "$mdm" || { echo "WARP enrollment missing"; exit 1; }
grep -q 'test-warp-secret-value' "$mdm" || { echo "WARP secret missing from the enrollment file"; exit 1; }
[ "$(stat -c %a "$mdm")" = "600" ] || { echo "WARP enrollment file is not private"; exit 1; }
case "$out" in *test-warp-secret-value*) echo "the installer printed the WARP secret"; exit 1 ;; esac
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --warp-org testteam >/dev/null 2>&1; then
    echo "a partial WARP enrollment was accepted"; exit 1
fi
echo "WARP enrollment file is private and the secret is not printed"
echo "INSTALL TEST OK"
