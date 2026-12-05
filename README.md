Hearth lets a family member's Hermes assistant and the family's technical helper do administrator work on that person's Linux computer, and the right person approves the work before it runs. The helper runs as root under systemd and listens on the socket /run/hearth.sock. Programs reach it through the `hearth` command. The socket is owned by root with group `hearth` and mode 0660, so a person outside that group cannot open it. Only root and the primary user may send requests, and other accounts get "not allowed". Hearth needs Python 3.9 or newer and nothing outside the standard library. An installer sets it up in one step. Installers for macOS and Windows come later.

## Install

Run the Linux installer as root:

```
sudo ./installer/install-linux.sh --user NAME [--device NAME] [--cresset-url URL --cresset-token-file FILE] [--ssh-admin-key FILE] [--enable-nightly] [--owner-approval-only] [--minimax-key-file FILE] [--warp-org NAME --warp-client-id ID --warp-secret-file FILE] [--no-hermes] [--no-warp]
```

The installer creates the `hearth` group and adds the primary user to it. Every install also installs Cloudflare WARP and runs Hermes's own upstream installer for that user, then queues a Hermes Desktop build that runs at the lowest priority and starts only when no Steam game is running; `--no-warp` and `--no-hermes` skip them. `--warp-org`, `--warp-client-id`, and `--warp-secret-file` enroll WARP into a Zero Trust team without a login, and `--minimax-key-file` makes MiniMax-M3.1-Flash the default Hermes model. Secret files are read once and never printed. For a test install, `--prefix DIR` puts everything in a folder and leaves the system services alone.

The installer stages the new files and checks that they import before it swaps them in. It keeps the previous copy as hearth.old and restores that copy if a later step fails.

To enroll one Linux computer from the owner's computer, run the enrollment script:

```
python tools/hearth-enroll.py HOST --user NAME --cresset-url URL [--device NAME] [--admin-token-command CMD] [--ssh-admin-key FILE] [--minimax-key-command CMD] [--warp-org NAME --warp-client-id ID --warp-secret-command CMD] [--plan]
```

The script mints a send-scope, owner-only Cresset source named hearth-DEVICE and writes its token to the device over SSH without printing it. It then copies Hearth to the device, runs the installer with sudo, and runs `hearth doctor`. Last, it deletes the token copy and the payload. The Cresset admin token comes from CRESSET_ADMIN_TOKEN or from the command given with `--admin-token-command`. With `--plan`, the script lists its steps and changes nothing. The device needs SSH key login and passwordless sudo.

The hearth package, hearthd.py, and authkeys.py are in src/. The installer script and the systemd units are in installer/, the enrollment script is in tools/, and the Hermes skill is in hermes-skill/. The Cresset client is vendor/cresset_notify.py, and the tests are in tests/.

## How requests work

A program asks for an action by name through `hearth`. Hearth accepts only these actions:

- Diagnostics: `diag.disk`, `diag.uptime`, `diag.journal`, `diag.network`, `diag.services`, `diag.updates`, `diag.os`, `diag.games`
- Updates: `update.os`, `update.flatpak`, `update.hermes`
- Installs: `install.flatpak`, `install.package`
- Messages: `notify.aaron`, which sends the administrator a short note through Cresset
- `system.restart`
- `run`, a custom shell command

Each argument has to match a fixed pattern, and Hearth rejects any name that starts with a dash.

An action on the policy's auto list runs at once. Anything else waits for approval. The owner approves through Cresset, a notification hub, where Hearth posts a decision with two options, approve and deny. The decision shows the full action and its arguments. A custom command longer than 600 characters is cut at 600, followed by its length and the first 12 hex digits of its sha256. The requester's reason appears on its own labeled line marked untrusted.

Once a minute, a root timer checks Cresset for answers using the device's own send-scope token. That token can read only this device's decisions. The poller and the Cresset client accept only https URLs, or http for localhost and 127.0.0.1, and never follow redirects, so the token cannot go to another host. If the owner picks approve, the helper runs the request.

Hearth applies approvals and denials under a file lock, and a request runs at most once. At the moment a request runs, the worker checks again that Hearth is not paused, that the request is still approved, and that the policy still allows it. A request approved while Hearth is paused fails and leaves a line in the log.

Someone at the computer can approve a waiting request with `hearth approve ID`. Some actions need the owner's approval and cannot be approved this way: the custom command, installing other remote-access tools, changing security software, creating accounts, changing passwords, and disabling or removing Hearth. A request that nobody answers within 24 hours expires.

When a request finishes, the completion notice carries the action, the exit status, and the number of output lines, never the raw output. The output kept for `hearth status` has obvious secrets redacted and a size cap.

The approval timer also sends a transactional heartbeat to Cresset once a day. If the timer cannot reach Cresset for 30 minutes while requests wait, it sends one warning notice, and it sends one more notice when Cresset answers again.

The skill in hermes-skill/hearth tells Hermes to ask Hearth instead of using sudo, never to approve its own requests, how to work a problem, and how to message the administrator with `notify.aaron`. The skill in hermes-skill/linux-gaming covers Steam, Proton, and NVIDIA troubleshooting on an immutable gaming system. The installer copies every folder under hermes-skill/ into the person's Hermes skills.

## Policy

The policy file /etc/hearth/policy.json sets which actions run without waiting for approval. The default auto list covers all diagnostics, OS updates, Flatpak updates, and Hermes updates. It also covers installs from a short vetted Flatpak list and restarts between 02:00 and 05:00 local time. For each action that runs this way, the owner gets a transactional notice.

Setting `"self_approve": false` in the policy file makes every request outside the auto list wait for the owner in Cresset, so the person at the computer (and Hermes, which runs as that person) cannot approve it locally. Use this where the person is not technical and Hermes is the only way they ask for things.

A restart is put off while a game, a video call, or Steam is running. Hearth checks for gamescope, reaper, or zoom processes to tell.

## Pause and log

Run `hearth pause 2h` to stop every request and approval for two hours. `hearth pause forever` (or `hearth pause off`) keeps Hearth paused until someone runs `hearth resume`. If the optional SSH administrator account is installed, a pause also stops that account's key from being offered.

To see what Hearth has done, run `hearth log` or open /var/log/hearth/activity.log. That log is in plain language, and anyone on the computer can read it. A structured log is kept in /var/log/hearth/actions.jsonl.

Run `hearth doctor` for a plain-language health check. It reports whether Hearth is running, whether it is paused, the state of the `hearth` group, the Cresset address and token, when the approval check last ran, when the last heartbeat went out, and how many requests are waiting. Each line starts with OK, WARN, or FAIL.

## Limits

Hermes runs under the same Unix account as the person at the computer, so Hearth cannot tell them apart when a request is self-approved. A request approved by the person at the computer is only as trusted as that person's account. Risky actions are covered by the list of actions only the owner can approve and by the owner's answer in Cresset.

The optional SSH administrator account has not been tested under SELinux.

## Tests

Run the unit tests, the installer test, and the end-to-end test:

```
python3 -m unittest discover -s tests
sh tests/install-test.sh
sh tests/e2e.sh
```

The unit tests include tests/test_health.py. The end-to-end test needs Linux.

## License

Hearth is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-only), and the full text is in the LICENSE file. If you cannot use the AGPL terms, a separate commercial license is available from the maintainer.
