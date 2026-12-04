#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bash -n "$here/installer/install-linux.sh"
echo "syntax ok"
grep -qx 'SocketGroup=hearth' "$here/installer/systemd/hearth.socket"
grep -qx 'SocketMode=0660' "$here/installer/systemd/hearth.socket"
printf 'ssh-ed25519 AAAATESTKEY test\n' > "$work/key.pub"
bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --device testbox --ssh-admin-key "$work/key.pub"
for f in usr/local/lib/hearth/hearthd.py usr/local/lib/hearth/hearth/core.py usr/local/lib/hearth/cresset_notify.py usr/local/bin/hearth etc/hearth/config.json etc/hearth/admin_authorized_keys; do
    [ -e "$work/root/$f" ] || { echo "missing $f"; exit 1; }
done
grep -q '"device": "testbox"' "$work/root/etc/hearth/config.json"
echo "files ok"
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
lib="$work/root/usr/local/lib/hearth"
touch "$lib/previous-tree"
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" \
    --ssh-admin-key "$work/missing.pub" >"$work/rollback.log" 2>&1; then
    echo "install unexpectedly accepted a missing public key"
    exit 1
fi
grep -q 'cannot read the admin public key' "$work/rollback.log"
[ -f "$lib/previous-tree" ]
[ ! -e "$lib.old" ]
echo "rollback restored the previous helper"

mkdir -p "$work/payload/src"
cp -r "$here/src/hearth" "$here/src/authkeys.py" "$work/payload/src/"
cp -r "$here/installer" "$here/vendor" "$work/payload/"
printf 'def invalid syntax\n' > "$work/payload/src/hearthd.py"
if bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" \
    --payload "$work/payload" >"$work/stage.log" 2>&1; then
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
echo "INSTALL TEST OK"
