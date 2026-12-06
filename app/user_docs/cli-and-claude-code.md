---
title: The {{ brand }} CLI and Claude Code
summary: Install the agnes command-line tool, work with your data from Claude Code, and keep your workspace up to date.
section: Using {{ brand }} in your tools
order: 20
---

The `agnes` command-line tool (the CLI) sets up a folder on your computer, a
*workspace*, where Claude Code can work with {{ brand }}. It copies the data
you have access to onto your computer so analysis runs quickly on real rows.
It also installs your skills and plugins and keeps everything up to date for
you.

Use the CLI if you do hands-on analysis in Claude Code or a terminal. If you
only want to ask questions from an assistant you already use, the
[connector](/documentation/connect-your-tools) is quicker to set up.

## Setting it up

The guided setup is in **Set up your tools** on [Home](/home#cli), under the
**Terminal & data agent** tab. It takes about five minutes:

1. **Log this computer in.** Click **Copy the command**, paste it into a
   terminal and press Enter. Run it from the folder where you want
   {{ brand }} to keep its files. The command saves a login token on your
   computer. It is copied straight to your clipboard and never shown on
   screen. The token lasts 90 days.
2. **Let Claude set everything up.** On most instances the step 1 command
   also starts Claude Code in that window. If it doesn't, type `claude`. Paste
   in the install script from step 2 and answer Claude's questions. The script installs the CLI, prepares your folder and
   downloads your data. It contains no password or token, so it's safe to copy
   again.
3. **Check it worked.** Type `/exit` to leave Claude, then run
   `agnes catalog`. If you see a list of your tables, you're set up.

Don't have Claude Code yet? The same tab has a walkthrough for installing it
first.

### Technical detail: manual install

On macOS or Linux you can install the CLI yourself:

```bash
curl -fsSL {{ server_url }}/cli/install.sh | bash
```

There is no one-line installer for Windows. Install `uv` first
(`winget install --id=astral-sh.uv`), then use step 2 of the guided setup.
If `agnes` isn't found in a new terminal, add `~/.local/bin` to your `PATH`.

On Windows the CLI and the Python it runs on are kept in `.agnes\uv` in your
user folder, not in AppData. Packaged Windows apps (MSIX, which includes apps
from the Microsoft Store), the Claude desktop app among them, keep everything
written to AppData from inside them in a private folder no other program can
see, so a CLI installed there works only inside that app. The guided setup
installs to `.agnes\uv` even when it runs inside the desktop app.
If you set up the CLI inside the Claude desktop app before this change and
`agnes` fails in a normal terminal, see
[Troubleshooting](/documentation/troubleshooting#on-windows-agnes-works-only-inside-the-claude-desktop-app).

To sign in and set up a workspace by hand:

```bash
agnes auth login --server {{ server_url }}    # opens your browser to sign in
agnes onboard --server-url {{ server_url }} --workspace .
```

`agnes onboard` does the whole setup in one go: it prepares the folder,
downloads your data, installs your marketplace plugins and checks everything
works. It's safe to run again if something was interrupted. On a machine with
no browser, use `agnes auth login --no-browser` to get a link you can open
somewhere else. The sign-in waits 180 seconds by default; if a first login on a
new device needs longer, add `--login-timeout 600` (30 to 3600 seconds) to
`agnes auth login` or `agnes onboard`.

`agnes auth login --password` signs in with your email and password in the
terminal instead. It saves a personal access token named after this machine
that expires in 30 days and appears under **Personal access tokens** in [API & CLI](/settings/api); `agnes auth logout` revokes it. Like the browser
sign-in's token it is stack-surface. For an admin, tables are read through
your own stack and artifacts follow their ordinary sharing, without the admin
override. For everyone, actions that need a full-surface token, such as
controlling spending or changing an agent's settings, refuse it: create a
full-surface token in [API & CLI](/settings/api) and load it with `agnes auth
import-token`. As after a browser sign-in, create further tokens on that page, not with `agnes auth token
create`. A wrong address, a wrong password and an account without a password
all fail with the same message; an account that signs in with Google, SSO or a
magic link has no password, so use `agnes auth login` without `--password`. If
an administrator set your password, it is refused until you choose your own:
sign in once with that password in the browser, set a new one on the page it
takes you to, then run the command again.

An admin who needs their admin access from the CLI for a short task, such as
exporting someone else's artifact, runs `agnes auth elevate`. It adds a token
with full access that lasts one hour (`--minutes` sets 5 to 1440), the CLI uses
it until it expires and then goes back to your normal sign-in on its own.
Unless your admin changed it, you approve each elevation in the browser: the
command opens a page that names the minutes, prints its link (`--no-browser`
only prints it), and waits until you press **Allow**. An agent can start the
command, but you decide on that page, so check what the agent is about to do
before you allow it. `agnes auth status` shows until when, and
`agnes auth elevate --drop` ends it early. Every elevation is recorded in the
audit log. A chat or agent sandbox and a Claude connector cannot elevate.

Admins choose this in the server settings under Sign-in: **Admin elevation from
the CLI** is Browser (the default), Self (the CLI sign-in is enough) or Off, and
**Longest admin elevation** caps the minutes. With Browser, `agnes init
--as-admin` no longer mints its 90-day full-access token: the workspace keeps
the analyst sign-in, and you elevate when a task needs it.

`agnes auth token revoke <id|prefix|name>` revokes one of your tokens; `agnes
auth token list` shows them. A name or prefix matches only tokens that are not
revoked yet. Every sign-in on one machine names its token the same way, so
when a name matches more than one token the command revokes nothing and lists
them with their ids: run it again with the id of the one to revoke. If every
token it matches is already revoked, it says so and exits with an error.

`agnes auth token setup-bundle list` shows your Cowork setup bundles that can
still be exchanged. Run `agnes auth token setup-bundle revoke <id>` with the
full ID from the list to block future exchanges and revoke the access token
included in that bundle. See [Keeping your access safe](/documentation/connect-your-tools#keeping-your-access-safe).

`agnes onboard` never prompts in the terminal when it runs without one or with
`--json`; `--yes` does the same in a terminal and takes the default answer to
every question. When a sign-in is needed, the browser flow still opens and waits
up to `--login-timeout`. With `--no-browser` and no sign-in at all, it prints the
link and waits for you to open it, also up to `--login-timeout`. If the saved
sign-in has been rejected by the server, onboarding removes it and signs you in
again the same way; with `--no-browser` it stops instead and the `auth` step is
reported as failed.
`agnes onboard --telemetry` also turns on session telemetry after sign-in.

Afterwards, restart Claude Code in the workspace folder. Your plugins, hooks
and tools only load in a new session.

You can also sign in with a personal access token instead of the browser.
Create one on [your settings](/settings/api): the page shows the token once,
together with the command to run:

```bash
agnes auth import-token --server {{ server_url }}
```

The command asks for the token and does not show it as you paste it, so it
never lands in your shell history.

## Everyday commands

| Command | What it does |
|---|---|
| `agnes catalog` | Lists the tables you can use, and how each one is queried |
| `agnes catalog --metrics` | Lists your organization's metric definitions |
| `agnes catalog --metrics --show revenue/mrr` | Shows one metric's official SQL and business rules |
| `agnes schema <table>` | Shows a table's columns and types |
| `agnes describe <table> -n 5` | Shows the columns plus five sample rows |
| `agnes query "SELECT …"` | Runs SQL and prints the result |
| `agnes search "<term>"` | Searches everything: documents, knowledge, company decisions, tables, metrics, glossary, plugins |
| `agnes pull` | Downloads fresh copies of your data |
| `agnes update` | Brings the CLI, your workspace, plugins and data up to date |
| `agnes version` | Shows your CLI version, the newest one on the server and how the last update went |
| `agnes status` | Shows whether your workspace is set up and when data last synced |
| `agnes auth status` | Shows who you're signed in as and when your token expires |
| `agnes docs list [TERM]` | Lists these documentation pages, or searches them (up to 2,000 characters) |
| `agnes docs show <slug>` | Reads one documentation page in the terminal |
| `agnes memory notes list` | Shows what {{ brand }} remembers about you |
| `agnes memory notes add "<note>"` | Saves a note about you that you confirmed; `remove <id>` takes it back, `suggest` offers a fact to everyone |

Add `--json` to most commands to get output that scripts and agents can read.

### Reading this documentation from the terminal

The pages you're reading now are also available in the CLI:

```bash
agnes docs list                  # every page
agnes docs list tokens           # pages mentioning "tokens"
agnes docs show troubleshooting  # read one page
```

The slug is the last part of the page address. This page's slug, for
example, is `cli-and-claude-code`.

## Working with more than one instance

If you use more than one {{ brand }} instance — say, your company's and a
client's — one CLI can serve them all. Each instance gets a *CLI profile*: its
own sign-in, its own workspace folder, and its own plugins. The setup you
already have is the `default` profile and keeps working as it is.

Inside a workspace, every `agnes` command talks to the instance that workspace
was set up for, so you and Claude Code never mix two instances by accident. If
a command would use one instance's workspace while signed in to another, the
CLI stops and tells you how to run it correctly.

### Technical detail: profiles

```bash
agnes --profile acme auth login --server https://agnes.acme.example.com
cd ~/work/acme && agnes --profile acme init --server-url https://agnes.acme.example.com
agnes profile list          # every profile, its server and sign-in
agnes profile show          # which profile this command runs as, and why
agnes --profile acme pull   # name a profile explicitly from anywhere
```

Outside a workspace the CLI uses the `AGNES_PROFILE` environment variable,
else `default`; `--profile` overrides both. To install the CLI straight into a
profile:

```bash
curl -fsSL {{ server_url }}/cli/install.sh | AGNES_PROFILE=acme bash
```

The installer never re-points a profile that already belongs to another
server. If the profile it would write to points elsewhere, it leaves that
configuration as it is and prints the command to install into a second
profile instead. A configuration it cannot read is also left untouched.

Signing in to a second instance from a profile that already signs in to
another one never replaces it silently. `agnes auth login --server <url>`
asks on a terminal whether to sign in to a new profile (named after the
server, for example `agnes-example-com`), to point the current profile at
the new server, or to cancel. Without a terminal, for example when Claude
Code runs the command, it stops and prints the `agnes --profile <name> auth
login` command to run instead. Add `--replace` to point the current profile at
the new server. `agnes whoami`, `agnes auth status` and `agnes status` name the
profile a command ran as.

The **Terminal & data agent** tab on [Home](/home#cli) also shows the install
command for a separate profile, under **Or install the CLI by hand on a
restricted machine**.

`agnes profile remove acme` signs the profile out on its server and deletes its
CLI state; the workspace folder stays on disk.

Things to know when you use several instances:

- **Start Claude Code in the workspace folder itself**, not in one of its
  subfolders: Claude Code reads the workspace's settings, and with them its
  automatic updates, only from the folder it was started in.
- **Moved a workspace folder?** Run
  `agnes --profile <name> init --force --server-url <server>` in its new
  place, with the address of that profile's instance. A workspace is tied
  to the folder it was set up in, so after a move the CLI refuses to use it
  until you set it up again, and `--force` is needed because the folder
  still carries its finished setup. It regenerates `CLAUDE.md`, keeping a
  backup, and leaves `CLAUDE.local.md` alone. The same refusal appears for a
  folder you copied or downloaded from someone else; run the command there
  only if you trust that folder.
- **Data tools inside another instance's workspace.** If you turned on
  `agnes global enable`, the data tools named `agnes` follow the workspace you
  are in. Where an instance also offers its hosted data tools, they appear as
  `agnes_server` and always reach your `default` instance. Each extra instance
  with `agnes global enable` has its own `agnes-<name>` tools, plus
  `agnes_server-<name>` where that instance offers them, and those always
  reach that instance.
- **Codex** gets plugins for every instance, but its {{ brand }} setup in
  every folder (`agnes global enable --client codex`) works for the `default`
  instance only.

## Querying data well

These are the same rules {{ brand }} gives Claude Code in your workspace.
They're worth following yourself too.

**Look before you query.** Before writing SQL against a table, run:

```bash
agnes catalog                  # what's available
agnes schema orders            # the columns and their types
agnes describe orders -n 5     # what the values actually look like
```

Don't run `SELECT *` on a table you haven't looked at. Name the columns you
need.

**Know where the data lives.** `agnes catalog` shows each table's *query
mode*:

- **local:** the data is copied to your computer by `agnes pull`. Queries run
  on your machine.
- **remote:** the data stays in the source warehouse and can be very large.
  Nothing is copied to your computer.
- Some tables are marked **server only**. They're kept on the server and not
  copied to your computer.

`agnes query` works this out for you. It runs on your computer when the data
is there and on the server when it isn't, and prints a note saying where it
ran. `--local` or `--remote` forces one or the other.

If `agnes query` rejects a SQL argument as not UTF-8 before sending it to the
server, save the SQL as UTF-8 and try again. The error shows the first invalid
byte.

`agnes query` prints a table by default. `--format json` or `--format csv`
prints the rows as JSON or CSV instead (`--json` is short for `--format
json`), and `--limit` caps the rows returned (1,000 unless you set it). Any
other format, or a limit below 1, stops the command with an error before the
query runs.

When a server answer is truncated, the CLI prints the limit and its value
on stderr. Increase `--limit` if you reached the requested row count. If you
reached the server row ceiling (`query.max_rows`) or answer size cap
(`query.max_result_bytes`), narrow the query or ask an admin to raise the
setting. If the server row ceiling increases, raise `--limit` too when it still caps the answer.
The MCP `query` tool returns the reason and value, and repeats the guidance when it fits.

**Use snapshots for big remote tables.** Rather than querying a huge remote
table over and over, copy just the part you need to your computer:

```bash
# 1. Check the size first
agnes snapshot create web_sessions \
    --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" \
    --estimate

# 2. If the estimate looks reasonable, fetch it under a clear name
agnes snapshot create web_sessions \
    --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" \
    --as sessions_last_30d

# 3. Query the local copy as often as you like
agnes query "SELECT event_date, COUNT(*) FROM sessions_last_30d GROUP BY 1"
```

- Always list columns in `--select`, and always add a `--where` (or at least
  a `--limit`).
- Run `--estimate` first when you're unsure how big the result will be. It
  also works with `--from-query`: the server prices that statement, with any
  access policy applied, and nothing is fetched.
- Check `agnes snapshot list` before fetching again. You may already have
  what you need.
- A snapshot of a table with an access policy expires after 4 hours, and one
  of a table kept on the server only (`server_only`) after 24 hours, unless you
  pass `--ttl` (`--ttl none` keeps it).
- Clean up with `agnes snapshot drop <name>` when you're done. `agnes
  disk-info` shows how much space your local data uses.

A single total, such as a count, doesn't need a snapshot. Just run it
server-side: `agnes query --remote "SELECT COUNT(*) FROM web_sessions"`.
Very expensive remote queries are stopped by a cost limit. If you hit it,
narrow the `--where` or switch to a snapshot. A server-side answer also has a
size limit (256 MiB unless your admin changed it): when the rows reach it, you
get the rows that fit and a note saying the result was truncated at a
server limit. Select fewer columns or filter the rows.

**See what a query would cost before you run it.** `agnes query --dry-run
"SELECT …"` runs nothing. It prints where the statement would run, how much
BigQuery would scan, whether the cost limit would stop it, and the SQL as
{{ brand }} would send it, with table names turned into the real tables, so a
wrong rewrite is easy to spot. That SQL is left out when a table in the
statement has an access policy. A query that reads BigQuery under your own
Google account has no estimate, because BigQuery applies the cost limit when
it runs. Add `--json` for the raw answer. If the server is too old to support
dry runs, or cannot be reached to confirm it, the command stops without sending
anything. A statement over tables you have pulled runs on your machine, and its
dry run says so without checking it; a statement that names a table you have
not pulled is checked and estimated by the server, as it would run there. Add
`--remote` to have the server check any statement.

A query that runs on BigQuery is refused with `bq_sql_read_differently` when
BigQuery would read one of its strings or comments differently than
{{ brand }}'s access checks do. The usual causes are a backslash inside a
quoted string, a `#` comment, or a `/* */` comment nested in another. Remove
the backslash, use `--` for comments, and don't nest comments or put quote
and comment marks inside one another. The same applies to
`agnes snapshot create --from-query`.

### CLAUDE.local.md upload limit

`agnes push` skips a `CLAUDE.local.md` file over the server's size limit
with a warning, including in quiet mode; session uploads continue. The
default is 1 MiB. An admin can change the **CLAUDE.local.md upload limit** in
[Instance settings](/admin/server-config) without restarting. Reduce the
file or agree a larger limit with your admin; the last accepted notes stay
on the server until a smaller file is uploaded.

The CLI checks the file's original size before redacting tokens, so an
oversized file is skipped even if redaction would make it smaller. If the
server's current limit cannot be read, the CLI uses 1 MiB for that run;
after the server recovers, run `agnes push` again to use its current limit.
`agnes push --dry-run` reports the same size-based skip before uploading.

### When a query is refused

Before a query runs on the server (in the chat, through the connector, or
with `agnes query` when it runs server-side), {{ brand }} reads it to check
every table and function it uses against your access. A query it cannot
check is refused, and the message says why. What to do instead:

- **`PIVOT` or `UNPIVOT` statements** can't be checked. Rewrite the pivot as
  an aggregate with one `CASE WHEN` per column and a `GROUP BY`, for example
  `SUM(CASE WHEN month = 1 THEN amount END) AS jan … GROUP BY customer`.
- **Queries that run too long** stop with a timeout error. Server queries
  have a default execution limit of 600 seconds; an admin can change it in
  [Instance settings](/admin/server-config) without restarting. Remote
  sources may apply a shorter limit. Preparing the query is outside this
  execution limit. Narrow the data or split the work
  before retrying. The CLI also stops waiting for an answer: after 300
  seconds for `agnes query`, and after 600 seconds for `agnes snapshot
  create` and the other commands that scan a remote table. To wait longer,
  set the `AGNES_QUERY_TIMEOUT` environment variable to a number of
  seconds, for example `AGNES_QUERY_TIMEOUT=1800 agnes snapshot create …`.
  Waiting longer doesn't lift the server's own limit. The size estimate
  `agnes snapshot create` runs before the fetch keeps its own 120-second
  limit; `--no-estimate` skips it.
- **Very long statements** (over the inspection limit, 256 KiB unless an
  admin changed it) are refused. Split the work into several smaller
  queries.
- **Functions that aren't on the allowlist** are refused. Query the
  registered tables by name. Functions that read files, change settings or
  inspect the database engine aren't available.
- **File paths** such as `'data/export.parquet'` are refused. Ask an admin
  to register the data as a table, then query it by name.
- **Catalog listings** (`information_schema`, `SHOW TABLES` in any form) are
  refused. Use `agnes catalog` to see what you can query and `agnes schema
  <table>` for its columns. In the chat or a connected tool, ask for the
  catalog instead.

**Use the official metric definitions.** Before calculating a business
metric, look it up with `agnes catalog --metrics` and use its SQL. Don't
invent your own formula. See
[Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## What runs automatically

Setting up a workspace adds a few *hooks* to Claude Code. These run
automatically when a Claude Code session starts or ends in that folder:

- **When a session starts,** `agnes update` runs in the background. It
  upgrades the CLI, refreshes your workspace files and plugins, uploads
  anything from earlier sessions that didn't get sent, and downloads fresh
  data. It never delays your session. A new CLI version takes effect in the
  next session. It leaves the files in `.claude/` alone when their content
  has not changed, and records each run as one line in
  `.claude/agnes/update.log`, with the UTC times the run started (`started`)
  and finished (`ts`), to the second. A step that fails carries the error it
  hit in that line. During this run, a read that fails on a brief
  connection drop is tried again a few times within a few seconds before
  the step gives up.
- **Outside Claude Code too,** any `agnes` command checks at most once an
  hour whether the server has a newer CLI. If it does, the CLI updates itself
  in the background and the new version takes effect from your next command.
  On a CLI profile other than `default`, it only tells you once that a new
  version is available; run `agnes self-upgrade` to install it.
- **Also at session start,** {{ brand }} checks how the last update went. If
  something needs attention, such as a failed step or a token that's about
  to expire, Claude tells you. Otherwise it stays quiet.
- **When a session ends,** `agnes push` uploads that session's conversation
  and your personal notes file (`.claude/CLAUDE.local.md`) to {{ brand }}. A
  session in which nothing was said yet is not uploaded; it is sent once it
  holds its first message.

The hooks only run in your {{ brand }} workspace folder, not in your other
projects. To keep a particular session from being uploaded, type
`/agnes-private` in that session. Unless your administrator has turned it off for
every folder, the command also works outside the workspace folder, so you can
mark a session in any of your projects. What is uploaded and why is explained in
[Privacy and your data](/documentation/privacy-and-your-data).

Put your personal instructions for Claude in `.claude/CLAUDE.local.md`. The
workspace's main `CLAUDE.md` is rewritten by updates, but your local file is
kept.

## Keeping it healthy

- **Which version do you have?** Run `agnes version`. It asks the server
  for the newest version right away and shows whether you are up to date.
- **Something seems broken or out of date?** Run `agnes update`. It is the
  standard repair command and is safe to run as often as you like.
- **Does a command say the CLI can no longer upgrade itself?** It is
  older than version 1.0.0 and needs one reinstall; see
  [The CLI is too old to upgrade itself](/documentation/troubleshooting#the-cli-is-too-old-to-upgrade-itself).
- **Token expired?** Run `agnes auth login` to get a new one, or repeat
  step 1 of **Set up your tools** on [Home](/home#cli).
- **Were you just given access to something that doesn't show up?** Run
  `agnes pull`. If your instance signs you in with Google, group changes
  made in Google reach {{ brand }} on their own within about 15 minutes of
  your next request; run `agnes auth refresh-groups` first if you can't wait.
- **Want {{ brand }} in all your projects, not just this one?**
  `agnes global enable` makes your skills and data tools available in every
  folder on this computer. The data tools let your assistant do what the
  commands above do without a terminal: query, pull, and work with snapshots
  (estimate, create, list, drop) and see how much disk they use.
  Your workspace folder stays as it is: other folders read its data,
  unless the folder you are in is a workspace itself, and only sessions
  you run in it or in its git worktrees are uploaded. If you move it, run
  `agnes init --force --server-url {{ server_url }}` in its new place;
  `agnes global status` shows which folder it is, warns once it is gone
  and prints that command with your profile's server.
- **Using Codex as well, or instead?** `agnes global enable --client codex`
  sets Codex up the same way: your plugins, the data tools and the
  {{ brand }} instructions in every folder. Restart Codex afterwards and run
  `/hooks` once to review the two session hooks it installs. Two options are
  remembered: `--cli-access` lets `agnes` commands run from inside Codex in
  any folder (`--no-cli-access` takes that permission back), and
  `--mcp-required` makes Codex refuse to start a session without the data
  tools. `agnes global status` shows what is installed for each tool, and
  `agnes global disable --client codex` removes all of it.
  Codex sessions that ran in a workspace set up for Codex are uploaded by
  `agnes push` like Claude Code's; see
  [Privacy and your data](/documentation/privacy-and-your-data) for what that
  covers and how to keep a session off the record.
  The whole Codex setup is on
  [Using {{ brand }} from Codex](/documentation/using-agnes-from-codex).

More fixes are in [Troubleshooting and getting help](/documentation/troubleshooting).
