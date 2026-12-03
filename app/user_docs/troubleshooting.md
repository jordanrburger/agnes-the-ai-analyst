---
title: Troubleshooting and getting help
summary: Fixes for the most common problems (missing data, wrong-looking answers, expired tokens, sync issues) and how to get help.
section: Help and privacy
order: 20
---

Most problems in {{ brand }} come down to access, freshness or a definition.
Start with the question that matches what you're seeing.

## I can't find a table, data package or skill

{{ brand }} only shows you what your groups have been given access to. If
something is missing, it's usually for one of these reasons:

1. **It's available, but you haven't added it yet.** Open the
   [Library](/library) and search for it. Open **Filter**, choose **Agents use it** and
   then **Not added** to see things you could add, and use the row's **Add**
   button to add it to your stack.
2. **You don't have access yet.** Open your [Settings](/settings/access) (also in
   the account menu). **Groups** lists the groups you belong to, and
   **Effective access** shows what those groups give you and which group gives
   each item. If the thing you need isn't there, ask an admin to grant it to a
   group you're in.
3. **You were just given access, but it hasn't shown up.** In the web app,
   reload the page. In the CLI, run `agnes pull`. If your instance signs you
   in with Google, {{ brand }} picks up group changes made in Google on its
   own within about 15 minutes of your next request; run
   `agnes auth refresh-groups` first if you can't wait.

**Tip:** when you ask an admin for access, give them the exact table or
package name and what you need it for. That makes it much quicker for them to
choose the right group.

## An answer looks wrong

1. **Check the definition.** Many "wrong" numbers come from a different idea
   of what the metric means. Open [Semantic layer](/semantic-layer) to see your
   organization's official metrics and glossary terms. Then ask {{ brand }}
   which definition it used, for example "Which metric definition and which
   tables did you use for that?"
2. **Ask to see the working.** Ask for the SQL it ran and check the filters,
   the date range and any joins. Fixes are often as simple as "Only count
   paid orders" or "Use the order date, not the ship date."
3. **Check the data is fresh.** If the numbers look out of date, see
   [Data looks stale](#data-looks-stale-or-the-cli-won-t-sync) below.
4. **Flag it.** In chat, react to the answer with 👎 (hover the message or
   right-click it), and add a short comment if a **What was wrong?** card opens. From the CLI you
   can flag an answer with:

   ```bash
   agnes semantic-model feedback submit "What was MRR in June?" \
       --metric revenue/mrr --comment "Includes refunded accounts"
   ```

   Both reach your admins, so a fix to the definition helps everyone. If it
   matters now, also tell your admin directly.

More on how definitions work:
[Metrics, definitions and the glossary](/documentation/metrics-and-definitions).
For better questions in the first place, see
[Asking good questions](/documentation/asking-good-questions).

## I can't find the chat

Chat is turned on per group. If you don't see chat, or opening it sends you
back to the start page, your groups haven't been given chat access. Ask an
admin. Until then you can still browse the [Library](/library), and on most
instances you can
[connect your own AI tool](/documentation/connect-your-tools).

## A graph command or tool says the knowledge graph is switched off

If a graph command or MCP tool reports `graph_disabled`, the knowledge graph
is switched off for your instance. The error's hint names `graph.enabled`;
ask an administrator to enable that setting if your organization wants to
use the knowledge graph. Signing in again or changing your groups won't
enable it. Graph tools are not offered to connected AI tools while it is off.

## The CLI says my token expired, was revoked, or I'm not logged in

CLI login tokens last 90 days. When one expires, or the CLI says your token
was revoked, your session was revoked, your credential is invalid, or the server does not recognize your token, sign
in again:

```bash
agnes auth login        # sign in again in your browser
agnes auth status       # check who you are and when the token expires
```

You can also repeat step 1 of **Set up your tools** on [Home](/home#cli). In a
Claude Code workspace, {{ brand }} warns you at the start of a session when
your token is about to expire.

If the CLI says your account is deactivated, contact an administrator. If it
refuses the credential type, use a personal access token for the CLI. For an
inactive MCP connection, reconnect from your MCP client.

If your personal access token expires during `agnes init`, the CLI points you
to `/setup` on your instance. The setup guide directs you to **Set up your tools**
on [Home](/home#cli) to get a fresh token.

Your tokens are listed under **Personal access tokens** on your
[Settings](/settings/api), where you can create new ones and revoke old
ones. Revoking a token also ends the tokens the command line created with it,
even though the list still shows them: the token `agnes init --as-admin`
saved, which replaces the one `agnes init` signed in with, and the telemetry
token from `agnes telemetry enable`. So while you use an
`agnes init --as-admin` workspace, keep the token `agnes init` signed in with.
After revoking it, run `agnes auth login`, then `agnes init --as-admin` and
`agnes telemetry enable` again.

If the sign-in page in your browser says the sign-in came from an older Agnes
CLI, press Ctrl-C in the terminal, run `agnes self-upgrade`, then
`agnes auth login` again. If the request came from the Agnes app, update the app.

## The CLI is broken or out of date

Run:

```bash
agnes update
```

This is the standard repair command. It upgrades the CLI, restores the
workspace files, hooks and plugins, uploads anything that didn't get sent,
and downloads fresh data. It's safe to run as often as you like. A newly
installed CLI version takes effect the next time you run `agnes` or start a
Claude Code session.

If `agnes` isn't found at all, add `~/.local/bin` to your `PATH` or reinstall
it using **Set up your tools** on [Home](/home#cli).

On Windows a new CLI version can only be installed while nothing runs from the
installed one, and every open Claude session runs `agnes mcp` from it. When the
update has to wait, the status line says so, for example
`CLI 2026.44.0 -> 2026.45.0 (deferred: held by 2 open sessions)`. It is
retried at the next session start. To install it now, quit Claude, run
`agnes update` in a terminal and start Claude again. `agnes mcp` servers left
over from sessions that already closed are stopped by the update itself.

## The CLI is too old to upgrade itself

A CLI older than version 1.0.0 cannot recognise newer versions on the server,
so `agnes update` and `agnes self-upgrade` say it is up to date when it is
not. {{ brand }} refuses most requests from such a CLI. `agnes query`, for
example, fails with a message saying the CLI can no longer upgrade itself.
Some commands only report "426 Upgrade Required", and a few keep working,
so check `agnes --version` whenever a command fails unexpectedly.

Reinstall the CLI once. Your sign-in, settings and workspace stay as they
are. On macOS or Linux:

```bash
curl -fsSL {{ server_url }}/cli/install.sh | bash
```

On Windows, repeat the CLI step of **Set up your tools** on
[Home](/home#cli).

Then run `agnes --version`. If it still shows the old version, an older copy
installed with pip or pipx comes first on your `PATH`. Remove it with
`pipx uninstall agnes-the-ai-analyst` or `pip uninstall agnes-the-ai-analyst`
and check again. From then on the CLI upgrades itself.

## An update says "nothing installed"

The CLI upgrades itself with the tool that installed it: uv for a uv tool
install, pip for any other Python environment. When that tool is missing, the
update stops before it changes anything and says which tool it could not find.

- "uv was not found": install uv from [docs.astral.sh/uv](https://docs.astral.sh/uv/)
  or put it on your `PATH`, then run `agnes self-upgrade`.
- "has no pip": reinstall the CLI once, as in the section above.

## An update failed and agnes is gone

When an update can't be installed, the CLI checks that the version you had
still works. If the failed install removed it, the CLI reinstalls that
version and `agnes update` says so ("agnes was removed; rolled back to
..."). If even that fails, the message ends with the command that brings the
CLI back. On macOS or Linux:

```bash
curl -fsSL {{ server_url }}/cli/install.sh | bash
```

On an Intel Mac this also fixes updates that failed while building
`cryptography`: the installer now uses a version that ships ready-built for
Intel Macs instead of building it.

## On Windows, agnes works only inside the Claude desktop app

If `agnes` works in the Claude desktop app but a normal PowerShell window, or
Claude Code started from a terminal, says `uv trampoline failed to canonicalize
script path`, the CLI was installed from inside the desktop app. Windows keeps
everything such an app writes to AppData in a private folder that only the app
can see, so the `agnes` command fails everywhere else, and so does a
[session telemetry](/documentation/session-telemetry) helper that still runs
`agnes telemetry headers`.
`agnes diagnose`, run inside the desktop app, reports it as `cli-install`.

The CLI repairs this by itself: the next time a Claude Code session starts in
the desktop app, it moves itself to `.agnes\uv` in your user folder, and from
then on it works everywhere. A CLI older than this fix first upgrades itself at
one session start and moves itself at the next. To do it right away, run
`agnes self-upgrade` in a Claude Code session in the desktop app. Your sign-in,
settings and workspace stay as they are.

If `agnes diagnose` still reports `cli-install` after that, reinstall the CLI
from a normal PowerShell window. Close the Claude desktop app first, then run:

```powershell
$d = Join-Path $env:TEMP ("agnes-cli-" + [guid]::NewGuid()); New-Item -ItemType Directory $d | Out-Null
Push-Location $d; curl.exe -fsSL --max-redirs 0 -OJ {{ server_url }}/cli/download; Pop-Location
$env:UV_TOOL_DIR = "$env:USERPROFILE\.agnes\uv\tools"
$env:UV_TOOL_BIN_DIR = "$env:USERPROFILE\.local\bin"
$env:UV_PYTHON_INSTALL_DIR = "$env:USERPROFILE\.agnes\uv\python"
uv tool install --force (Get-ChildItem $d -Filter *.whl)[0].FullName
```

If PowerShell does not find `uv`, install it there first with
`winget install --id=astral-sh.uv`. Then run `agnes --version` in a new
PowerShell window and restart Claude Code. The CLI now lives in `.agnes\uv` in
your user folder and upgrades itself there.

## Data looks stale, or the CLI won't sync

- Run `agnes status` to see when your data last synced, then `agnes pull` to
  download fresh copies. `agnes pull` only downloads tables that have
  changed.
- Some tables are never copied to your computer (remote or server-only
  tables). `agnes query` runs those on the server automatically. Seeing no
  local copy for them is normal.
- `agnes diagnose` checks your setup and points out what's wrong.
- If the data is out of date for everyone, not just you, the problem is on
  the server side. Tell an admin which table is affected and when you expected
  it to update.

## A file I just added to SharePoint is not in {{ brand }} yet

Files from SharePoint arrive with a background sync, which can lag behind or
get stuck. You can bring one folder up to date yourself: open its collection
in the [Library](/library), search for the folder's path, check **Files up to
date as of**, and click **Reindex folder**. The steps are in
[Bringing a SharePoint folder up to date](/documentation/finding-data#bringing-a-sharepoint-folder-up-to-date).
If the date stays old for every folder, tell an admin: the background sync
itself has stopped.

When your instance uses the Document read model, a reindexed file stays hidden
until its permission check has run, usually a few minutes after the reindex.
If the reindex answers that the folder does not exist although you can see a
file in it, you can open that file but not the folder: ask someone who can
open the folder in SharePoint to reindex it.

## I was just added to a group but still can't see its SharePoint files

When your instance uses the Document read model, the SharePoint files you can
find follow your groups in Microsoft Entra ID, and {{ brand }} reads those
groups again on a schedule. After you are added to or removed from a group,
open [Settings › Access](/settings/access) and click **Refresh my access** in the
**SharePoint documents** section, or run `agnes auth sharepoint-refresh`.
Your files follow your groups within a minute. You can refresh once a minute.
The section is there only when you sign in with your Microsoft account. If the
files are still missing after a refresh, check in SharePoint that the group
really gives access to them, then tell an admin.

## The CLI says the server is upgrading

{{ brand }} is restarting, usually for an upgrade, and is back within a minute
or two. When the server says it is upgrading, commands that only read wait
for it on their own, for up to two minutes. Everything else reports the
problem straight away: a command that submits or changes something cannot
tell whether it went through, so check before you run it again; file and
data downloads stop and can simply be re-run; and your AI tool's {{ brand }}
connection returns the error so the tool can retry. If the message says the
server is "temporarily unavailable" rather than upgrading, nothing waits —
try again in a minute, and tell an admin if it persists.

## My AI tool can't connect

See the troubleshooting section of
[Connecting your AI tools](/documentation/connect-your-tools). The most common
fixes are restarting the tool after adding {{ brand }}, and waiting a few
seconds after signing in before you ask your first question.

## An agent's tool says the agent's own credential was rejected

The agent holds its own credential for that connection, and the service
refused it. The agent uses that credential instead of the usual sign-in, so
reconnecting a sign-in does not help. The agent's owner removes the agent's
credential with the command in the message (`agnes agent credential remove
<agent> --mcp-source <source id>`); the agent then uses the connection's usual
sign-in again. On a connection that does not sign in with OAuth, the owner can
instead set a new credential for the agent with `agnes agent credential set
<agent> --mcp-source <source id>`.

If the agent was shared with you, the message says the credential the agent
uses was rejected: ask the agent's owner to check it.

## A dialog asks "Discard unsaved changes?"

You typed something into a dialog or a side panel and then pressed Escape, clicked
beside it or used its close button. Choose **Keep editing** to go back to what you
typed, or **Discard** to close it without saving. Cancel and Save never ask. If you
close or reload the browser tab while such a dialog holds what you typed, the
browser asks the same question. Your admin turns this on for the whole instance.

## A message says {{ brand }} has been updated

{{ brand }} was upgraded while your browser tab was open, and the tab is still
running the previous version. Choose **Reload** to switch to the new one. Until
you do, parts of the page can misbehave, for example a message you send in a chat
can show twice. If a dialog still holds something you typed, the browser asks
before it reloads. Your admin turns this message on for the whole instance.

## Asking an admin

Some things only an admin can change, including access to data, chat,
connectors and group membership. To get a quick answer:

- Say exactly what you tried and what you saw, including the error message
  if there was one.
- Name the table, package, skill or page involved.
- For CLI problems, run `agnes doctor`. It writes a support file
  (`agnes-doctor-<timestamp>.md`) with passwords and tokens removed, which
  you can attach.
- The **Session & troubleshooting** section of your [Settings](/settings/api)
  shows account details an admin may ask for.

## Tips

- If your instance has issue reports turned on, see
  [Reporting a problem](/documentation/reporting-a-problem) to report a
  problem and follow it up.
- Search this documentation from the terminal with `agnes docs list <term>`
  (a search can be up to 2,000 characters long), or just ask {{ brand }}
  "How do I…?". It reads these same pages.
- Check [What's new](/whats-new) if something works differently than you
  remember. It lists what changed in the version your instance runs.
