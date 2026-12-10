#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
export HEARTH_ROOT="$work"
lib="$work/usr/local/lib/hearth"
mkdir -p "$lib" "$work/etc/hearth" "$work/run"
cp -r "$here/src/hearth" "$here/src/hearthd.py" "$lib/"
python3 -c 'import json, sys; print(json.dumps({"device": "e2e-box", "primary_user": sys.argv[1]}))' "$(id -un)" > "$work/etc/hearth/config.json"
uid=$(id -u)
python3 "$lib/hearthd.py" --serve --fake-root-uid "$uid" &
server=$!
trap 'kill $server 2>/dev/null; rm -rf "$work"' EXIT
i=0
while [ ! -S "$work/run/hearth.sock" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
cli="python3 -c 'import sys; sys.path.insert(0, \"$lib\"); from hearth.cli import main; sys.exit(main())'"
run() { PYTHONPATH="$lib" python3 -m hearth.cli "$@"; }

echo "== ping"
run ping
echo "== auto diag runs without asking"
id=$(run request diag.os --via hermes | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
sleep 2
run status "$id" | grep -q '"state": "done"' && echo "diag done"
echo "== custom command waits, self-approve refused"
rid=$(run request run --arg command=id --reason "Check the account" --via hermes | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
run status | grep -q "$rid"
run log | grep -Fq "The request ID is $rid."
HEARTH_DEV_ROOT=1 run status "$rid" | python3 -c 'import json,sys; item=json.load(sys.stdin); assert item["args"] == {"command": "id"} and item["requester_reason"] == "Check the account"'
run approve "$rid" >/dev/null 2>&1 && { echo "FAIL self-approve allowed"; exit 1; } || echo "self-approve refused"
echo "== admin approval executes it"
HEARTH_DEV_ROOT=1 run approve "$rid" | grep -q '"state": "approved"'
sleep 2
run status "$rid" | grep -q '"state": "done"' && echo "custom command done"
echo "== admin denial records its actor"
did=$(run request run --arg command=id | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
if run deny "$did" >/dev/null 2>&1; then
    echo "The primary user denied an administrator-only request."
    exit 1
fi
HEARTH_DEV_ROOT=1 run deny "$did" | grep -q '"denied_by": "admin"'
echo "== pause blocks, resume restores"
run pause 5m >/dev/null
run request diag.disk >/dev/null 2>&1 && { echo "FAIL ran while paused"; exit 1; } || echo "blocked while paused"
run resume >/dev/null
run request diag.disk >/dev/null && echo "works after resume"
sleep 2
echo "== activity log"
run log -n 20
echo "E2E OK"
