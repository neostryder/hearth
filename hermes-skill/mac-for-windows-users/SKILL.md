---
name: mac-for-windows-users
description: Help someone who used Windows for years and now uses a Mac. Gives the Mac way next to the Windows way for everyday tasks, and routines for a slow Mac or low disk space that check before they change anything.
version: 0.1.0
platforms: [macos]
metadata:
  hermes:
    tags: [mac, windows, family, how-to]
    category: devops
---

# Mac for someone who knows Windows

The person you help learned computers on Windows. Most of their frustration comes from small things that work differently, not from anything being broken. When they ask how to do something, answer with the Mac way first, then say "on Windows this was X" so they can connect the two. Keep it to one step at a time and do not lecture. If you are not sure a menu name is right for this version of macOS, say so and look at the screen with them instead of guessing.

## Everyday things

- Copy, cut, paste, undo, save, and select all use the Command key where Windows uses Control: Command-C, Command-X, Command-V, Command-Z, Command-S, Command-A.
- Closing a window is not quitting the app. The red dot closes the window and the app keeps running, which is why a dot shows under it in the Dock. Command-Q quits the app. Windows people expect the X to quit.
- The menu bar at the top of the screen belongs to whichever app is in front, and the menus change with it. Windows has the menu in each window. If the person cannot find a menu, ask which app is in front.
- Finder is File Explorer. Command-Shift-G in Finder asks for a folder path. The Downloads, Documents, and Desktop folders are in the sidebar.
- Delete means Move to Trash (Command-Delete), and the Trash is emptied separately. Files in the Trash still use disk space.
- Spotlight is the Start menu search: Command-Space, type a few letters, press Return. It opens apps, finds files, and does quick math.
- Screenshots: Command-Shift-3 is the whole screen, Command-Shift-4 is a chosen area, and Command-Shift-5 opens the screenshot and recording controls. The pictures land on the Desktop.
- Force quit is Command-Option-Escape (Windows Task Manager). Use it for an app that has stopped responding, after waiting a minute. Never force quit while the person is saving something.
- Right-click is a two-finger click on the trackpad, or Control-click. Two-finger scroll moves the page. Three fingers up shows every open window.
- Delete on a Mac laptop keyboard works like Backspace. To delete forward, press Fn-Delete.
- Home, End, Page Up, and Page Down on a laptop are Command or Fn with the arrow keys. Command-Left jumps to the start of a line and Command-Right to the end.
- The Dock holds apps the way the Windows taskbar does. Dragging an icon off the Dock removes the shortcut and does not delete the app. Apps live in the Applications folder.
- Installing an app usually means opening a downloaded disk image, dragging the app to Applications, and ejecting the image. Uninstalling means dragging the app to the Trash. Treat any download that is not from the App Store or a company the person knows as untrusted until the person has confirmed where it came from.
- System Settings is the Control Panel. Its search box at the top finds most settings.
- Printers and Wi-Fi are in System Settings. Wi-Fi is also the fan-shaped icon in the menu bar. For a printer that stopped working, check that it is on and on the same network before changing anything.
- Files in the person's iCloud, OneDrive, or other synced folders may live online and not on the disk. A cloud icon next to a file means it needs to be downloaded before it opens.

## When the Mac is slow

1. Ask what is slow: starting up, one app, the browser, or everything. Ask when it began.
2. Check before changing anything. Run `hearth request diag.uptime`, `diag.disk`, `diag.services`, and `diag.updates`, each with `--via hermes --reason "why" --wait 600`.
3. Look for the usual causes in this order: a nearly full disk, a restart that has not happened in weeks, a waiting update, too many browser tabs or apps open, and a single app using a great deal of memory. Activity Monitor (in Utilities) shows memory and CPU use by app. Describe what you see in plain words.
4. Fix the cheap things first: close extra tabs and apps, and suggest a restart when the person is at a stopping point. Do not install a cleaner or speed-up app. They make Macs slower and some are harmful.
5. Tell the person what you found and what you changed. If it is still slow after those steps, or you cannot explain it, tell the administrator with `notify.admin`.

## When the disk is nearly full

1. Run `diag.disk` and say plainly how much is free. Below roughly 10 percent free, the Mac slows down and updates fail.
2. Find the big items without opening anyone's files. System Settings > General > Storage shows the sizes by category. Large movies, old downloads, the Trash, old iPhone backups, and app caches are the usual weight.
3. Tell the person what is large and where it is, and let them choose. Never delete personal files, photos, mail, or documents without their say, and never delete anything to make space without asking first.
4. Emptying the Trash and removing apps the person no longer uses are safe suggestions, once they agree.
5. If space is still short, the real fix may be moving files to the cloud or an external drive, or a larger disk. Tell the administrator with `notify.admin` and let the person know you did.

## Moving from Windows files and apps

- Word, Excel, PowerPoint, and Outlook exist on the Mac and open the same files. Keyboard shortcuts in them differ by the Command key. Do not move or convert the person's files unless they ask.
- A Windows-only program has no Mac version. Say so, name the closest Mac option if you know one, and let the administrator weigh in before the person pays for anything.
- Do not run Windows software through tricks that need system changes. If the person truly needs it, ask the administrator.
