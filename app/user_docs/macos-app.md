---
title: The {{ brand }} app for macOS
summary: Download the native Mac app from this instance, install it, and open it the first time.
section: Using Agnes in your tools
order: 25
requires: desktop_app_download
---

The {{ brand }} app for macOS is a native window for your Mac: chat with your
agents, browse your Library and your agents, and open the rest of {{ brand }}
in your browser. It does not sign in on its own. It works through the `agnes` command-line tool (the CLI), so it sees
exactly what your CLI login can see.

The app comes from this instance, built from the same release the server runs.
It runs on Apple Silicon and Intel Macs with macOS 14 or later.

## Before you start: the CLI

Install the CLI and sign in first, as described in
[The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code). Then
check that it works:

```bash
agnes whoami --json
```

If that prints your account, the app will find it.

## Downloading the app

Open [How it works](/how-it-works#cli), choose the **Terminal & data agent**
tab, and use **Download the macOS app** in the **macOS app** block. The block
also shows the version, the size and the file's SHA-256 checksum.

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

## Updating

Download the app again after your instance is upgraded. The version on
How it works is always the one this server ships.
