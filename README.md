Hearth lets a family member's Hermes assistant and the family's technical helper do administrator work on that person's Linux computer, and the right person approves the work before it runs. The helper runs as root under systemd, listening on the socket /run/hearth.sock, and programs reach it through the `hearth` command. An installer sets it up in one step. Hearth needs Python 3.9 or newer and nothing outside the standard library. Installers for macOS and Windows come later.

## Install

Run the Linux installer as root:

```
sudo ./installer/install-linux.sh --user NAME [--device NAME] [--cresset-url URL --cresset-token-file FILE] [--ssh-admin-key FILE] [--enable-nightly] [--hermes [--desktop]]
```

With `--hermes`, the installer also runs Hermes's own upstream installer for that user. For a test install, `--prefix DIR` puts everything in a folder and leaves the system services alone.

The hearth package, hearthd.py, and authkeys.py are in src/. The installer script and the systemd units are in installer/, and the Hermes skill is in hermes-skill/. The Cresset client is vendor/cresset_notify.py, and the tests are in tests/.

## How requests work

A program asks for an action by name through `hearth`. Hearth accepts only these actions:

- Diagnostics: `diag.disk`, `diag.uptime`, `diag.journal`, `diag.network`, `diag.services`, `diag.updates`, `diag.os`
- Updates: `update.os`, `update.flatpak`, `update.hermes`
- Installs: `install.flatpak`, `install.package`
- `system.restart`
- `run`, a custom shell command

Each argument has to match a fixed pattern, and Hearth rejects any name that starts with a dash.

An action on the policy's auto list runs at once. Anything else waits for approval. The owner approves through Cresset, a notification hub, where Hearth posts a decision with two options, approve and deny. Once a minute, a root timer checks Cresset for answers using the device's own send-scope token. That token can read only this device's decisions. If the owner picks approve, the helper runs the request.

Someone at the computer can approve a waiting request with `hearth approve ID`. Some actions need the owner's approval and cannot be approved this way: the custom command, installing other remote-access tools, changing security software, creating accounts, changing passwords, and disabling or removing Hearth. A request that nobody answers within 24 hours expires.

The skill in hermes-skill/hearth tells Hermes to ask Hearth instead of using sudo and never to approve its own requests.

## Policy

The policy file /etc/hearth/policy.json sets which actions run without waiting for approval. The default auto list covers all diagnostics, OS updates, Flatpak updates, and Hermes updates. It also covers installs from a short vetted Flatpak list and restarts between 02:00 and 05:00 local time. For each action that runs this way, the owner gets a transactional notice.

A restart is put off while a game, a video call, or Steam is running. Hearth checks for gamescope, reaper, or zoom processes to tell.

## Pause and log

Run `hearth pause 2h` to stop every request and approval for two hours. `hearth pause forever` (or `hearth pause off`) keeps Hearth paused until someone runs `hearth resume`. If the optional SSH administrator account is installed, a pause also stops that account's key from being offered.

To see what Hearth has done, run `hearth log` or open /var/log/hearth/activity.log. That log is in plain language, and anyone on the computer can read it. A structured log is kept in /var/log/hearth/actions.jsonl.

## Limits

Hermes runs under the same Unix account as the person at the computer, so Hearth cannot tell them apart when a request is self-approved. Risky actions are covered by the list of actions only the owner can approve and by the owner's answer in Cresset.

## Tests

Run the unit tests, the installer test, and the end-to-end test:

```
python3 -m unittest discover -s tests
sh tests/install-test.sh
sh tests/e2e.sh
```

The end-to-end test needs Linux.

## License

Hearth is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-only), and the full text is in the LICENSE file. If you cannot use the AGPL terms, a separate commercial license is available from the maintainer.
