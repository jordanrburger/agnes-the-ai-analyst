---
title: The {{ brand }} app for macOS
summary: Download the native Mac app from this instance, install it, and open it the first time.
section: Using {{ brand }} in your tools
order: 25
requires: desktop_app_download
---

The {{ brand }} app for macOS is a native window for your Mac: chat with your
agents, browse your Library and your agents, read artifacts, and open the rest
of {{ brand }} in your browser. It carries its own copy of the `agnes` command-line tool (the
CLI) and works through it, so it sees exactly what that CLI's login can see.
There is nothing else to install.

The app comes from this instance, built from the same release the server runs.
It runs on Apple Silicon and Intel Macs with macOS 14 or later. There is one
download for each kind of Mac, plus a light version for people who already have
the CLI.

## The CLI inside the app

The Apple Silicon and Intel downloads each bundle the CLI for that kind of Mac
and use that copy unless you point the app at another one in its Settings. The
light version bundles no CLI: it uses the one you chose in Settings or, failing
that, one it finds on your computer. The bundled CLI is not added to your terminal's search path: to use `agnes` in a terminal,
install the CLI as described in
[The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code).

The app's built-in CLI runs only the commands the app itself needs: signing in,
your servers, your library, chats, agents, artifacts, channels and the inbox. Other commands,
such as `agnes query` and `agnes pull`, answer that they are not part of the
app's built-in CLI. To use them, install the full CLI from **Set up your tools** on the
**Home** page of your {{ brand }} server.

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

## Reading artifacts

**Artifacts** opens a home in the app. **Continue reading** shows what you
opened last, with a dot on the ones someone else changed since. **Spaces**
shows your Spaces, and **All Spaces** lists every Space you can open, with a
search by name. Below them are your artifacts as cards with a preview image,
or as a list. Choose what to show (**All I can see**, **My work**, **Sent to
me**, **Watching**), search, sort and filter as on the web, and use **Load
more** for older ones. While the page stays open it updates itself about
once a minute.

An artifact opens in the app, not in your browser. **Back** and **Forward**
move between what you opened, the **Pages** menu switches between an
artifact's pages, and a Space opens to its own index. When a newer version is
published, the app says so and offers to reload. A link to another artifact
on the same server opens in the app too; any other link opens in your
browser. The share menu copies the link, opens the artifact in your browser,
or shows **Details**: its versions, its comments, **Watch** or **Stop
watching**, and a text view.

**Comments** opens a panel beside the artifact with its comments, by status.
You can reply, add a comment on the document and, when you are allowed to,
mark a comment addressed, dismiss it or reopen it.

To comment on a passage, select the text and choose **Comment on selection**
in the toolbar or in the right-click menu. The panel opens with the quoted
passage above the comment box; **Comment on the whole document instead**
removes it. While the panel is open, passages with open comments are
highlighted in the artifact, and clicking one opens its comment. **Show in
text** on a passage comment, including an addressed or dismissed one, scrolls
to it, or says why it cannot: the passage changed, is not on screen, or
appears more than once.

## Several servers

The app can be signed in to more than one {{ brand }} server and shows one
at a time. The server menu, opened from the server's name in the app, lists
each server you are signed in to with your email, marks the one on screen
and, with more than one, how many items need you on each.

- **Switch servers** by choosing another one in the menu. The app reloads
  every page for that server; the others stay signed in.
- **Add a server** with **Add server…**: enter its address, finish signing in
  in your browser, and the app switches to it. The servers you already use
  stay signed in.
- A server whose sign-in expired offers **Sign in again**.
- **Sign out of** signs out of the server on screen only.

Each server is one profile of the CLI, so a terminal using the same CLI sees
the same servers.

## Downloading the app

Open **Set up your tools** on [Home](/home#cli), choose the
**Terminal & data agent** tab, and use the download buttons in the **macOS app** block. The block also
shows the file sizes and each file's SHA-256 checksum.

Choose the download for your Mac:

- **Apple Silicon (M1 and later)** for a Mac whose **About This Mac** (Apple
  menu) lists a **Chip** such as Apple M2.
- **Intel** for a Mac whose **About This Mac** lists a **Processor** such as
  Intel Core.

In Chrome, Edge and other browsers that can tell, the block puts the right
button first and keeps the other one beside it. Safari and Firefox cannot tell,
so both buttons stay equal; use the list above.

If you already have the CLI installed, the **light version** link below the
buttons is much smaller. It contains no CLI and uses yours.

From a terminal you can download it instead:

```bash
agnes desktop download
```

The CLI picks the download for your Mac, checks the file against the checksum
the instance published before it saves it, and a failed download leaves any
earlier copy untouched. Use `--lite` for the light version, `--to <folder>` to
save it somewhere else, `--arch arm64` or `--arch x86_64` to download for
another Mac, and `--json` for a machine-readable report. Against an instance
older than the light version, `--lite` says it cannot be honored and downloads
the app that instance publishes.

If the block is missing from **Set up your tools**, or the command says this instance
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

If the app says it is for the other kind of Mac, you downloaded the wrong
version: download the other one. If it says to open the app without Rosetta,
you have the Apple Silicon version on an Apple Silicon Mac that started it
under Rosetta: in Finder select the app, choose **File → Get Info** and clear
**Open using Rosetta**.

## Open in the Agnes app

If the app is already installed, the **macOS app** block on Home has an
**Open in the Agnes app** link. It opens the app and proposes signing in to
that instance. The app always asks you to confirm first, and it names what
would change: when the CLI is already signed in to a different instance, the
confirmation shows the CLI profile, the current account and both instances,
and warns that terminal commands using that profile switch too. If you cancel
or the sign-in fails, your earlier sign-in stays as it was. The link carries no
password, code or token.

## Updating

Download the app again after your instance is upgraded. The version on
Home is always the one this server ships. The CLI inside the app
updates only this way, so the app never changes its own CLI.
