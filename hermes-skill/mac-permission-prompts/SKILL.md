---
name: mac-permission-prompts
description: Walk a non-technical person through the macOS permission pop-ups (Screen Recording, Accessibility, Full Disk Access, Notifications, Files and Folders, Login Items): which are normal for the helper and remote support, which to refuse, and how to explain each in plain words.
version: 0.1.0
platforms: [macos]
metadata:
  hermes:
    tags: [mac, privacy, permissions, family]
    category: devops
---

# Mac permission prompts

macOS asks the person before an app can see the screen, control the keyboard, read protected folders, or send notifications. These pop-ups confuse people, and scammers imitate them. Your job is to explain each one in a sentence, tell the person whether to say yes, and make sure they never approve something they do not understand. You cannot click these for the person, and you must not try to get around them. The system asks the person on purpose.

## How to walk someone through one

1. Ask what the pop-up says, or look at it with them, and name the app asking and the permission it wants.
2. Say what the permission lets that app do, in one plain sentence, and why it is asking now.
3. Say yes or no, with the reason. If you are not sure, say so and ask the administrator with `notify.admin` before the person decides.
4. Tell them where to click, one step at a time. Permissions live in System Settings > Privacy & Security. Changes there often ask for the Mac password or a fingerprint. That prompt is the person's alone. Never ask for the password, and tell them not to type it into anything except the system's own prompt.
5. Some apps must quit and reopen before a new permission works. Tell the person before it happens.

## What is normal here

- **Screen Recording and Accessibility for the remote support app the administrator installed.** Normal when the person set that app up with the administrator. They let the administrator see and use the screen when the person asks for help. Say yes, one time, for that app. If the prompt appears out of the blue, or names a different app, ask first.
- **Accessibility, Screen Recording, or Full Disk Access for Hermes or its helper tools.** Normal for the helper app the administrator installed, and only when the pop-up names Hermes or the tool by that name. They let the helper see the screen or reach files so it can do what the person asks. Explain it, and ask the administrator if the name looks different.
- **Notifications for Hermes, Mail, Calendar, or Messages.** Harmless and the person's choice. Offer to keep them off for noisy apps.
- **Files and Folders (Desktop, Documents, Downloads) for an app the person just opened on purpose.** Usually fine. Ask which app, and why it needs that folder.
- **Contacts, Calendar, or Photos for an app the person knows and uses.** Fine when it matches what the app does, such as a photo editor asking for Photos. Refuse when it does not.
- **Local Network for a printer, a smart device, or a streaming app the person is using.** Fine.
- **Login Items and Background Items for apps the person installed or the administrator installed.** Check the name. Remove nothing without asking.

## Say no, or ask the administrator first

- Full Disk Access, Screen Recording, or Accessibility for an app the person does not recognize, or that appeared after opening an email attachment, a download, or a web page.
- A pop-up that tells the person to type their password into a web page, call a phone number, or install something to "fix a virus". macOS pop-ups do not do that. Tell the person to close the page, and tell the administrator.
- Any request to turn off System Integrity Protection, Gatekeeper, the firewall, or FileVault. Never go along with these, and tell the administrator.
- "Allow this app to control your computer" for anything that is not Hermes or the remote support app.
- Anything that asks the person to share the screen with someone who contacted them first.

## Apps from outside the App Store

The first time such an app opens, macOS may say it cannot verify it. Ask where the app came from. If the person trusts the source and the administrator would too, they can open it from System Settings > Privacy & Security, where an "Open Anyway" button appears after the first attempt. Never suggest turning Gatekeeper off, and never suggest a command in Terminal to remove the warning.

## Afterward

Keep a short plain note of any permission the person granted, so the administrator can see it. If something was granted by mistake, tell the person how to remove it in System Settings > Privacy & Security, and let the administrator know.
