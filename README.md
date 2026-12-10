# Hearth

Hearth is a root helper for one person's Linux or macOS computer. A program running as that person, usually an assistant, asks for administrator work, Hearth holds the request, and an administrator approves it before it runs. The service is socket-activated Python. It needs Python 3.9 or newer and uses only the standard library.

## Quick start

On Linux, run these commands from the checkout as the account that will use Hearth. On macOS, use `installer/install-macos.sh` in the first command after installing the Command Line Tools.

```sh
sudo bash installer/install-linux.sh --user "$(id -un)" --no-hermes --no-warp
sudo hearth doctor
sudo hearth request diag.os --wait 15
```

The `hearth` command sends one JSON line over a Unix socket, and `hearthd.py` answers that connection. On Linux, systemd listens on `/run/hearth.sock`. `installer/systemd/hearth.socket` sets `SocketGroup=hearth` and `SocketMode=0660` and leaves `SocketUser=` unset. In system context, systemd's default for an unset socket user is root. On macOS, launchd listens on `/var/db/hearth/sock/hearth.sock` with `SockPathMode` 438, which is octal 0666. The installer makes the parent directory root:`hearth` and mode 0750, and that directory is what keeps other accounts away from the socket. The daemon answers `ping` for any peer that can open the socket. Every other operation is accepted only from uid 0 or from the uid of `primary_user` in `/etc/hearth/config.json`. The installer adds that user to the `hearth` group. Root and members of that group can open the Linux socket.

Hearth runs an approved action as root. It does not sandbox the command. The default policy runs diagnostics, operating-system updates, Flatpak updates, Homebrew updates, Hermes updates, and `notify.admin` without asking. Root can approve any pending action, including `run`. Output kept for `hearth status ID` replaces a line that matches a simple secret pattern and keeps the last 4000 characters. A pause stops the optional `hearth-admin` SSH key from being offered to new logins. That account, when it is installed, has passwordless sudo, and a pause does not close an SSH session that is already open. That SSH setup has not been tested under SELinux. This file is the operator guide. `SECURITY.md` says how to report a vulnerability, and the assistant skills are in `hermes-skill/`.

## Install

Run the Linux installer as root:

```
sudo bash installer/install-linux.sh --user NAME [--device NAME] [--admin-name NAME] [--ssh-admin-key FILE] [--enable-nightly] [--owner-approval-only] [--minimax-key-file FILE] [--warp-org NAME --warp-client-id ID --warp-secret-file FILE] [--no-hermes] [--no-warp]
```

The installer creates the `hearth` group and adds the primary user to it. Without `--prefix`, it also installs Cloudflare WARP and runs Hermes's upstream installer for that user. `--no-warp` and `--no-hermes` skip them. The Linux installer then queues a Hermes Desktop build at nice 19 with idle I/O. The build waits until `pgrep` no longer sees `reaper` launching a Steam app (`SteamLaunch AppId=`). It does not wait for every Steam process. `--warp-org`, `--warp-client-id`, and `--warp-secret-file` enroll WARP into a Zero Trust team without a login, and `--minimax-key-file` makes MiniMax-M4 the default Hermes model. Secret files are read once and never printed. `--prefix DIR` writes the files under DIR, skips WARP and Hermes, and does not start services.

The installer stages the new files and checks that they import before it swaps them in. It keeps the previous copy at `/usr/local/lib/hearth.old` and restores that copy if a later step fails.

On macOS, install the Command Line Tools so `/usr/bin/python3` is Python 3.9 or newer, then run the macOS installer:

```
sudo /bin/bash ./installer/install-macos.sh --user NAME [--enable-nightly]
```

The macOS installer accepts the Linux options above and uses launchd. It copies the Hermes skills whose front matter lists `macos`, and it queues a Desktop build at nice 19 with low-priority I/O. That build does not wait for a game. You may need to turn on Remote Login in System Settings > General > Sharing. Homebrew, Cloudflare WARP, and Hermes Desktop each have their own OS and hardware requirements.

An administrator can run the macOS installer through sudo with `--user NAME` to set up Hearth for a standard account, and Hermes runs as that account. If a Homebrew prefix is already present, the installer records its non-root owner as `brew_user` in `/etc/hearth/config.json`. If Homebrew is not installed, it records the administrator who ran sudo when that account is an administrator, or the primary user when that user is an administrator. If neither qualifies, the Homebrew steps are skipped. Hearth uses `brew_user` for Homebrew actions.

When you reinstall on macOS, `--user` sets the primary user. Nightly maintenance keeps its current setting unless you pass `--enable-nightly`. The `--ssh-admin-key` option takes a single-line SSH public key. If the upstream Hermes installer or a Hermes model setting fails, the installer prints the command to retry.

### Upgrade

Before upgrading, replace `notify.aaron` with `notify.admin` in callers and in the saved `auto_actions` list in `/etc/hearth/policy.json`. Then rerun the installer to update the installed files and skills. Any pending requests using the retired action name should be resubmitted with `notify.admin`.

A reinstall preserves an existing notification relay and its adapter when the relay options are omitted. To switch to local-only approval, move the relay configuration JSON out of `/etc/hearth` before rerunning the installer. The relay configuration contains the `url` and `secret_command` fields. Keep the moved file and its token file accessible only to root. With local-only approval, the administrator uses `sudo hearth status ID`, `sudo hearth approve ID`, and `sudo hearth deny ID`.

To enroll a Linux or macOS computer from the owner's computer, run the enrollment script:

```
python tools/hearth-enroll.py HOST --user NAME [--device NAME] [--admin-name NAME] [--ssh-admin-key FILE] [--minimax-key-command CMD] [--warp-org NAME --warp-client-id ID --warp-secret-command CMD] [--plan]
```

The script copies Hearth to a private staging directory on the device over SSH, runs the installer with sudo, and runs `hearth doctor`. It removes the staging directory afterward. With `--plan`, the script lists its steps and changes nothing. The device needs SSH key login and passwordless sudo.

The hearth package, hearthd.py, and authkeys.py are in src/. The installers, the systemd units, and the launchd plists are in installer/. The enrollment script is in tools/, the Hermes skills are in hermes-skill/, and the tests are in tests/.

## How requests work

A program asks for an action by name through `hearth`. Hearth accepts only these actions:

- Diagnostics: `diag.disk`, `diag.uptime`, `diag.journal`, `diag.network`, `diag.services`, `diag.updates`, `diag.os`, `diag.games`
- Updates: `update.os`, `update.flatpak` (Linux), `update.brew` (macOS), `update.hermes`. On dnf, `update.os` runs `dnf -y upgrade --security`. On apt it is a full upgrade, on rpm-ostree it is `rpm-ostree upgrade`, and on macOS it is `softwareupdate --install --recommended` when that program is on `PATH`.
- Installs: `install.flatpak` (Linux), `install.brew` (macOS), `install.package`
- Messages: `notify.admin`, which records a short note for the administrator and sends it through the notice command when configured.
- `system.restart`
- `run`, a custom shell command

App ids and package names have to match a fixed pattern, and a value that starts with a dash is rejected. A `run` command and a `notify.admin` message are length-limited text, and they may start with a dash.

The policy runs auto actions at once. Other requests enter the `pending` state. The default approval workflow is local. The administrator runs `sudo hearth status` to list pending requests and `sudo hearth status ID` to review the complete stored `args`, including the full command for `run`. The `requester_reason` field contains untrusted text from the requester. The administrator can also find pending request IDs with `hearth log` or in `/var/log/hearth/activity.log`. After reviewing the request, the administrator runs `sudo hearth approve ID` or `sudo hearth deny ID`. Hearth records who denied the request in `denied_by` and in the activity log.

Hearth applies approvals and denials under a file lock, and a request runs at most once. At the moment a request runs, the worker checks again that Hearth is not paused, that the request is still approved, and that the current policy still allows that approval. A new request or a new approval during a pause is refused and is not written to the activity log. A request that was already approved, and then reaches the worker after a pause starts, fails and does leave a line in the log.

The primary user and programs running as that user can approve requests that the policy marks as self-approvable, and they can deny their own requests that meet that rule. Root can deny any pending request. Hearth always requires administrator approval for `run`, regardless of the policy lists. The policy also lists reserved names such as `security.change` and `account.change`. Hearth accepts those jobs through `run`, subject to administrator approval. A request that nobody answers within 24 hours expires the next time Hearth handles a command. The socket handler gives each client five seconds to send a complete request line.

## Notifications

The activity log records requests and their outcomes. The action log at `/var/log/hearth/actions.jsonl` records the text of each `notify.admin` message. When the administrator configures `notify_command`, Hearth also delivers pending-request notices, completion summaries, administrator messages, and a daily heartbeat. The command can receive a warning if approval checks go unanswered for 30 minutes with requests pending, and a notice when checks recover. Completion summaries contain the action, exit status, and output line count.

The administrator can add `notify_command` to `/etc/hearth/config.json` without reinstalling. The setting takes a JSON array of strings that starts with an absolute executable path. Hearth appends one argument containing the notice title and body. A pending notice includes the request ID, the action and its arguments, and the requester reason labeled as untrusted and shortened to 200 characters. If a custom command and reason make the description longer than 1000 characters, Hearth keeps 600 characters of the command and includes its original length and a shortened SHA-256 hash. Hearth runs the command as root, without a shell, with a five-second timeout, closed input, and discarded output. The notice command has no role in approving or denying requests.

Both the configuration file and its directory must belong to root and allow writes only by root. The configuration file and its directory must be real filesystem entries rather than symlinks. The hook executable and every directory traversed to reach it, including through symlinks, must be owned by root and must disallow group and world writes. The administrator must keep any scripts or other code that the hook loads under root control and use fixed arguments that treat the final argument as data. Request text is untrusted and can appear in process arguments, messages, and logs. The administrator should keep credentials out of hook arguments and requests.

Each example is a complete setting in a JSON object. The administrator adds one setting to the existing configuration and adjusts the executable paths or destination for the host.

The mail example uses the local mail system to deliver the notice to the administrator.

```json
{"notify_command": ["/usr/bin/python3", "-I", "-c", "import subprocess, sys; subprocess.run(['/usr/bin/mail', '-s', 'Hearth notice', 'admin@example.org'], input=sys.argv[1], text=True, timeout=4, check=True)"]}
```

The webhook example sends the notice to an HTTPS endpoint that accepts a plain text POST body.

```json
{"notify_command": ["/usr/bin/curl", "--disable", "--fail", "--silent", "--max-time", "4", "--url", "https://example.org/hearth", "--data-raw"]}
```

The local file example appends one JSON-encoded message per line in a root-managed log directory.

```json
{"notify_command": ["/usr/bin/python3", "-I", "-c", "import json, os, sys; fd = os.open('/var/log/hearth/notices.log', os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600); print(json.dumps(sys.argv[1]), file=os.fdopen(fd, 'w'))"]}
```

The skill in hermes-skill/hearth tells the assistant to ask Hearth instead of using sudo, never to approve its own requests, how to work a problem, and how to message the administrator with `notify.admin`. The skill in hermes-skill/linux-gaming is Linux-only and covers Steam, Proton, and NVIDIA troubleshooting on an immutable gaming system. On macOS, `diag.games` prints `No game helper is installed on this Mac.`

## Policy

Hearth reads `admin_name` from /etc/hearth/config.json, and from /etc/hearth/policy.json when config does not set it. That name appears in the activity log and in approval replies. A missing or blank value shows as "the administrator", with a capital letter when the name starts a sentence.

The policy file /etc/hearth/policy.json sets which actions run without waiting for approval. The default auto list covers all diagnostics, `notify.admin`, OS updates, Flatpak updates, Homebrew updates, and Hermes updates. It also covers installs from short vetted Flatpak and Homebrew lists, and restarts between 02:00 and 05:00 local time. On macOS, `install.package` also uses Homebrew and waits for approval by default.

Setting `"self_approve": false` in the policy file makes every request outside the auto list wait for an approval that the person at the computer cannot give, so that person and the assistant cannot approve it locally. Root on the computer still can. Use the setting where the person is not technical and the assistant is the only way they ask for things.

Hearth puts off a restart while gamescope, reaper, or zoom is running on Linux, or while zoom.us or steam_osx is running on macOS.

## Pause and log

Run `hearth pause 2h` to stop every new request and approval for two hours. `hearth pause forever` (or `hearth pause off`) keeps Hearth paused until someone runs `hearth resume`. If the optional SSH administrator account is installed, a pause also stops that account's key from being offered.

To see what Hearth has done, run `hearth log` or open /var/log/hearth/activity.log. That log is mode 0644, in plain language, and anyone on the computer can read it. A structured log is kept in /var/log/hearth/actions.jsonl with mode 0640.

Run `hearth doctor` for a health check. If the helper is not running, the command says so and prints no check lines. When it answers, each line starts with OK, WARN, or FAIL. Doctor reports whether Hearth is running or paused, whether the `hearth` group exists, and how many requests are waiting. With a valid notice command, it reports when the last heartbeat went out. Doctor checks the hook without running it and warns about missing or non-executable programs and unsafe ownership or permissions.

## Limits

The assistant runs under the same Unix account as the person at the computer, so Hearth cannot tell them apart when a request is self-approved. A request approved by that account is only as trusted as the account. `run` is the accepted action that account cannot approve. Root on the computer can.

## Tests

Run the unit tests, the installer tests, and the end-to-end test:

```
python3 -m unittest discover -s tests
sh tests/install-test.sh
bash tests/install-macos-test.sh
sh tests/e2e.sh
```

The unit tests pin the platform to Linux or macOS in each test, so they pass on any host. The Linux installer test and the end-to-end test need Linux, and the macOS installer test needs macOS.

## License

Hearth is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-only), and the full text is in the LICENSE file. If you cannot use the AGPL terms, a separate commercial license is available from the maintainer.
