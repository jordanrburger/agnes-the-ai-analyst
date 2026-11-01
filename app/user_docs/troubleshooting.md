---
title: Troubleshooting and getting help
summary: Fixes for the most common problems (missing data, wrong-looking answers, expired tokens, sync issues) and how to report a problem.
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
   of what the metric means. Open [Definitions](/semantic-layer) to see your
   organization's official metrics and glossary terms. Then ask {{ brand }}
   which definition it used, for example "Which metric definition and which
   tables did you use for that?"
2. **Ask to see the working.** Ask for the SQL it ran and check the filters,
   the date range and any joins. Fixes are often as simple as "Only count
   paid orders" or "Use the order date, not the ship date."
3. **Check the data is fresh.** If the numbers look out of date, see
   [Data looks stale](#data-looks-stale-or-the-cli-won-t-sync) below.
4. **Flag it.** Where you see thumbs up/down under an answer in chat, click
   the thumbs-down (**Bad answer**) and add a short comment. From the CLI you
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

## The CLI says my token expired or I'm not logged in

CLI login tokens last 90 days. When one expires:

```bash
agnes auth login        # sign in again in your browser
agnes auth status       # check who you are and when the token expires
```

You can also repeat step 1 of **Set up your tools** on [Home](/home#cli). In a
Claude Code workspace, {{ brand }} warns you at the start of a session when
your token is about to expire.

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

## Reporting a problem

If your instance has issue reports turned on, you'll find **Report a
problem** in the **Help** menu (the **?** button beside your account, or press
`?`). It opens a short form:

- **Title:** one line saying what's wrong.
- **What happened:** what you were doing, what you expected and what
  happened instead.
- **Include a screenshot of this page:** turned on by default. Turn it off if
  the page shows something you don't want to share. If your administrators
  post new reports to a Google Chat channel, everyone in that channel can open
  the screenshot from the post, through a link that works without signing in
  for 30 days.

{{ brand }} automatically attaches where you were (the page, and the chat if
you were in one), the version you're on and any recent errors, so you don't
have to describe them. On some instances the button opens your organization's
own reporting form instead, and it collects the same details.

To follow up, open [My reports](/me/issues). It shows each report's status,
any replies and the full comment thread, where you can add more details and attach up to five
files to a comment: browse for them, drop them anywhere on the comment box
(the text you are writing included), or paste a screenshot.
Click any picture in a report (its screenshot, an attached image or one in a
reply) to see it at its full size, shrunk only as far as your screen needs;
press Esc, click outside it or use its close button to go back.
A comment can be formatted: the comment box's formatting toolbar offers bold,
italic, code, links, headings, lists, quotes and code blocks; Cmd/Ctrl+B and I
work too, as does Markdown you type (`**bold**`, `- ` for a list). Text you paste is
read as Markdown, so a pasted list, table or code block keeps its shape; paste
a log inside a code block to keep it exactly as copied. A web address is sent
as you typed it. Quotes, lists and emphasis nested more than 32 levels deep
are flattened into the 32nd level. When more than 4,096 emphasis,
strikethrough or link markers run together with no blank line between them
(code blocks included), the whole comment shows those markers as plain
characters. A comment that still cannot be displayed with formatting is shown
as plain text, marked "Shown without formatting". The box shows the formatting
as you write, and Cmd/Ctrl+Enter sends the comment. A comment
holds up to 8,000 characters; the counter under the box shows how many are
used, and a longer comment cannot be sent.
While a report is open and the page is in front, it checks for new replies
every 10 seconds, so you need not reload, and a comment you are still writing
stays put. Each file can be up to 50 MB. A file over 3.5 MB reaches support as a
download link instead of an attachment: the link works for 30 days and needs
no sign-in, so anyone who has it can download the file in that time. An
instance with no public https address set takes files up to 3.5 MB only.
Files support attaches to a reply appear in the thread with it. A file that
has not arrived yet shows its name with "On its way" and turns into the file
once it lands. One that could not be brought over, such as one larger than
50 MB, shows its name with "Not available". {{ brand }} keeps trying a file
that fails to arrive, and stops trying one that has kept failing for about
two days, which then shows "Not available" too. If you need that file, ask
support to attach it to a new reply.
When support replies, you also get a notification in your [Inbox](/inbox) that
opens the report.
If your instance sends reports to a support team, you also get one when that
team resolves your report, waits for your answer or closes it to replies. A
reply that comes with one of those changes is one notification, named after
the change, and reopening a report sends none. A report an admin of
{{ brand }} resolves without a support team sends no notification.
Once support closes a report for good, the report is marked **Replies
closed** and takes no more comments: report a new problem instead, with
**Report a new problem** on that report or the **Report a problem** button.
If your admin has turned on follow-up tickets, you can still reply instead:
your reply opens a follow-up ticket for the same report, and the report shows
the ticket it follows next to its number.

If your team answers reports, your admin may have set {{ brand }} to send
some reports to your team instead of a support team. Then My reports has a
second tab, **Assigned to my teams**, listing the reports your team has. Open
one to reply to the person who reported it, resolve it, or reassign it to
another team with a short reason. Only your team and admins see who had a
report, why it moved, and who resolved or reopened it; the reporter does
not. A report someone else changed while you had it open asks you to reload
it before you reassign or resolve it. A report already sent to a
support team cannot be moved here: ask support to send it back. If your admin
has turned on withdrawing reports from support, the coordinators also see and
can reply to the reports support has, and can take one back by reassigning it
to a team: support's ticket is closed as withdrawn, nothing more is sent to it, and the
report shows whether support had already declined or resolved it. A report
taken back from support, or one support declined, is not sent to support
again unless your admin has also turned on sending reports to support again:
then reassigning it to the support tracker sends it to support again, support
reopens its ticket or opens a new one, and the report follows it. You get an
item in your [Inbox](/inbox) when a report is assigned to your team.

If your admin has turned on people on reports, you can bring colleagues into a
report: open it, and under **Participants** add someone who uses {{ brand }} by
their email (up to 20 per report). The reporter, the team that answers the
report and admins can add people. Someone you add sees the report as you do,
with its comments, the page it came from and its screenshot, can reply on it,
and gets the same notifications you get when support replies or changes it.
Their reports are on the **Shared with me** tab of My reports. They don't see
who the report was passed between, and they can't resolve or reassign it.
Anyone on a report can leave it, and the reporter, the team and admins can
remove someone. When a support team has the report, the people you add are
added to its ticket too and their replies go there under their own name;
someone the support team adds on their side joins the report here when they
use {{ brand }}. From the command line: `agnes issue shared` and
`agnes issue participants add <report> <email>`.

If your admin has also turned on duplicates, the team that answers a report
(or an admin) can mark it a duplicate of another report about the same
problem: open it, and under **Mark as duplicate** give the other report's
number and a short reason. The duplicate is resolved and reads "Tracked in #N"
with a button to open the other report, and it takes no more replies. Its
reporter and the people on it join the other report, up to its 20 people; the
answer says who was left out. If a support team had the duplicate, its ticket
is closed as withdrawn. The reporter does not see the reason. From the command
line: `agnes issue duplicate <report> --of <other report> --reason "..." --version <N>`,
with the version from `agnes issue show <report> --json`.

In a chat, you can also ask {{ brand }} to report the problem for you. A
screenshot or file you added to that conversation, or a chart it made there,
can go with the report or a comment on it: say which one.

From the CLI:

```bash
agnes issue report "Revenue dashboard shows zero for June" \
    --body "Opened it this morning; May looks fine."
agnes issue list        # your reports
agnes issue show 42     # one report and its replies
```

Add `--attach-doctor` to include a summary of your CLI setup. This helps with
problems that only happen on your computer. It never includes your token.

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

- Search this documentation from the terminal with `agnes docs list <term>`
  (a search can be up to 2,000 characters long), or just ask {{ brand }}
  "How do I…?". It reads these same pages.
- Check [What's new](/whats-new) if something works differently than you
  remember. It lists what changed in the version your instance runs.
