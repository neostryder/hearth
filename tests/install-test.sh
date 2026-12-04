#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bash -n "$here/installer/install-linux.sh"
echo "syntax ok"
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
bash "$here/installer/install-linux.sh" --prefix "$work/root" --user "$(id -un)" --device other >/dev/null
grep -q '"device": "testbox"' "$work/root/etc/hearth/config.json" || { echo "rerun overwrote config"; exit 1; }
echo "rerun keeps config"
echo "INSTALL TEST OK"
