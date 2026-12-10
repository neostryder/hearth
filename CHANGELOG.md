# Changelog

## [Unreleased]

- [Visible] [Approvals] **Hearth uses local approval by default.** The administrator can find request IDs in `hearth status` or the activity log and approves or denies requests as root.
- [Visible] [Messages] **Hearth supports an optional notice command.** The command can deliver notices through email, a webhook, or a local log. The installer and enrollment tool support local approval without extra setup.
- [Visible] [Docs] **The README now matches the socket permissions, the approval rules, and the installers.** It describes the macOS socket mode, which actions actually run without approval, when a custom command is cut for the approval text, and when the Hermes Desktop build waits.
- [Visible] [Messages] **Activity-log sentences and the Hermes skills say "the administrator".** The message action is now `notify.admin`; the old `notify.aaron` name is no longer accepted.
