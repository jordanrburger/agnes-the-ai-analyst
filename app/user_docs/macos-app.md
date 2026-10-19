---
title: The {{ brand }} app for macOS
summary: Download the native Mac app from this instance, install it, and open it the first time.
section: Using Agnes in your tools
order: 25
requires: desktop_app_download
---

The {{ brand }} app for macOS is a native window for your Mac: chat with your
agents, browse your Library and your agents, and open the rest of {{ brand }}
in your browser. It carries its own copy of the `agnes` command-line tool (the
CLI) and works through it, so it sees exactly what that CLI's login can see.
There is nothing else to install.

The app comes from this instance, built from the same release the server runs.
It runs on Apple Silicon and Intel Macs with macOS 14 or later.

## The CLI inside the app

The app bundles the CLI for both Apple Silicon and Intel Macs and uses that
copy unless you point it at another one in the app's Settings. The bundled
CLI is not added to your terminal's search path: to use `agnes` in a terminal,
install the CLI as described in
[The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code).

## First sign-in

1. Open the app.
2. Choose **Sign in…**. If the CLI does not know your instance yet, the app
   first asks for its address, such as `agnes.example.com`.
3. Finish signing in in your browser. The app is ready as soon as you do.

The sign-in is the CLI's: the app never sees your password or your token, and
the CLI keeps its sign-in in its own configuration folder, the same one a CLI
installed in your terminal uses, so signing in on one side signs in the other.

## Your sign-in in the app

The app uses the CLI's sign-in, and its account menu says which state it is in:

- **Signed out.** The app shows **Sign in to Agnes**, and the account menu
  offers **Sign in…**. Both open your browser, the same as `agnes auth login`.
  Signing in from a terminal works too: the app notices on its own the next
  time it checks, when you switch back to it or within a minute.
- **Can't reach** your server. The server did not answer, or answered with an
  error. You are still signed in, and as long as the CLI still points at the
  same account, what was already loaded stays on screen.
  The app tries again on its own after 5, 15 and 30 seconds, then every minute
  while its window is open; **Try again** checks right away.
- **Access rejected.** The server refused your credential and the app shows
  its reason. **Sign in…** can fix a wrong or outdated credential, but not a
  deactivated account: ask your administrator.
- **Agnes CLI unavailable.** The app could not run the CLI or understand its
  answer. If it says the CLI inside the app is missing or damaged, download
  the app again. If you chose your own CLI in the app's Settings, check that
  path, or clear it to use the bundled CLI. When the CLI runs but its stored
  sign-in is damaged, **Sign in…** replaces it.

## Downloading the app

Open [How it works](/how-it-works#cli), choose the **Terminal & data agent**
tab, and use **Download the macOS app** in the **macOS app** block. The block
also shows the version, the size and the file's SHA-256 checksum. The download
is large because it contains the CLI and its Python runtime for both kinds of
Mac.

From a terminal you can download it instead:

```bash
agnes desktop download
```

The CLI checks the file against the checksum the instance published before it
saves it, and a failed download leaves any earlier copy untouched. Use
`--to <folder>` to save it somewhere else, and `--json` for a machine-readable
report.

If the block is missing from How it works, or the command says this instance
has no app to download, your administrator has not turned the download on, or
this server's release was built without the app (a local build, or one whose
macOS build failed). Ask them.

## Installing and opening it

1. Unzip the download and move **Agnes.app** to your Applications folder.
2. Open the app once.
3. If macOS blocks it because Apple cannot verify it, open
   **System Settings → Privacy & Security**, find the message about the app,
   choose **Open Anyway** and confirm with your password or Touch ID. The
   button is there for about an hour after you tried to open the app.

From then on the app opens normally.

This preview is not Developer ID signed or notarized by Apple, which is why
macOS asks. Your organization's device policy may prevent it from opening at
all; if no approval is available to you, contact your IT team. If macOS says
the app is damaged, delete it and download it again rather than trying to
work around the warning.

## Open in the Agnes app

If the app is already installed, the **macOS app** block on How it works has an
**Open in the Agnes app** link. It opens the app and proposes signing in to
that instance. The app always asks you to confirm first, and it names what
would change: when the CLI is already signed in to a different instance, the
confirmation shows the CLI profile, the current account and both instances,
and warns that terminal commands using that profile switch too. If you cancel
or the sign-in fails, your earlier sign-in stays as it was. The link carries no
password, code or token.

## Updating

Download the app again after your instance is upgraded. The version on
How it works is always the one this server ships. The CLI inside the app
updates only this way, so the app never changes its own CLI.
