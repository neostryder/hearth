# Hearth

Hearth is a root helper for one person's Linux or macOS computer. A program running as that person, usually an assistant, asks for administrator work, Hearth holds the request, and an administrator approves it before it runs. The service is socket-activated Python. It needs Python 3.9 or newer and uses only the standard library.

The `hearth` command sends one JSON line over a Unix socket, and `hearthd.py` answers that connection. On Linux, systemd listens on `/run/hearth.sock`. `installer/systemd/hearth.socket` sets `SocketGroup=hearth` and `SocketMode=0660` and leaves `SocketUser=` unset. In system context, systemd's default for an unset socket user is root. On macOS, launchd listens on `/var/db/hearth/sock/hearth.sock` with `SockPathMode` 438, which is octal 0666. The installer makes the parent directory root:`hearth` and mode 0750, and that directory is what keeps other accounts away from the socket. The daemon answers `ping` for any peer that can open the socket. Every other operation is accepted only from uid 0 or from the uid of `primary_user` in `/etc/hearth/config.json`. The installer adds that user to the `hearth` group. Root and members of that group can open the Linux socket.

Hearth runs an approved action as root. It does not sandbox the command. The default policy runs diagnostics, operating-system updates, Flatpak updates, Homebrew updates, Hermes updates, and `notify.admin` without asking. Other known actions wait. The person at the computer, and any program with that uid, can approve a waiting request with `hearth approve`, except `run`. Root's `hearth approve` counts as the administrator, including for `run`, and the Cresset poller uses that same root path. Output kept for `hearth status` replaces a line that matches a simple secret pattern and keeps the last 4000 characters. A pause stops the optional `hearth-admin` SSH key from being offered to new logins. That account, when it is installed, has passwordless sudo, and a pause does not close an SSH session that is already open. That SSH setup has not been tested under SELinux. This file is the operator guide. `SECURITY.md` says how to report a vulnerability, and the assistant skills are in `hermes-skill/`.

## Install

Run the Linux installer as root:

```
sudo ./installer/install-linux.sh --user NAME [--device NAME] [--admin-name NAME] [--cresset-url URL --cresset-token-file FILE] [--ssh-admin-key FILE] [--enable-nightly] [--owner-approval-only] [--minimax-key-file FILE] [--warp-org NAME --warp-client-id ID --warp-secret-file FILE] [--no-hermes] [--no-warp]
```

The installer creates the `hearth` group and adds the primary user to it. Without `--prefix`, it also installs Cloudflare WARP and runs Hermes's upstream installer for that user. `--no-warp` and `--no-hermes` skip them. The Linux installer then queues a Hermes Desktop build at nice 19 with idle I/O. The build waits until `pgrep` no longer sees `reaper` launching a Steam app (`SteamLaunch AppId=`). It does not wait for every Steam process. `--warp-org`, `--warp-client-id`, and `--warp-secret-file` enroll WARP into a Zero Trust team without a login, and `--minimax-key-file` makes MiniMax-M4 the default Hermes model. Secret files are read once and never printed. `--prefix DIR` writes the files under DIR, skips WARP and Hermes, and does not start services.

The installer stages the new files and checks that they import before it swaps them in. It keeps the previous copy at `/usr/local/lib/hearth.old` and restores that copy if a later step fails.

On macOS, install the Command Line Tools so `/usr/bin/python3` is Python 3.9 or newer, then run the macOS installer:

```
sudo /bin/bash ./installer/install-macos.sh --user NAME [--enable-nightly]
```

The macOS installer accepts the Linux options above and uses launchd. It copies the Hermes skills whose front matter lists `macos`, and it queues a Desktop build at nice 19 with low-priority I/O. That build does not wait for a game. You may need to turn on Remote Login in System Settings > General > Sharing. Homebrew, Cloudflare WARP, and Hermes Desktop each have their own OS and hardware requirements.

An administrator can run the macOS installer through sudo with `--user NAME` to set up Hearth for a standard account, and Hermes runs as that account. If a Homebrew prefix is already present, the installer records its non-root owner as `brew_user` in `/etc/hearth/config.json`. If Homebrew is not installed, it records the administrator who ran sudo when that account is an administrator, or the primary user when that user is an administrator. If neither qualifies, the Homebrew steps are skipped. Hearth uses `brew_user` for Homebrew actions.

When you reinstall on macOS, `--user` sets the primary user. Nightly maintenance keeps its current setting unless you pass `--enable-nightly`. Pass `--cresset-url` and `--cresset-token-file` together, and give `--ssh-admin-key` a single-line SSH public key. If the upstream Hermes installer or a Hermes model setting fails, the installer prints the command to retry.

The Linux and macOS installers and the enroll tool accept an optional `--admin-name NAME` flag, which saves the name as `admin_name` in `/etc/hearth/config.json` so that approval messages say "Waiting for NAME to approve it." Without the flag, messages say "the administrator". To change the saved name, run the installer again with a new `--admin-name` value.

To enroll a Linux or macOS computer from the owner's computer, run the enrollment script:

```
python tools/hearth-enroll.py HOST --user NAME --cresset-url URL [--device NAME] [--admin-name NAME] [--admin-token-command CMD] [--ssh-admin-key FILE] [--minimax-key-command CMD] [--warp-org NAME --warp-client-id ID --warp-secret-command CMD] [--plan]
```

The script mints a send-scope, owner-only Cresset source named hearth-DEVICE and writes its token to the device over SSH without printing it. It then copies Hearth to the device, runs the installer with sudo, and runs `hearth doctor`. Last, it removes the staging directory, which holds the token and the copied tree. The Cresset admin token comes from CRESSET_ADMIN_TOKEN or from the command given with `--admin-token-command`. With `--plan`, the script lists its steps and changes nothing. The device needs SSH key login and passwordless sudo.

The hearth package, hearthd.py, and authkeys.py are in src/. The installers, the systemd units, and the launchd plists are in installer/. The enrollment script is in tools/, and the Hermes skills are in hermes-skill/. The Cresset client is vendor/cresset_notify.py, and the tests are in tests/.

## How requests work

A program asks for an action by name through `hearth`. Hearth accepts only these actions:

- Diagnostics: `diag.disk`, `diag.uptime`, `diag.journal`, `diag.network`, `diag.services`, `diag.updates`, `diag.os`, `diag.games`
- Updates: `update.os`, `update.flatpak` (Linux), `update.brew` (macOS), `update.hermes`. On dnf, `update.os` runs `dnf -y upgrade --security`. On apt it is a full upgrade, on rpm-ostree it is `rpm-ostree upgrade`, and on macOS it is `softwareupdate --install --recommended` when that program is on `PATH`.
- Installs: `install.flatpak` (Linux), `install.brew` (macOS), `install.package`
- Messages: `notify.admin`, which sends the administrator a short note through Cresset
- `system.restart`
- `run`, a custom shell command

App ids and package names have to match a fixed pattern, and a value that starts with a dash is rejected. A `run` command and a `notify.admin` message are length-limited text, and they may start with a dash.

An action on the policy's auto list runs at once. Anything else waits for approval. The owner approves through Cresset, a notification hub, where Hearth posts a decision with two options, approve and deny. The decision shows the action and its arguments. For `run`, the text is the command. The requester's reason is flattened to one line, cut at 200 characters, and placed on its own line labeled untrusted. If the command and that reason line would make the description longer than 1000 characters, the command is cut at 600 characters and the description adds the original length and the first 12 hex digits of the sha256 of the whole command.

When Cresset is configured, a root timer checks it about once a minute: `hearth-poll.timer` on Linux and `com.hearth.poll` on macOS. The poller and the vendored Cresset client accept only https URLs, or http for the hostnames localhost and 127.0.0.1, and both refuse redirects, so a redirect cannot send the token to another host. The poller also rejects a URL that has a username, a query, or a fragment. It loads at most 200 decisions and applies approve or deny only when the decision reference is `hearth:DEVICE:ID`. Hearth does not read the token's scope. Enrollment asks Cresset for a send-scope, owner-only source, and a token written into the config by hand is used as it is. If the owner picks approve, the helper runs the request.

Hearth applies approvals and denials under a file lock, and a request runs at most once. At the moment a request runs, the worker checks again that Hearth is not paused, that the request is still approved, and that the current policy still allows that approval. A new request or a new approval during a pause is refused and is not written to the activity log. A request that was already approved, and then reaches the worker after a pause starts, fails and does leave a line in the log.

Someone at the computer can approve a waiting request with `hearth approve ID`. The only accepted action that person cannot approve is `run`. The default policy also names `install.remote_tool`, `security.change`, `account.change`, `password.change`, `hearth.disable`, and `hearth.remove`. Those names are not actions Hearth accepts. Doing one of those jobs means a `run` command, which root or the Cresset approval can allow. A request that nobody answers within 24 hours expires the next time a request is handled or the poller runs.

When a request finishes, the completion notice carries the action, the exit status, and the number of output lines, never the raw output. The output kept for `hearth status` is the redacted, capped text described above.

The approval timer also sends a transactional heartbeat to Cresset once a day when that send succeeds. If decision polls fail for 30 minutes while requests are waiting, it sends a warning and does not send another until a later outage. The next poll that gets an answer attempts one recovery notice and does not retry it if the send fails. Polls do not fetch decisions when nothing is waiting, so that warning is not sent for an idle computer.

The skill in hermes-skill/hearth tells the assistant to ask Hearth instead of using sudo, never to approve its own requests, how to work a problem, and how to message the administrator with `notify.admin`. The skill in hermes-skill/linux-gaming is Linux-only and covers Steam, Proton, and NVIDIA troubleshooting on an immutable gaming system. On macOS, `diag.games` prints `No game helper is installed on this Mac.`

## Policy

Hearth reads `admin_name` from /etc/hearth/config.json, and from /etc/hearth/policy.json when config does not set it. That name appears in the activity log and in approval replies. A missing or blank value shows as "the administrator", with a capital letter when the name starts a sentence.

The policy file /etc/hearth/policy.json sets which actions run without waiting for approval. The default auto list covers all diagnostics, `notify.admin`, OS updates, Flatpak updates, Homebrew updates, and Hermes updates. It also covers installs from short vetted Flatpak and Homebrew lists, and restarts between 02:00 and 05:00 local time. On macOS, `install.package` also uses Homebrew and waits for approval by default. The owner gets a transactional notice for each action that runs automatically.

Setting `"self_approve": false` in the policy file makes every request outside the auto list wait for an approval that the person at the computer cannot give, so that person and the assistant cannot approve it locally. Root on the computer still can. Use the setting where the person is not technical and the assistant is the only way they ask for things.

Hearth puts off a restart while gamescope, reaper, or zoom is running on Linux, or while zoom.us or steam_osx is running on macOS.

## Pause and log

Run `hearth pause 2h` to stop every new request and approval for two hours. `hearth pause forever` (or `hearth pause off`) keeps Hearth paused until someone runs `hearth resume`. If the optional SSH administrator account is installed, a pause also stops that account's key from being offered.

To see what Hearth has done, run `hearth log` or open /var/log/hearth/activity.log. That log is mode 0644, in plain language, and anyone on the computer can read it. A structured log is kept in /var/log/hearth/actions.jsonl with mode 0640.

Run `hearth doctor` for a health check. If the helper is not running, the command says so and prints no check lines. When it answers, each line starts with OK, WARN, or FAIL. The lines say that Hearth is running, whether it is paused, whether the `hearth` group exists, whether the saved Cresset URL is https or http on localhost or 127.0.0.1, whether the token file is non-empty, when the approval check last ran, when the last heartbeat went out, and how many requests are waiting. Doctor does not contact Cresset, and it does not list the members of the group.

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
