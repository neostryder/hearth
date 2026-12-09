#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
placer="$here/installer/place-desktop.sh"
export HOME="$work/test home" TEST_LOG="$work/log" TEST_DOCK="$work/dock"
export TEST_PYTHON="$(command -v python3)"
mkdir -p "$HOME" "$work/bin"

cat > "$work/bin/shim" <<'EOF'
#!/bin/sh
set -eu
case "${0##*/}" in
    uname) [ "$1" = -s ]; printf '%s\n' "$TEST_OS" ;;
    ditto) [ "${TEST_DITTO_FAIL:-0}" = 0 ]; cp -R "$1" "$2" ;;
    launchctl) [ "$*" = "print gui/$(id -u)" ] && [ "${TEST_GUI:-1}" = 1 ] ;;
    defaults)
        [ "$2" = com.apple.dock ]
        case "$1" in
            export)
                [ "$3" = - ] && [ -f "$TEST_DOCK" ]
                printf '<plist><dict><key>persistent-apps</key><array>'
                cat "$TEST_DOCK"
                printf '</array></dict></plist>'
                ;;
            write)
                [ "$3 $4" = 'persistent-apps -array-add' ]
                printf '%s\n' "$5" >> "$TEST_DOCK"
                ;;
            *) exit 1 ;;
        esac
        ;;
    killall) [ "$*" = Dock ]; printf '%s\n' "$*" >> "$TEST_LOG" ;;
    update-desktop-database) printf '%s\n' "$1" >> "$TEST_LOG" ;;
    python3)
        if [ "$#" -ne 4 ] || [ "$1 $2" != '-I -' ]; then
            exec "$TEST_PYTHON" "$@"
        fi
        # Linux provides the same atomic exchange through renameat2.
        exec "$TEST_PYTHON" -I -c '
import ctypes, sys

libc = ctypes.CDLL(None, use_errno=True)
libc.renamex_np = lambda source, target, flags: libc.renameat2(-100, source, -100, target, flags)
ctypes.CDLL = lambda *args, **kwargs: libc
exec(sys.stdin.read())
' "$3" "$4"
        ;;
esac
EOF
chmod 755 "$work/bin/shim"
for name in uname ditto launchctl defaults killall update-desktop-database; do
    ln -s shim "$work/bin/$name"
done
if [ "$(uname -s)" = Linux ]; then
    ln -s shim "$work/bin/python3"
fi
export PATH="$work/bin:$PATH"

export TEST_OS=Darwin
desktop="$HOME/.hermes/hermes-agent/apps/desktop"
mac_app="$desktop/release/mac-arm64/Hermes.app"
launcher="$HOME/Applications/Hermes.app"
mkdir -p "$mac_app/Contents"
printf 'old\n' > "$mac_app/Contents/version"
[ "$(TEST_GUI=0 sh "$placer")" = "Hermes Desktop launcher: $launcher" ]
[ ! -e "$TEST_DOCK" ]
cmp "$mac_app/Contents/version" "$launcher/Contents/version"
mv "$desktop/release/mac-arm64" "$desktop/release/mac"
mac_app="$desktop/release/mac/Hermes.app"
printf 'new\n' > "$mac_app/Contents/version"
sh "$placer" > "$work/first" &
first=$!
sh "$placer" > "$work/second" &
second=$!
wait "$first"
wait "$second"
grep -qxF "Hermes Desktop launcher: $launcher" "$work/first"
cmp "$work/first" "$work/second"
cmp "$mac_app/Contents/version" "$launcher/Contents/version"

printf 'failed copy\n' > "$mac_app/Contents/version"
[ -z "$(TEST_DITTO_FAIL=1 sh "$placer" 2> "$work/warning")" ]
grep -qxF "warning: could not place $launcher" "$work/warning"
grep -qxF new "$launcher/Contents/version"
[ "$(sh "$placer")" = "Hermes Desktop launcher: $launcher" ]
[ "$(cat "$TEST_LOG")" = Dock ]
"$TEST_PYTHON" - "$TEST_DOCK" "$launcher" <<'PY'
import plistlib, sys
from pathlib import Path

items = plistlib.loads(b"<plist><array>" + Path(sys.argv[1]).read_bytes() + b"</array></plist>")
assert items == [{"tile-type": "file-tile", "tile-data": {"file-data": {
    "_CFURLString": Path(sys.argv[2]).as_uri() + "/", "_CFURLStringType": 15,
}}}]
PY
echo "macOS copy, replacement, headless placement, and single Dock entry passed"

export TEST_OS=Linux
applications="$HOME/.local/share/applications"
launcher="$applications/hermes-desktop.desktop"
icon="$desktop/release/linux-unpacked/resources/icon.png"
[ -z "$(sh "$placer" 2> "$work/warning")" ]
grep -qxF 'warning: Hermes Desktop build output is missing.' "$work/warning"
[ ! -e "$launcher" ]
mkdir -p "$(dirname "$icon")"
touch "$icon"
[ "$(sh "$placer")" = "Hermes Desktop launcher: $launcher" ]
cat > "$work/expected" <<EOF
[Desktop Entry]
Type=Application
Name=Hermes
Comment=Open Hermes Desktop
Exec=/bin/bash -lc "hermes desktop --skip-build"
Terminal=false
Categories=Utility;
Icon=$icon
EOF
cmp "$work/expected" "$launcher"
[ "$(sh "$placer")" = "Hermes Desktop launcher: $launcher" ]
cmp "$work/expected" "$launcher"
[ "$(grep -cxF "$applications" "$TEST_LOG")" -eq 2 ]
rm -f "$launcher"
upstream="$applications/com.nousresearch.hermes.desktop"
touch "$upstream"
[ "$(sh "$placer")" = "Hermes Desktop launcher: $upstream" ]
[ ! -e "$launcher" ]
echo "Linux desktop entry, icon, cache refresh, upstream entry, and missing-build warning passed"
