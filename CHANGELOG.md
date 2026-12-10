# Changelog

## [Unreleased]

- [Visible] [Approvals] **Hearth uses local approval by default.** The administrator can find request IDs in `hearth status` or the activity log and approves or denies requests as root.
- [Visible] [Approvals] **Root can inspect complete request arguments.** Hearth labels requester text, always requires administrator approval for `run`, restricts denials, and names the actor that denied a request. The socket handler closes incomplete requests after a five-second deadline.
- [Visible] [Messages] **Hearth supports an optional notice command.** The command can deliver notices through email, a webhook, or a local log. The installer and enrollment tool support local approval without extra setup.
- [Visible] [Messages] **Hearth checks notice executable ownership, permissions, and availability.** Doctor reports unusable hooks and a missing adapter for an existing relay. The relay accepts messages that start with a dash.
- [Visible] [Docs] **The README now matches the socket permissions, the approval rules, and the installers.** It describes the macOS socket mode, which actions actually run without approval, when a custom command is cut for the approval text, and when the Hermes Desktop build waits.
- [Visible] [Messages] **The message action is now `notify.admin`.** Before upgrading, replace the retired `notify.aaron` action identifier in callers and in the saved `auto_actions` list in `/etc/hearth/policy.json`, then rerun the installer.
- [Visible] [Install] **The launchers use isolated Python and the installers keep existing relay configuration and delivery.** The Linux installer writes skills as the primary user. The README includes a minimal installation and the steps to switch to local-only approval.
