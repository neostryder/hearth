WHAT = {
    "diag.disk": "check disk space",
    "diag.uptime": "check how long the computer has been running",
    "diag.journal": "read recent system warnings",
    "diag.network": "check the network connection",
    "diag.services": "check for failed background services",
    "diag.updates": "check for waiting updates",
    "diag.os": "read the system version",
    "diag.games": "check whether a game is running and AI is paused",
    "notify.admin": "send {admin} a message",
    "update.os": "download system updates",
    "update.flatpak": "update apps",
    "update.brew": "update Homebrew apps and packages",
    "update.hermes": "update Hermes",
    "install.flatpak": "install {app}",
    "install.brew": "install {name} with Homebrew",
    "install.package": "install the package {name}",
    "system.restart": "restart the computer",
    "run": "run a custom command",
}

TEXT = {
    "who_hermes": "Hermes",
    "who_user": "You",
    "asked": "{who} asked to {what}.",
    "auto": "It is on the pre-approved list, so it ran without waiting.",
    "waiting": "Waiting for {admin} to approve it.",
    "waiting_id": "The request ID is {id}.",
    "approved_admin": "{admin} approved it.",
    "approved_self": "You approved it.",
    "denied_admin": "{admin} denied it.",
    "denied_self": "The primary user ({user}) denied it.",
    "denied_relay": "The notification relay denied it.",
    "expired": "Nobody answered in time, so it was dropped.",
    "done": "It finished.",
    "failed": "It did not finish: {why}",
    "paused": "Remote help is paused until {until}, so nothing ran.",
    "paused_forever": "Remote help is paused until you turn it back on, so nothing ran.",
    "resumed": "Remote help is back on.",
    "paused_now": "Remote help is paused until {until}.",
    "paused_now_forever": "Remote help is paused until you turn it back on.",
    "restart_busy": "A game or video call looks active, so the restart was put off.",
    "only_admin": "Only {admin} can approve that one.",
    "only_admin_deny": "Only {admin} can deny that one.",
    "unknown_action": "That is not something this helper can do.",
    "bad_args": "The request was not complete: {why}",
    "no_request": "No request with that number.",
    "not_pending": "That request is not waiting for an answer.",
    "need_root": "That needs administrator rights.",
    "notice_failed": "Hearth could not send the approval notice for request {id}.",
    "notice_logged": "The message is in the action log.",
    "doctor_running": "Hearth is running on {device}.",
    "doctor_paused": "Hearth is paused until {until}.",
    "doctor_not_paused": "Hearth is not paused.",
    "doctor_relay_config": "Hearth could not read the notification relay configuration.",
    "doctor_relay_adapter": "Hearth cannot use the configured notification relay because its adapter is missing.",
    "doctor_relay_url": "The notification relay needs HTTPS, or HTTP on localhost or 127.0.0.1.",
    "doctor_token_missing": "The notification relay token is missing or empty.",
    "doctor_relay_ok": "The notification relay is configured.",
    "doctor_hook_invalid": "The notify_command setting needs an absolute program path and string arguments in a root-controlled configuration.",
    "doctor_hook_unsafe": "The notify_command executable and its parent directories must be root-owned and must disallow group or world writes.",
    "doctor_hook_unusable": "The notify_command program is missing or is not an executable regular file.",
    "doctor_poll_none": "The approval check has not run yet.",
    "doctor_poll_ok": "The approval check ran {age} ago.",
    "doctor_poll_stale": "The approval check last ran {age} ago, so the timer may have stopped.",
    "doctor_poll_error": "The last approval check could not reach the notification relay ({age} ago).",
    "doctor_heartbeat_none": "No daily heartbeat has been sent yet.",
    "doctor_heartbeat_ok": "The last daily heartbeat went out {age} ago.",
    "doctor_heartbeat_stale": "The last daily heartbeat was {age} ago.",
    "doctor_pending": "{count} request(s) are waiting for approval.",
    "doctor_group_missing": "The hearth group does not exist, so nobody can use the socket.",
    "doctor_group_ok": "The hearth group exists.",
    "heartbeat_title": "{device}: Hearth is running",
    "heartbeat_body": "{pending} request(s) are waiting.",
    "heartbeat_poll": "The last approval check ran {poll_age} ago.",
    "unreachable_title": "{device}: the notification relay did not answer",
    "unreachable_body": "Approval requests on {device} have waited {minutes} minutes because the notification relay did not answer.",
    "recovered_title": "{device}: the notification relay is reachable again",
    "recovered_body": "The approval check on {device} reached the notification relay again.",
}

DEFAULT_ADMIN_NAME = "the administrator"


def admin_name(*sources, start=False):
    name = DEFAULT_ADMIN_NAME
    for source in sources:
        if not isinstance(source, dict):
            continue
        value = source.get("admin_name")
        if isinstance(value, str):
            cleaned = " ".join(value.split())
            if cleaned:
                name = cleaned
                break
    if start:
        return name[:1].upper() + name[1:]
    return name
