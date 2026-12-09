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

payload="$work/payload"
mkdir "$payload"
cp -R "$here/src" "$here/installer" "$here/vendor" "$here/hermes-skill" "$payload/"
mkdir "$payload/src/hearth/test-data" "$payload/hermes-skill/hearth/test-data"
touch "$payload/src/hearth/test-data/fixture" "$payload/hermes-skill/hearth/test-data/fixture"
find "$payload" -type d -exec chmod 700 {} +
find "$payload" -type f -exec chmod 600 {} +

check_package() {
    local lib="$1" bad_modes import_cli
    bad_modes=$(find "$lib/hearth" \( -type d ! -perm 755 -o -type f ! -perm 644 \) -print)
    [ -z "$bad_modes" ] || { printf 'wrong package modes:\n%s\n' "$bad_modes"; exit 1; }
    python3 - "$lib" <<'PY'
import stat, sys
from pathlib import Path

lib = Path(sys.argv[1])
for path in (lib, lib / "hearthd.py", lib / "authkeys.py"):
    assert stat.S_IMODE(path.stat().st_mode) == 0o755, path
assert stat.S_IMODE((lib / "cresset_notify.py").stat().st_mode) == 0o644
PY
    echo "restricted payload package modes passed"
    import_cli='import os, sys; assert os.geteuid() != 0; sys.path.insert(0, sys.argv[1]); from hearth import cli'
    if [ "$(id -u)" -ne 0 ]; then
        python3 -I -B -c "$import_cli" "$lib"
    elif command -v runuser >/dev/null && id nobody >/dev/null 2>&1; then
        chmod o+x "$work"
        runuser -u nobody -- python3 -I -B -c "$import_cli" "$lib"
    elif [ "$(uname -s)" = Darwin ] && id nobody >/dev/null 2>&1; then
        chmod o+x "$work"
        sudo -n -u nobody -- /usr/bin/python3 -I -B -c "$import_cli" "$lib"
    else
        echo "SKIP: unprivileged CLI import requires an available nobody account and runner"
        return
    fi
    echo "unprivileged CLI import passed"
}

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

sed -E \
    -e 's@^([[:space:]]*(lib|bin|etc|var|logdir|units|wg_dir|mdm_dir))="\$prefix@\1="$TEST_ROOT$prefix@' \
    -e 's|/opt/homebrew|$TEST_ROOT/opt/homebrew|g' \
    -e 's|/usr/local/Homebrew|$TEST_ROOT/usr/local/Homebrew|g' \
    -e 's|brew_bin=/usr/local/bin|brew_bin="$TEST_ROOT/usr/local/bin"|' \
    -e 's|^python3=/usr/bin/python3$|python3=shim_python|' \
    -e 's|warp_app="/Applications|warp_app="$TEST_ROOT/Applications|' \
    -e 's@(-g staff )/var/hearth-admin$@\1"$TEST_ROOT/var/hearth-admin"@' \
    -e 's@^    install_shared_dirs /etc/sudoers.d /etc/ssh/sshd_config.d$@    install_shared_dirs "$TEST_ROOT/etc/sudoers.d" "$TEST_ROOT/etc/ssh/sshd_config.d"@' \
    -e 's@^(    (sudoers|sshd_config|dropin)=)/etc/@\1$TEST_ROOT/etc/@' \
    -e 's@ /etc/sudoers(;|$)@ "$TEST_ROOT/etc/sudoers"\1@' \
    -e 's@^    /usr/sbin/sshd @    sshd @' \
    -e 's|^"\$bin/hearth" ping$|test -x "$bin/hearth"|' \
    "$installer" > "$work/darwin-installer.sh"
cat > "$work/darwin-shims.sh" <<'EOF'
uname() {
    case "$1" in -s) echo Darwin ;; -m) echo "${TEST_ARCH:-arm64}" ;; *) return 1 ;; esac
}
id() {
    case "${2-}:$1" in
        :-u|root:-u) echo 0 ;;
        standard:-u) echo 501 ;;
        caller:-u) echo 502 ;;
        owner:-u) echo 503 ;;
        standard:-gn) echo staff ;;
        :hearth-admin) [ -s "$TEST_ROOT/hearth-admin/UniqueID" ] ;;
        *) return 1 ;;
    esac
}
dscl() {
    local record="$TEST_ROOT/hearth-admin" attribute="${4-}"
    case "$3:${4-}" in
        /Users/standard:NFSHomeDirectory)
            if [ "${TEST_DSCL_PERMISSION-}" = 1 ]; then
                echo '<dscl_cmd> DS Error: -14120 (eDSPermissionError)' >&2
                return 56
            fi
            echo 'NFSHomeDirectory: /Users/standard'
            ;;
        /Users/standard:UniqueID|/Users/caller:UniqueID|/Users/owner:UniqueID|/Groups/hearth:) ;;
        /Users/hearth-admin:*)
            if [ "$2" = -read ]; then
                if [ -f "$record/$attribute" ]; then
                    printf '%s: %s\n' "$attribute" "$(cat "$record/$attribute")"
                elif [ -d "$record" ]; then
                    printf 'No such key: %s\n' "$attribute"
                else
                    echo '<dscl_cmd> DS Error: -14136 (eDSRecordNotFound)' >&2
                    return 56
                fi
            elif [ "$2" = -create ]; then
                printf 'dscl create %s\n' "$attribute" >> "$TEST_LOG"
                if [ "$attribute" = IsHidden ] || { [ "$attribute" = GeneratedUID ] && [ -s "$record/GeneratedUID" ]; }; then
                    echo '<dscl_cmd> DS Error: -14120 (eDSPermissionError)' >&2
                    return 56
                fi
                if [ ! -d "$record" ]; then
                    mkdir -p "$record"
                    if [ "${TEST_AUTO_GUID:-1}" = 1 ]; then
                        printf '11111111-2222-3333-4444-555555555555\n' > "$record/GeneratedUID"
                    fi
                fi
                printf '%s\n' "$5" > "$record/$attribute"
            else
                return 1
            fi
            ;;
        *) echo '<dscl_cmd> DS Error: -14136 (eDSRecordNotFound)' >&2; return 56 ;;
    esac
}
dseditgroup() {
    case "$2:$4" in
        checkmember:owner|checkmember:caller) echo "yes $4 is a member of admin" ;;
        checkmember:standard) echo 'no standard is not a member of admin' ;;
        edit:standard)
            if [ "${TEST_GROUP_PERMISSION-}" = 1 ]; then
                echo 'Permission denied' >&2
                return 1
            fi
            ;;
        *) return 1 ;;
    esac
}
defaults() {
    [ "$2 $3" = '/Library/Preferences/com.apple.loginwindow HiddenUsersList' ] || return 1
    case "$1" in
        read) cat "$TEST_ROOT/hidden-users" ;;
        write)
            [ "$4 $5" = '-array-add hearth-admin' ] || return 1
            echo 'defaults add hearth-admin' >> "$TEST_LOG"
            [ "${TEST_DEFAULTS_WRITE-}" = 1 ] && printf '(\n    "hearth-admin"\n)\n' > "$TEST_ROOT/hidden-users"
            ;;
        *) return 1 ;;
    esac
}
uuidgen() { echo '33333333-4444-5555-6666-777777777777'; }
visudo() { :; }
sshd() {
    if [ "$1" = -T ]; then
        local key_command='/usr/bin/python3 -s /usr/local/lib/hearth/authkeys.py'
        case "${TEST_SSHD_OUTPUT:-mixed}" in
            mixed) printf '%s\n' "AuthorizedKeysCommand $key_command" 'AuthorizedKeysCommandUser root' 'AuthorizedKeysFile none' ;;
            lower) printf '%s\n' "authorizedkeyscommand $key_command" 'authorizedkeyscommanduser root' 'authorizedkeysfile none' ;;
            quoted) printf 'AuthorizedKeysCommand "%s"\n' "$key_command" ;;
            wrong) echo 'AuthorizedKeysCommand "/usr/bin/python3 -s /usr/local/lib/hearth/Authkeys.py"' ;;
        esac
    fi
}
ssh-keygen() { if [ "$1" != -A ]; then command ssh-keygen "$@"; fi; }
systemsetup() { :; }
stat() {
    [ "$1 $2 $3" = '-L -f %Su' ] && [ -e "$4" ] && printf '%s\n' "$TEST_PREFIX_OWNER"
}
chown() { :; }
launchctl() {
    case "$1" in print|list) return 1 ;; print-disabled|enable|disable|bootstrap|bootout) ;; *) return 1 ;; esac
}
install() {
    case "${@: -1}" in
        "$TEST_ROOT/Library/LaunchDaemons/"*.plist)
            if [ -z "$prefix" ]; then
                [ "$#" -eq 8 ] && [ "$1 $2 $3 $4 $5 $6" = '-m 644 -o root -g wheel' ] || return 1
            fi
            ;;
    esac
    local args=()
    while [ "$#" -gt 0 ]; do
        case "$1" in -o|-g) shift ;; *) args+=("$1") ;; esac
        shift
    done
    command install "${args[@]}"
}
shim_python() {
    if [ "$1" = -s ] && [ "$2" = - ]; then
        grep -q 'getgrnam("admin")'
    else
        /usr/bin/python3 "$@"
    fi
}
sudo() {
    if [ "$(find . -prune -perm -001 -print)" != . ]; then
        echo 'sudo inherited a directory that another user cannot search' >&2
        return 1
    fi
    [ "$1 $2 $4 $5" = '-n -u -H env' ] || return 1
    local account="$3" brew_bin
    shift 5
    if [ "$account" = standard ]; then
        [ "$1" = HOME=/Users/standard ] && [[ "$2" = PATH=*:*/Users/standard/.local/bin:* ]] || return 1
        shift 2
        case "$1" in
            mkdir) mkdir -p "$TEST_ROOT$3" ;;
            tar) tar "$2" "$3" "$4" "$TEST_ROOT$5" ;;
            rm) command rm "${@:2}" ;;
            bash) [[ "$*" = *'--non-interactive' ]] && echo 'standard Hermes install' >> "$TEST_LOG" ;;
            shim_python) shift; HOME="$TEST_ROOT/Users/standard" shim_python "$@" ;;
            hermes) echo "standard $*" >> "$TEST_LOG" ;;
            sh) return 1 ;;
            *) return 1 ;;
        esac
    else
        [ "$account" = caller ] || [ "$account" = owner ] || return 1
        [ "$1" = PATH=/usr/bin:/bin:/usr/sbin:/sbin ] || return 1
        shift
        case "$1" in
            bash)
                if [ "$(uname -m)" = arm64 ]; then
                    [[ "$5" = */Homebrew/install/HEAD/install.sh ]] || return 1
                    brew_bin="$TEST_ROOT/opt/homebrew/bin"
                else
                    [[ "$5" = */Homebrew/install/df3c25561*/install.sh ]] || return 1
                    brew_bin="$TEST_ROOT/usr/local/bin"
                    mkdir -p "$TEST_ROOT/usr/local/Homebrew"
                fi
                mkdir -p "$brew_bin"
                touch "$brew_bin/brew"
                chmod +x "$brew_bin/brew"
                echo "$account Homebrew install" >> "$TEST_LOG"
                ;;
            shim_python)
                shift
                [ "$3" = --required ] || return 1
                echo "$account trust $(basename "$4")" >> "$TEST_LOG"
                shim_python "$@"
                ;;
            "$TEST_ROOT/opt/homebrew/bin/brew"|"$TEST_ROOT/usr/local/bin/brew")
                echo "$account ${*:2}" >> "$TEST_LOG"
                ;;
            *) return 1 ;;
        esac
    fi
}
EOF
(
    . "$work/darwin-shims.sh"
    eval "$(sed -n '/^directory_command() {$/,/^}$/p; /^is_admin() {$/,/^}$/p; /^select_brew_user() {$/,/^}$/p' "$work/darwin-installer.sh")"
    TEST_ROOT="$work/owners"
    mkdir -p "$TEST_ROOT/usr/local/bin"
    while IFS='|' read -r existing TEST_PREFIX_OWNER SUDO_USER primary_user expected; do
        brew_prefix="$TEST_ROOT/opt/homebrew"
        brew="$brew_prefix/bin/brew"
        case "$existing" in
            silicon) mkdir -p "$brew_prefix" ;;
            intel)
                brew_prefix="$TEST_ROOT/usr/local/Homebrew"
                brew="$TEST_ROOT/usr/local/bin/brew"
                mkdir -p "$brew_prefix"
                ;;
            intel-brew)
                brew_prefix="$TEST_ROOT/usr/local/Homebrew"
                brew="$TEST_ROOT/usr/local/bin/brew"
                touch "$brew"
                ;;
        esac
        actual=$(select_brew_user || true)
        [ "$actual" = "$expected" ]
    done <<'EOF'
missing||caller|standard|caller
missing||caller|owner|caller
missing|||owner|owner
missing||unknown|owner|owner
missing||standard|owner|owner
missing||root|standard|
missing||bad/name|standard|
missing|||standard|
intel-brew|owner|caller|standard|owner
intel|caller|owner|standard|caller
silicon|owner|caller|standard|owner
silicon|root|caller|standard|
EOF
)
echo "macOS Homebrew owner selection checks passed"

(
    export TEST_ROOT="$work/standard" TEST_LOG="$work/accounts.log" TEST_PREFIX_OWNER=owner
    export BASH_ENV="$work/darwin-shims.sh" SUDO_USER=caller
    run_darwin() {
        bash "$work/darwin-installer.sh" --payload "$payload" --user standard --device testbox "$@"
    }
    TEST_ROOT= run_darwin --prefix "$work/shim-prefix" > "$work/shim-prefix.log"
    check_package "$work/shim-prefix/usr/local/lib/hearth"
    (
        cd "$payload"
        [ -O . ] && [ "$(find . -prune -perm 700 -print)" = . ] || exit 1
        run_darwin --payload . --wireguard-config ../wg.conf --minimax-key-file ../input \
            --cresset-url https://example.test --cresset-token-file ../input > "$work/standard.log"
    )
    for expected in 'caller Homebrew install' 'caller trust brew' 'caller install wireguard-tools' \
        'caller trust bash' 'caller install --cask cloudflare-warp' 'standard Hermes install' \
        'standard hermes config set model.provider minimax' 'standard hermes config set model.default MiniMax-M4'; do
        grep -qxF "$expected" "$TEST_LOG"
    done
    cmp -s "$TEST_ROOT/etc/hearth/cresset-token" "$work/input"
    grep -qF '"brew_user": "caller"' "$TEST_ROOT/etc/hearth/config.json"
    [ -f "$TEST_ROOT/Users/standard/.hermes/skills/devops/hearth/SKILL.md" ]
    python3 - "$TEST_ROOT" "$work/input" <<'PY'
import json, plistlib, stat, sys
from pathlib import Path

root = Path(sys.argv[1])
home = root / "Users/standard"
assert (home / ".hermes/.env").read_text() == "MINIMAX_API_KEY=" + Path(sys.argv[2]).read_text()
jobs = root / "Library/LaunchDaemons"
for job in jobs.glob("*.plist"):
    assert stat.S_IMODE(job.stat().st_mode) == 0o644, job
skill = home / ".hermes/skills/devops/hearth"
for path in (skill, skill / "test-data"):
    assert stat.S_IMODE(path.stat().st_mode) == 0o755, path
for path in (skill / "SKILL.md", skill / "test-data/fixture"):
    assert stat.S_IMODE(path.stat().st_mode) == 0o644, path
build = plistlib.loads((jobs / "com.hearth.hermes-desktop-build.plist").read_bytes())
assert build["UserName"] == "standard"
assert build["WorkingDirectory"] == build["EnvironmentVariables"]["HOME"] == "/Users/standard"
assert (root / "usr/local/etc/wireguard/hearth.conf").is_file()
config = root / "etc/hearth/config.json"
data = json.loads(config.read_text())
config.write_text(json.dumps({**data, "custom": {"keep": True}}))
PY
    run_darwin --no-hermes --wireguard-config "$work/wg.conf" > "$work/standard-rerun.log"
    grep -qxF 'owner trust brew' "$TEST_LOG"
    grep -qxF 'owner install wireguard-tools' "$TEST_LOG"
    grep -qxF 'owner install --cask cloudflare-warp' "$TEST_LOG"
    grep -qF '"brew_user": "owner"' "$TEST_ROOT/etc/hearth/config.json"
    grep -qF '"keep": true' "$TEST_ROOT/etc/hearth/config.json"
    unset SUDO_USER
    TEST_PREFIX_OWNER=root run_darwin --no-hermes > "$work/standard-no-owner.log"
    ! grep -qF '"brew_user"' "$TEST_ROOT/etc/hearth/config.json"
    [ "$(grep -cF 'running as root without SUDO_USER' "$work/standard-no-owner.log")" -eq 1 ]
    [ "$(grep -cF 'skipping Homebrew steps' "$work/standard-no-owner.log")" -eq 1 ]
    TEST_ROOT="$work/blocked"
    if run_darwin --wireguard-config "$work/wg.conf" > "$work/blocked.log" 2>&1; then
        echo "the macOS installer accepted WireGuard without a Homebrew owner"
        exit 1
    fi
    grep -qF 'WireGuard needs wireguard-tools' "$work/blocked.log"
    [ ! -e "$TEST_ROOT" ]
    TEST_ROOT="$work/intel"
    SUDO_USER=caller TEST_ARCH=x86_64 run_darwin --no-hermes --no-warp --wireguard-config "$work/wg.conf" > "$work/intel.log"
    [ -x "$TEST_ROOT/usr/local/bin/brew" ]
    grep -qF '"brew_user": "caller"' "$TEST_ROOT/etc/hearth/config.json"

    TEST_ROOT="$work/permission"
    if TEST_DSCL_PERMISSION=1 run_darwin --no-hermes --no-warp > "$work/dscl.log" 2>&1; then
        echo "the macOS installer accepted a failed directory read"
        exit 1
    fi
    grep -qxF '<dscl_cmd> DS Error: -14120 (eDSPermissionError)' "$work/dscl.log"
    [ "$(grep -c '^dscl .*Full Disk Access.*App Management.*Terminal at the Mac' "$work/dscl.log")" -eq 1 ]
    if TEST_GROUP_PERMISSION=1 run_darwin --no-hermes --no-warp > "$work/dseditgroup.log" 2>&1; then
        echo "the macOS installer accepted a failed group edit"
        exit 1
    fi
    grep -qxF 'Permission denied' "$work/dseditgroup.log"
    [ "$(grep -c '^dseditgroup .*Full Disk Access.*App Management.*Terminal at the Mac' "$work/dseditgroup.log")" -eq 1 ]

    TEST_ROOT="$work/admin"
    TEST_LOG="$work/admin.log"
    record="$TEST_ROOT/hearth-admin"
    resources="$TEST_ROOT/Applications/Cloudflare WARP.app/Contents/Resources"
    mkdir -p "$record" "$TEST_ROOT/etc/ssh" "$resources"
    printf '#includedir /private/etc/sudoers.d\n' > "$TEST_ROOT/etc/sudoers"
    printf 'Include /etc/ssh/sshd_config.d/*\n' > "$TEST_ROOT/etc/ssh/sshd_config"
    printf '498\n' > "$record/UniqueID"
    printf '20\n' > "$record/PrimaryGroupID"
    printf '/bin/false\n' > "$record/UserShell"
    printf '22222222-3333-4444-5555-666666666666\n' > "$record/GeneratedUID"
    cat > "$resources/warp-cli" <<'EOF'
#!/bin/bash
set -eu
[ "$HOME" = "$TEST_ROOT/Users/standard" ]
[ -f "$TEST_ROOT/Library/Managed Preferences/com.cloudflare.warp.plist" ]
[ "$1" = --accept-tos ]
shift
printf 'warp-cli %s\n' "$*" >> "$TEST_LOG"
case "$*" in
    'mdm refresh') exit 1 ;;
    'registration show')
        if [ -f "$TEST_ROOT/warp-connected" ]; then
            printf 'Account type: Team\nOrganization: testteam\n'
        else
            printf 'Account type: Free\n'
        fi
        printf 'Token: test-only-registration-value\n'
        ;;
    'registration delete') touch "$TEST_ROOT/warp-deleted" ;;
    connect) [ -f "$TEST_ROOT/warp-deleted" ] && touch "$TEST_ROOT/warp-connected" ;;
    status) echo 'Status update: Connected' ;;
    *) exit 1 ;;
esac
EOF
    chmod +x "$resources/warp-cli"
    (
        cd "$payload"
        run_darwin --payload . --no-hermes --ssh-admin-key ../key.pub \
            --warp-org testteam --warp-client-id test.access --warp-secret-file ../input > "$work/admin-first.log" 2>&1
    )
    [ "$(grep -cF 'warning: could not add hearth-admin' "$work/admin-first.log")" -eq 1 ]
    grep -qxF -- '-- done' "$work/admin-first.log"
    grep -qxF -- '-- warp-cli registration show | Organization: testteam' "$work/admin-first.log"
    grep -qxF -- '-- WARP is enrolled in the requested organization and connected' "$work/admin-first.log"
    if grep -qF 'test-only-registration-value' "$work/admin-first.log"; then
        echo "the macOS installer printed a WARP registration token"
        exit 1
    fi
    [ "$(grep -cFx 'warp-cli registration delete' "$TEST_LOG")" -eq 1 ]
    [ "$(cat "$record/UniqueID")" = 498 ]
    [ "$(cat "$record/GeneratedUID")" = 22222222-3333-4444-5555-666666666666 ]
    [ "$(cat "$record/UserShell")" = /bin/zsh ]
    [ "$(cat "$record/NFSHomeDirectory")" = /var/hearth-admin ]
    [ "$(cat "$record/Password")" = '*' ]
    [ -f "$TEST_ROOT/etc/ssh/sshd_config.d/50-hearth.conf" ]

    TEST_DEFAULTS_WRITE=1 TEST_SSHD_OUTPUT=lower run_darwin --no-hermes --no-warp \
        --ssh-admin-key "$work/key.pub" > "$work/admin-rerun.log" 2>&1
    grep -qxF -- '-- done' "$work/admin-rerun.log"
    if grep -qF 'warning: could not add hearth-admin' "$work/admin-rerun.log"; then
        echo "the macOS installer warned after the HiddenUsersList fallback succeeded"
        exit 1
    fi
    grep -qF 'hearth-admin' "$TEST_ROOT/hidden-users"
    [ "$(grep '^dscl create ' "$TEST_LOG" | grep -v ' IsHidden$')" = "$(printf 'dscl create UserShell\ndscl create NFSHomeDirectory\ndscl create Password')" ]

    mv "$record" "$record.before"
    TEST_AUTO_GUID=0 TEST_SSHD_OUTPUT=quoted run_darwin --no-hermes --no-warp \
        --ssh-admin-key "$work/key.pub" > "$work/admin-fresh.log" 2>&1
    grep -qxF -- '-- done' "$work/admin-fresh.log"
    [ "$(cat "$record/UniqueID")" = 499 ]
    [ "$(cat "$record/GeneratedUID")" = 33333333-4444-5555-6666-777777777777 ]
    [ "$(grep -cFx 'defaults add hearth-admin' "$TEST_LOG")" -eq 2 ]

    touch "$TEST_ROOT/usr/local/lib/hearth/previous-tree"
    if TEST_SSHD_OUTPUT=wrong run_darwin --no-hermes --no-warp \
        --ssh-admin-key "$work/key.pub" > "$work/admin-wrong-command.log" 2>&1; then
        echo "the macOS installer accepted a wrong SSH key command"
        exit 1
    fi
    grep -qxF 'error: sshd is not using the Hearth key command' "$work/admin-wrong-command.log"
    [ -f "$TEST_ROOT/usr/local/lib/hearth/previous-tree" ]
)
echo "macOS standard user install and WireGuard preflight checks passed with Darwin shims"
echo "macOS administrator resume, permission guidance, and WARP enrollment checks passed with Darwin shims"
echo "macOS sshd keyword casing, quoted command, and wrong command rollback checks passed with Darwin shims"

if [ "$(uname -s)" != Darwin ]; then
    echo "SKIP: macOS --prefix installation requires Darwin"
    exit 0
fi

mkdir -p "$root/usr/local/lib" "$root/usr/local/bin"
chmod 775 "$root/usr/local/lib" "$root/usr/local/bin"
out=$(bash "$installer" --prefix "$root" --user "$user" --device testbox \
    --payload "$payload" --ssh-admin-key "$work/key.pub" --owner-approval-only \
    --cresset-url https://example.test --cresset-token-file "$work/input" \
    --warp-org testteam --warp-client-id test.access --warp-secret-file "$work/input" \
    --wireguard-config "$work/wg.conf")
case "$out" in *"test value"*) echo "the installer printed a secret"; exit 1 ;; esac
case "$out" in *"skipping the Hermes Desktop build"*) ;; *) exit 1 ;; esac
[ -x "$root/usr/local/bin/hearth" ]
[ -f "$lib/hearthd.py" ]
check_package "$lib"
[ "$(stat -f %Lp "$root/usr/local/lib")" = 775 ]
[ "$(stat -f %Lp "$root/usr/local/bin")" = 775 ]
[ "$(stat -f %Lp "$root/var/db/hearth/sock")" = 750 ]
for plist in helper poll maintenance wireguard; do
    [ "$(stat -f %Lp "$root/Library/LaunchDaemons/com.hearth.$plist.plist")" = 644 ]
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

printf 'def invalid syntax\n' > "$payload/src/hearthd.py"
touch "$lib/previous-tree"
if bash "$installer" --prefix "$root" --user "$user" --device testbox \
    --payload "$payload" >"$work/stage.log" 2>&1; then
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
