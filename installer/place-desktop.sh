#!/bin/sh

warn() {
    printf 'warning: %s\n' "$*" >&2
}

skip() {
    warn "$@"
    exit 0
}

add_to_dock() {
    launchctl print "gui/$(id -u)" >/dev/null 2>&1 || return 0
    python3 -I - "$launcher" <<'PY'
import fcntl, os, plistlib, subprocess, sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

path = Path(sys.argv[1])
# Build and update jobs can reach the same Dock preferences at the same time.
directory = os.open(path.parent, os.O_RDONLY)
fcntl.flock(directory, fcntl.LOCK_EX)
dock = subprocess.run(["defaults", "export", "com.apple.dock", "-"],
                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
items = plistlib.loads(dock.stdout).get("persistent-apps", []) if dock.stdout else []
for item in items:
    url = urlsplit(item.get("tile-data", {}).get("file-data", {}).get("_CFURLString", ""))
    if url.scheme == "file" and url.netloc in ("", "localhost") and unquote(url.path).rstrip("/") == str(path):
        sys.exit()
tile = ("<dict><key>tile-type</key><string>file-tile</string>"
        "<key>tile-data</key><dict><key>file-data</key><dict>"
        "<key>_CFURLString</key><string>" + path.as_uri() + "/</string>"
        "<key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>")
status = subprocess.call(["defaults", "write", "com.apple.dock", "persistent-apps", "-array-add", tile],
                         stdout=subprocess.DEVNULL)
sys.exit(status or subprocess.call(["killall", "Dock"], stdout=subprocess.DEVNULL))
PY
}

replace_bundle() {
    mv -f "$stage/Hermes.app" "$applications/" 2>/dev/null && return 0
    # An existing nonempty bundle needs an atomic swap to stay available during replacement.
    python3 -I - "$stage/Hermes.app" "$launcher" <<'PY'
import ctypes, os, sys

rename = ctypes.CDLL(None, use_errno=True).renamex_np
rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
RENAME_SWAP = 2
if rename(os.fsencode(sys.argv[1]), os.fsencode(sys.argv[2]), RENAME_SWAP):
    error = ctypes.get_errno()
    raise OSError(error, os.strerror(error))
PY
}

[ -n "${HOME:-}" ] || skip "HOME is unset. Hermes Desktop launchers were skipped."
desktop="$HOME/.hermes/hermes-agent/apps/desktop"

case "$(uname -s)" in
    Darwin)
        for bundle in "$desktop"/release/mac*/Hermes.app; do
            [ -d "$bundle" ] && break
        done
        [ -d "$bundle" ] || skip "Hermes Desktop build output is missing."
        applications="$HOME/Applications"
        launcher="$applications/Hermes.app"
        mkdir -p "$applications" || skip "could not create $applications"
        stage=$(mktemp -d "$applications/.hermes.XXXXXXXX") || skip "could not stage $launcher"
        trap 'rm -rf "$stage"' 0
        ditto "$bundle" "$stage/Hermes.app" && replace_bundle || skip "could not place $launcher"
        add_to_dock || warn "could not add Hermes Desktop to the Dock"
        ;;
    Linux)
        for unpacked in "$desktop"/release/linux*-unpacked; do
            [ -d "$unpacked" ] && break
        done
        [ -d "$unpacked" ] || skip "Hermes Desktop build output is missing."
        applications="$HOME/.local/share/applications"
        launcher="$applications/hermes-desktop.desktop"
        # Upstream Hermes writes its own menu entry after a build; a second one would show twice.
        if [ -f "$applications/com.nousresearch.hermes.desktop" ]; then
            printf 'Hermes Desktop launcher: %s
' "$applications/com.nousresearch.hermes.desktop"
            exit 0
        fi
        mkdir -p "$applications" || skip "could not create $applications"
        stage=$(mktemp "$applications/.hermes.XXXXXXXX") || skip "could not stage $launcher"
        trap 'rm -f "$stage"' 0
        cat > "$stage" <<'EOF' || skip "could not write $launcher"
[Desktop Entry]
Type=Application
Name=Hermes
Comment=Open Hermes Desktop
Exec=/bin/bash -lc "hermes desktop --skip-build"
Terminal=false
Categories=Utility;
EOF
        for icon in "$unpacked/resources/icon.png" "$unpacked/resources/apple-touch-icon.png" \
            "$unpacked/resources/hermes.png" "$unpacked/resources/app-icon.png" "$desktop/assets/icon.png"; do
            [ -f "$icon" ] || continue
            printf 'Icon=%s\n' "$icon" | sed 's/\\/\\\\/g' >> "$stage" || skip "could not write $launcher"
            break
        done
        [ ! -d "$launcher" ] && chmod 644 "$stage" && mv -f "$stage" "$launcher" || skip "could not place $launcher"
        if command -v update-desktop-database >/dev/null; then
            update-desktop-database "$applications" >/dev/null ||
                warn "could not refresh the desktop application database"
        fi
        ;;
    *) skip "Hermes Desktop launcher placement is unavailable on this platform." ;;
esac

printf 'Hermes Desktop launcher: %s\n' "$launcher"
exit 0
