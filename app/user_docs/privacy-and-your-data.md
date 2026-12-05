---
title: Privacy and your data
summary: What {{ brand }} records about your work, who can see your conversations, and how to keep a session off the record.
section: Help and privacy
order: 10
---

{{ brand }} is self-hosted: this instance serves your organization alone and
runs on a server that someone operates, either your organization on its own
infrastructure or a company that hosts it for you. This page covers what the
product records about your work, who can see it, and what you control. The public
statement for this instance is at [/privacy](/privacy).

## You only see what you have been given

Access is per person. Every request is checked against the groups you belong
to, and that applies everywhere you use {{ brand }}: the web chat, the CLI,
Claude Code and any connected AI tool.

- The agent works with **your** access. When you ask {{ brand }} a question,
  it can only read the tables, knowledge and tools your groups have been
  given. If a colleague gets a different answer, they may simply have
  access to different data.
- An agent you build can never reach more than you can.
- Some tables are filtered by row or column for each person. If that
  happens, {{ brand }} tells you that you are seeing your own slice, not
  the whole table.

Your admin decides who gets access to what. To ask for more data, see
[Finding and adding data](/documentation/finding-data).

## What {{ brand }} records

| What | Where it comes from | Where you can see it |
|---|---|---|
| Web chat conversations | Every chat you have in {{ brand }} | [Chats](/chats) |
| Claude Code and Codex session transcripts | Uploaded by `agnes push` from your workspace | [Activity center](/me/activity), Sessions view |
| Claude Code and Codex sessions as they happen | Sent live by the client once you run `agnes telemetry enable` or an administrator sets it up on your machine | [Activity center](/me/activity), Sessions view; admins in Sessions, or only people with Transcript access (see below) |
| Your personal notes file (`CLAUDE.local.md`) | Uploaded by `agnes push` | Your own workspace |
| Usage: sessions, tokens, cost, tools used | Your chats and uploaded sessions | [Activity center](/me/activity) |
| Your usage on a Claude Enterprise seat: counts per day and product, never the text | Anthropic's reports, only on instances that connect Claude Enterprise | [Activity center](/me/activity), when the data package is shared with you; admins, and anyone the table's row rule lets read your rows, who also see your name and your seat tokens on the leaderboard when the leaderboard is on |
| Which pages you open, what you click and when something fails in the browser, as page names, the technical name of the control and timings, never what you type, a label, the text on the page or a query string | The web app, unless an admin turns it off | Admins, in the server's telemetry, and not shown to people |
| The data you read and your workspace syncs | Queries and `agnes pull` | [Activity center](/me/activity) |
| Actions that change things (grants, uploads, settings) | The audit log | Admins, or only people with Audit log access (see below) |
| A shadow run of an agent run: its answer and how it compared with the real answer | Only when an admin turns on shadow runs, which repeat some read-only runs of agents on tools only on other models; see [Running an agent without a sandbox](/documentation/agents#running-an-agent-without-a-sandbox) | Not shown to people; admins |
| What you did, as metadata only (a chat answered, an artifact published, a tool called), never the content | Only when your operator turns usage reporting on; see [Usage reporting](/documentation/usage-reporting) | Admins, in the server settings |
| How the instance as a whole runs, as totals per day, the setting of each feature switch, plus a few lists of recent calls and sessions with opaque ids, written once a day to a Storage bucket the operator chose, an account id only beside a person's spend, recent model calls and daily spend cap refusals, never email addresses or message text | Only when the ops export is turned on for this instance; see [Ops export](/documentation/ops-export) | Not shown to people; admins see the setting and its status in [Instance settings](/admin/server-config) |

### Claude Code sessions and `agnes push`

If you use {{ brand }} from Claude Code, `agnes push` uploads your session
transcripts and your `CLAUDE.local.md` notes file to the server. You do not
usually run it yourself: the workspace runs it automatically when a Claude
Code or Codex session ends, and the next session end uploads anything an
earlier one missed. Starting a session, `agnes update` and `agnes global
enable` never upload session content or `CLAUDE.local.md`.

Each workspace has an explicit export policy in
`.claude/agnes/content-export.json`. `agnes init` and `agnes onboard` write it with
export on and print it in their summary; `agnes update` records it as on, once,
for a workspace created before the policy existed. Set
`"session_content_export"` to `false` in that file and `agnes push` uploads no
session content and no `CLAUDE.local.md`, whoever runs it. Sessions you mark
private are never uploaded either way, and `agnes update` still removes a
server copy of a session you marked private after it was uploaded. When it
cannot, its report names each such session and why (the HTTP status, a failed
request, or a server that cannot remove an uploaded copy yet); a request the
server did not answer in time is reported as not confirmed, because the server
may have finished it. Either way a later update tries again. When the server
answered that it could not erase all of a session's live telemetry, the next
tries to erase it wait 1, 5 and 15 minutes, then an hour; an update that skips
a try says when the next one is due.

A transcript contains your prompts, the agent's replies and the tools it
called, with their results. Whatever appeared in the session is part of it,
including query results the agent printed. The data files copied to your
laptop are not uploaded.

`agnes push` also uploads sessions that ran in a git worktree of your
workspace's repository, for example when a tool starts each session in its own
worktree. The same export policy, private marking and secret removal apply to
them.

The server accepts at most 50 MiB per session. A longer session is not left
out: `agnes push` uploads a shortened copy in which long pieces of text are cut
and end with a note saying how many characters were removed. Token counts,
timestamps and the structure of the conversation stay as they were, and the
transcript on your laptop is never changed.

If you fork a Claude Code session, the new session starts with a copy of the
earlier conversation. {{ brand }} counts the tokens and cost of those earlier
messages once, in the session that was uploaded first, because they were
only paid for once. A forked session can therefore show fewer tokens than its
transcript seems to contain, and a fork you never continued shows none.

Some secrets that look like tokens are removed before upload. Don't rely on
that. Never paste passwords or keys into a conversation.

### Live session telemetry

If you run `agnes telemetry enable`, Claude Code and Codex also send each
session to the server as it happens: prompts, answers, tool calls with their
content, and token counts, readable by you and the instance's administrators.
`agnes telemetry disable` stops it. On macOS and Linux, Claude Code also sends
a folder fingerprint with every session (a hash of the path of the folder the
session runs in, not the path itself), and the server stores it with the
session to count your projects. It is pseudonymous,
not anonymous: anyone who can guess a path, such as
`/Users/<name>/Projects/<repo>`, can compute its fingerprint and match it. For
a session you mark private (below), the server keeps no messages between you
and the agent, nothing the tools were given or returned, and no folder
fingerprint; which tools it used, and its usage, stay. See
[Sending your Claude Code and Codex sessions](/documentation/session-telemetry).

#### When your administrator turns on sensitivity checks

If your administrator turns on sensitivity checks, {{ brand }} rates each of
your Claude Code and Codex sessions, and each of your conversations in {{ brand }}
(web chat, Slack or Teams messages, API conversations and agent runs), for
confidential company information, for content unrelated to work, and for
high-risk personal data. The rating is done by the instance's own AI model, by a
small decision model your organization runs on its own servers, or by a rating
service your organization runs; your administrator chooses which.

What changes for you:

- **You keep reading your own conversations.** You read your own sessions and
  every chat you took part in, in your own chat window and your activity page,
  unless your administrator chooses otherwise: they can choose that a
  conversation rated as sensitive is hidden from the people in it too wherever
  administrators read conversations. A super admin, an administrator with the
  highest level of access, can still read it.
- **Other people read less.** Until a conversation is rated, nobody else reads
  it, administrators included. Once it is rated as fine, people who could read
  it before read the part that was rated; newer messages appear after the next
  rating. A conversation rated as sensitive is readable only by a super admin.
  A conversation rated as unrelated to work or as holding high-risk personal
  data is also erased from the server after it ends and a hold period that your
  administrator sets, 7 days by default; how much you used {{ brand }} stays.
- **Your earlier sessions stay closed.** Sessions you ran before the checks were
  turned on are not shown to other people unless an administrator has them
  rated. Your earlier chats are rated, with their history, when you write in
  them again.
- **Rating failures never open anything.** If rating fails, the conversation
  stays as closed as it was until a rating succeeds.
- **Secrets are masked first.** Known kinds of keys and tokens are replaced
  before a conversation is sent for rating, AWS keys and private keys
  included. Whether a key was found is recorded as the `secrets` category of
  the rating.

Collaborative channel threads are not rated and are shared as before. You can
always mark a session private yourself, and it is never rated afterwards.

You can see how each of your sessions and chats was rated: the Ratings view of
[your activity](/me/activity?view=ratings) lists them with each category's score
and a Yes or No, the Sessions table of
[your activity](/me/activity?view=sessions) shows the scores and when the session
was rated, and `agnes sessions ratings` lists the same for all your rated sessions
and chats. Other administrators see only whether a conversation is restricted, to
be erased or not checked yet, never its scores.

If a rating looks wrong, press "Report a wrong rating" on its row in the Ratings
view, or run `agnes sessions report <id> -m "what is wrong"` (`chat/<id>` for a
chat). The report is an issue, listed in [your issues](/me/issues), that
administrators with transcript access read. It carries the decision, not the
scores. You can restrict your own session at once yourself, without waiting for
an answer.

What each category means, and what happens after a rating, is in
[How your sessions are classified](/documentation/session-classification).

#### When your workspace's export policy is off

When your workspace policy sets `"session_content_export": false`, live
telemetry marks a session private as it starts. The server erases its content
and keeps what arrives later without it. Your usage still counts, which also
keeps you within any telemetry requirement your group has. The session gets no
analysis and no memory signals. {{ brand }} servers support this policy; `agnes
update` installs the workspace hook that applies it.

What this does not do:

- **It erases, it does not prevent.** Telemetry can send content in the seconds
  before the mark reaches the server. The mark erases that content; it does not
  stop it being sent. To keep a session off the server completely, turn live
  telemetry off before you start it.
- **It covers only this workspace.** Sessions in other folders are unaffected
  and keep sending their content. `agnes telemetry status` tells you what
  applies in the folder you run it from.
- **Claude Code applies it only to a session started in the workspace folder
  itself.** A session started in a subfolder, or in a git worktree that has no
  copy of the policy file, counts as another folder. Codex also covers subfolders,
  but only once you have trusted the {{ brand }} hooks; until then nothing is
  marked.
- **It starts with the next session.** A session already running stays as it
  is; use `/agnes-private` for that one. The workspace hook is installed or
  refreshed on the next `agnes update`.
- **If the server can't be reached when the session starts,** the session is
  still on your private list and `agnes push` and `agnes update` keep telling the
  server. Until one gets through, any content that reached the server stays there.
  `agnes telemetry status` counts the sessions still waiting.

### Going off the record in Claude Code

To keep a Claude Code session from being uploaded, type this in the session.
It works in your workspace folder, and in any other folder when your
administrator has turned that on:

```
/agnes-private
```

That session is then skipped by every later `agnes push`, from any of your
workspaces on this computer and also after you switch your default workspace,
and the Claude Code status bar shows it is private. Once the server has
recorded the mark, it also refuses to keep an upload of that session, so a copy
sent by an older {{ brand }} CLI or from another computer is not stored. This
needs a server that keeps its app data in PostgreSQL, the usual setup. Marking a session private also removes
any copy of it that was already uploaded. With live session telemetry on, the
server also erases the content it already received from that session (your
messages, the agent's replies, and what each tool was given and returned,
shell commands included) and the summaries derived from it, and from then on
keeps what the session sends without that content. The rest stays: the session
is listed with its token counts, cost, models, timing, and which tools, skills
and subagents it used, so usage reports still add up. The raw copies of what
the session sent are deleted in the background, not at once: how soon depends
on how busy the server is. If the server cannot be reached at that moment, the
next `agnes push` does it. Marking it at the start is still the safest: what was
sent in the seconds before you marked it stayed on the server until then. The
server keeps the raw telemetry it received for about a week; marking a session
private erases the raw copies of that session too. Some copies stay until that
week is up, for example copies received before the server could tell sessions
apart in them (a transition that ends about a week after an update) that were
sent under someone else's account or a shared one, records your client sent in
a form the server does not recognise, copies of a session an administrator moved
to another person before the erasure ran, and copies whose background erasure
failed. If you need a failed erasure finished sooner, ask your administrator.

A session that runs outside your workspace folder is never uploaded by
`agnes push`, so there the command matters for live session telemetry, which
covers sessions in every folder: the server erases the content it already
received from that session and keeps what follows without it.

Marking a session private does not stop live telemetry from sending it: the
session keeps arriving and is stored without its content, so it is still
listed with its usage. To keep a session off the server completely, turn live
telemetry off before you start it.

`/agnes-private` only works in Claude Code. Web chat conversations are
always stored on the server.

### Codex sessions

If your workspace is set up for Codex, `agnes push` uploads the Codex
sessions that ran in that workspace in the same way, with the same removal of
token-like secrets. A session that was started or resumed in another folder
is never uploaded.

To keep a Codex session from being uploaded, ask Codex in that session to
run:

```
agnes mark-private
```

From a terminal outside the session, `agnes mark-private --session <id>` does
the same for the session id you give it. As in Claude Code, a copy that was
already uploaded is removed, and its content is erased from the live session
telemetry of it.

### Keep a session or a chat stored but readable only by the people in it

When your administrator has turned on session sensitivity, {{ brand }} scores each
analysed session and restricts the ones that look confidential or personal.
To restrict one of your own sessions yourself, use Restrict in the Sessions
table of [your activity](/me/activity?view=sessions) (Remove restriction undoes it), or run:

```
agnes restrict-session --session <id>
```

Without `--session` it restricts the session it runs in. The session stays stored,
but only you and a super admin can read it, and it is left out of shared
statistics and organization memory. `agnes restrict-session --release` removes
your restriction; it never lowers a restriction the model or a super admin made. To erase a
session instead, use `agnes mark-private`.

To restrict a chat you take part in, run `agnes restrict-session --chat <id>`
(the id is in the chat's address). Everyone in the chat keeps reading it, but
other people do not. A chat's restriction cannot be removed afterwards; only a
super admin can change its decision.

## Who can see your conversations

- **You.** Your chats are listed in [Chats](/chats), and your uploaded
  sessions are in the [Activity center](/me/activity).
- **People you send a copied transcript to.** They can read what you copied. See
  [Chats, files and sharing](/documentation/chats).
- **Admins, or the people your organization gave Transcript access.** By
  default every admin can read web chat and uploaded Claude Code transcripts
  (instances can be set to keep web chats out of this view). They use them to
  find where {{ brand }} struggles and to close knowledge gaps. Admins can
  also see everyone's usage numbers, and can open {{ brand }} read-only as a
  particular person to check what that person has access to. Entering and
  leaving that view is recorded in the audit log, and so is each of your own
  records they open while in it, such as your conversations, uploads or
  profile. On an instance that uses super admin mode (below), reading
  conversations, and opening {{ brand }} as a person, is a separate right,
  Transcript access, and ordinary admins do not have it.
- **Automatic analysis, if your instance turns it on.** {{ brand }} can
  summarize conversations into short labels, such as the kind of task and
  whether it succeeded, so the people who may read conversations can spot
  patterns across many of them. This is off unless your admin enables it.

Otherwise, other people can't open your conversations.

### Super admin mode

Some organizations turn on super admin mode, so that the people who run
{{ brand }} are not automatically the people who may read what colleagues typed
into it. The Admin role is then called Content admin, and there are three rights
that only a **super admin** can hand out:

- **Transcript access** to read other people's conversations and what is
  derived from them (session transcripts and their summaries, other people's
  agent runs, opening {{ brand }} as another person).
- **Audit log access** to read the audit trail of everyone, except the entries
  recording what went into a person's own memory, which only that person sees.
- **Full data access** to read every row of a table that has a row policy and
  every document, whatever the policy or the SharePoint permission says. Nobody
  holds it without a grant, not even a super admin. A Content admin without it
  reads rows like anyone else does, filtered by the table's row policy, and
  documents by their own SharePoint permissions.

A Content admin without the first two still sees how {{ brand }} is used (sessions,
tokens, cost, tools, adoption), and everyone still reads their own audit
entries. Your private artifacts, collections, uploaded files, data apps,
private skills and agents are then opened only by you, the people you share
them with, and a super admin. The rights usually belong to a small group, such as a compliance
group; a super admin gives them to anyone, admin or not. Every read of a
transcript is still recorded in the audit log.

Super admin mode does not reach what runs on your own computer from a
marketplace plugin or the workspace template, and it does not stop whoever runs
the server itself from seeing the server's data. A person who reviews proposed
company knowledge still sees the short quote that supports a proposal, whether
or not they hold Transcript access. Ask your administrator whether your
instance uses it.

### Usage rankings

If your admin has turned on the friendly-competition section of the
[Activity center](/me/activity), people there are ranked by the tokens their
sessions used in the selected period, then by their prompt count, then by
their active days. A prompt is a message the person typed to an agent; tool
results and messages the agent or its app add on their own do not count. When
your admin has also turned on **Show how many Claude organizations each
person used**, the ranking shows how many different Claude organizations each listed
person's Claude Code sessions reported in the period; the organization ids
themselves are never shown. Each person's team there is either their groups or, when
your admin turned the directory on and chose it, their unit from the
directory your admin imported. The team totals there never single anyone
out: a team with fewer than 5 people is not listed on its own, its people
are counted together under **Other**, and when Other itself has fewer than 5
people it is left out too. The same goes for people the directory does not
know. Other never counts someone a listed team already counts. One limit
remains when teams come from groups: a person can be in several groups, so
comparing two listed groups that share most of their people can still hint
at what the few they do not share did. Directory units do not overlap, so
this does not happen there. It never shows anyone's prompt text.

When your admin has also turned on skills there, the same section lists the
most used skills with each skill's author and how many people used it, and
who published or updated skills each week, in the store or in a git
marketplace the instance syncs. A skill is listed only once at least 3 people
used it in the selected period, so a skill only you or one colleague use never
appears there. It shows names and counts,
never what a skill contains. Git-marketplace contribution history is available on
Postgres: tracking begins with an uncounted import, and later additions and
observed version changes remain in their original weeks even if a plugin is
removed or re-added. Explicitly deleting the marketplace registration clears its
contribution history; registering the same slug again starts a new history.
Changes between syncs cannot be reconstructed.

### Your session list

Your admin can let everyone see everyone's sessions. Then everyone who can open
{{ brand }}'s usage tables can list your Claude Code, Codex and web chat
sessions: your e-mail, the exact time each session started and ended, how long
you were active, how many messages, tool calls, skills, subagents and MCP calls
it had, the main model, the tokens it used and which Claude account it ran under
(your company's, another account or none). So they can see when you worked.
They do not see what you typed or got back, your folders, which tools or skills
you used by name, your per-turn record or your costs; those stay yours and your
admins'. A session you marked private with `/agnes-private` (Codex:
`agnes mark-private`) is left out of what others see; you still see it.

## Your conversations and shared knowledge

Unless your admin has turned company memory off, session analysis notes the
moments in your conversations where you teach or correct the agent, such as
how a metric is really calculated. Those notes can become shared knowledge
that other analysts draw on, but only after an admin or a domain owner
reviews and approves them; the reviewer sees the short quote from your
conversation that supports the proposal. Sessions your tools send as live telemetry are
analysed the same way as uploaded ones. A session marked private with
`/agnes-private` is never uploaded and its live telemetry is kept without its
content, so it is never used. For more, see
[Knowledge and memory](/documentation/corporate-memory).

{{ brand }} also records which memory items each uploaded session was given
or found in a knowledge search: the item ids, never your messages. A
knowledge search records them when it runs. Marking a session private with
`/agnes-private` erases what its earlier searches recorded, whether or not
the session was uploaded, and its later searches record nothing. If the
server cannot be reached at that moment, those earlier records stay.

## Data on your laptop

`agnes pull` copies the data packages you have access to onto your laptop,
so that analysis runs there. Some things are never copied:

- Tables that live in a remote warehouse. These are queried where they are.
- Tables your admin keeps on the server only.
- Anything you don't have access to.

If you lose access to a table, or an admin changes it so it is no longer
copied (it becomes a remote or server-only table), your local copy is removed
the next time you run `agnes pull`, not the moment access changes. Snapshots
and exports you made yourself stay until you delete them.

Your laptop copy is company data. Keep it on a managed device, and delete
snapshots you no longer need (`agnes snapshot drop <name>`). To see how much
space the local data uses, run `agnes disk-info`.

## Issue reports

An issue report you file from the web carries the page you were on, the chat
you were in, your {{ brand }} version, your browser and its language, your
window size, recent errors from the page, and a screenshot unless you turn it
off. How to file one is in
[Reporting a problem](/documentation/reporting-a-problem).

Your admins, the team that answers the report and the people added to it see
all of it. If it goes to a support team, they get it too, with your email
address. If your admins post new reports to a chat channel, everyone in it
sees the title, the start of your text, your email address, the page, your
version and the chat it came from; on Google Chat they can also open the
screenshot without signing in for 30 days.

If your instance uses your organization's own reporting form instead, a report
goes to that form's service, with your name and email address, the same
details and a screenshot of the page.

## What the people who run the instance can see

Someone operates the server {{ brand }} runs on: your organization when it
runs the instance on its own infrastructure, or the company that hosts it for
you. That operator can reach the server and what is stored on it. The audit
log records what happens inside {{ brand }}; what an operator does directly on
the server is generally not part of it.

**The ops export** is an optional feature that lets the operator see how the
instance is doing without reading your conversations or files: once a day the
instance sends a set of operating numbers to one Keboola Storage bucket the
operator chose, tagged with the instance's name. It is off unless the
operator's provisioning or an administrator turns it on, and an administrator
should turn it on only if your organization has agreed to it. When it is on:

- The numbers describe the instance as a whole: LLM spend and errors,
  sessions, tool and action counts, extraction runs, issue counts, counts of
  people, the outcomes of analysed conversations and the health of the
  company-memory loop. Most are totals per day. A few list the most recent
  calls, failures and sessions, one row each, with opaque ids only (trace,
  session, correlation and job ids). Only the spend per person and the
  daily spend cap refusals carry an account id (the instance's internal id, never an email
  address); no table has an email address or a column holding a prompt, answer, message, file, query or title,
  and the memory tables cover company-wide memory only, never a person's own.
- Opaque ids can be matched against logs the operator holds, so you should not
  read "no email address" as "cannot be linked". Short labels, such as a tool,
  origin or model name, pass through a filter that accepts any short
  identifier-like text, and some are reported by clients. On an instance with
  one active person, a day's totals are that person's numbers, so a small team
  should weigh that before agreeing.
- An administrator can switch it off, or clear its token, at any time, and
  neither is ever undone by the operator's provisioning. Each run and each
  change is recorded in the audit log.

What it sends and how to stop it: [Ops export](/documentation/ops-export).
When usage reporting is on and no receiver address is set, the export also
carries the usage events, with a person only as a one-way hash of their e-mail
address and the e-mail domain, unless an administrator turned that off.

Ask your admin whether it is on for your instance.

## Who is responsible for your data

This page describes what the {{ brand }} software does. It does not replace
your organization's own data-protection policy. Your organization decides
what is collected, how long it is kept, who may see it, and which AI model
provider it uses. The model has to read a conversation to answer it. For
questions about your personal data, or to use a right you have over it,
contact the people who run your instance.

## Tips

- **Mark sensitive Claude Code sessions private at the start**, not after
  the fact.
- **Keep secrets out of conversations.** Transcripts are stored, and admins,
  or whoever your organization gave Transcript access, can read them.
- **Check your own footprint** in the [Activity center](/me/activity): your
  sessions, tokens and cost, the data you read, and your workspace syncs.
- **Share on purpose.** A copied transcript shows everything in it,
  including query results, and everyone in a shared conversation sees
  everything said there.
