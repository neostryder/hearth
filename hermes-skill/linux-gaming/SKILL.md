---
name: linux-gaming
description: Troubleshoot Steam, Proton, and NVIDIA problems on an immutable gaming Linux computer such as Bazzite, and know which fixes need Hearth and which do not.
version: 0.1.0
platforms: [linux]
metadata:
  hermes:
    tags: [gaming, steam, proton, nvidia, bazzite]
    category: devops
---

# Linux gaming troubleshooting

Use this when a game will not start, crashes, stutters, or the screen goes black. Load the `hearth` skill too, because most system-level checks go through it.

## First checks

1. `hearth request diag.games --via hermes --reason "checking before I look at the game problem"`. If a game is running, do not restart anything, do not clear caches for that game, and do not start anything that uses the graphics card. Reading logs is fine.
2. Note the game name and Steam app number (the number in the store page address, or in `~/.local/share/Steam/steamapps/appmanifest_NUMBER.acf`).
3. Ask the person one question at most: when it happens (at launch, in a certain place, after a long time, when switching screens). Skip it if the logs already answer it.

## Where the evidence is

- Kernel graphics errors: `hearth request diag.journal --arg lines=200` and look for `NVRM: Xid`. Without Hearth, `journalctl -k` may work for the person's own account.
- Common Xid numbers on NVIDIA cards: 13 (graphics engine exception) and 31 (memory fault) usually come from the game or its graphics layer. 43 is a reset after a hang. 79 (fallen off the bus) points at power, the slot, or the card itself. 109 (context switch timeout) and 119 or 120 (GSP timeout) point at the driver and the card under load. Treat these as leads, not verdicts.
- Proton logs: in the game's compatibility settings the person can turn logging on; the log lands in the home folder as `steam-NUMBER.log`. Search it for `err:` lines; `fixme:` lines are mostly noise.
- Steam's own logs: `~/.local/share/Steam/logs/`.
- Crash dumps and game logs live inside the Proton prefix: `~/.local/share/Steam/steamapps/compatdata/NUMBER/pfx/drive_c/users/steamuser/`.

## Fixes you can do without Hearth

Do these only when no game is running, and say what you are doing before you do it.

- Verify game files: `steam steam://validate/NUMBER` while Steam is open (it restarts the check inside Steam).
- Clear that game's shader cache: delete `~/.local/share/Steam/steamapps/shadercache/NUMBER`. The first launch afterward is slow, so warn the person.
- Try another Proton version: the person picks it in Steam under the game's properties and compatibility, or you can add versions with the ProtonPlus app if it is installed. Change only one thing at a time and write down what you changed.
- Launch options that Proton reads from the environment can go in a `user_settings.py` inside the Proton folder (for example `~/.local/share/Steam/steamapps/common/Proton - Experimental/user_settings.py`), conditional on the app number. Prefer this over editing Steam's own settings file, which Steam rewrites while it is running.
- Do not edit `localconfig.vdf` while Steam is open.
- Keep a record of every change in `~/.hermes/notes/gaming-changes.md` (date, game, what changed, result) so the administrator can see what was tried.

## When the screen goes black

- A black screen after switching the TV or monitor input points at the display link (cable, input switching, HDR handshake), not the game. Ask whether it happens only after switching inputs, and check `diag.journal` for display or GPU lines at that time.
- Do not change display settings, HDR, or refresh rate without telling the person first.

## Immutable system notes

- On Bazzite and similar systems the base system is read-only. There is no ordinary `dnf` or `apt`. Apps come from Flatpak (`install.flatpak`); system packages layer on with `install.package` and need a restart to take effect; tools for the person's account only can come from Homebrew or a container.
- Operating system updates download in the background and apply at the next restart. They never need to interrupt a game, so wait for the game to end.
- A bad update can be rolled back with `rpm-ostree rollback`, which needs the administrator's approval through `run`.

## Do not

- Do not change driver, kernel, or boot settings.
- Do not stop, restart, or reconfigure other services running on the computer unless the `this-computer` skill says it is yours to touch.
- Do not try several fixes at once. A fix that cannot be separated from the others teaches nothing.
- Do not promise the problem is solved after one good run. Crashes that happen once a day need several days of evidence.
