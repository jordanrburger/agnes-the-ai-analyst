---
title: Sending your Claude Code and Codex sessions
summary: What `agnes telemetry enable` sets up, what is sent to {{ brand }}, who can read it, and how to stop.
section: Using Agnes in your tools
order: 27
---

`agnes telemetry enable` makes Claude Code and Codex send their sessions to
{{ brand }} as they happen, from any folder, without waiting for the end of the
session.

## Turn it on

```bash
agnes telemetry enable
agnes telemetry status
```

If your administrator requires session telemetry for your group, `agnes
onboard` turns it on without being asked and `agnes update` turns it back on
at the next session start when it was switched off; `agnes telemetry status`
shows `required by server: yes`.

It asks {{ brand }} for a token that only the telemetry endpoint accepts, and
configures each client it finds:

- **Claude Code**: telemetry settings go into your `~/.claude/settings.json`,
  and the token is fetched by a helper command (`agnes telemetry headers`), so
  it is not written into the file. If Claude Code's `/status` says the
  `otelHeadersHelper` failed with `uv trampoline failed to canonicalize script
  path`, nothing is sent; on Windows that means the CLI was installed inside the
  Claude desktop app, and
  [Troubleshooting](/documentation/troubleshooting#on-windows-agnes-works-only-inside-the-claude-desktop-app)
  has the fix.
- **Codex**: an exporter section goes into `$CODEX_HOME/config.toml`
  (`~/.codex/config.toml` by default). Codex keeps the token in that file, which
  is made readable by you only.

Settings you made yourself are not overwritten; `agnes telemetry enable
--force` replaces them. Use `--client claude-code` or `--client codex` for just
one. `agnes update` keeps the settings in place afterwards. If one client
cannot be set up, the other still is, and `agnes telemetry status` shows which
are on.

The token never expires, so `agnes telemetry enable` sends it only to an
`https://` server address or to a server on this machine (such as
`http://localhost:8000`). For any other plain `http://` address it refuses
before contacting the server and changes nothing.

Codex has a single configuration file shared by every `agnes` profile, so
Codex is set up only while the default profile is active; other profiles skip
it.

If you sign in to a different server later, `agnes telemetry enable` refuses
while a token for the old one is stored: sign in to the old server and run
`agnes telemetry disable`, or add `--replace` to abandon that token (it stays
valid on the old server until someone revokes it there).

## Check that it arrives

`enabled: True` in `agnes telemetry status` only says that the clients are set
up on this machine. When your administrator has turned on quiet telemetry,
`agnes telemetry status` also asks {{ brand }} when your telemetry last
arrived and prints `last received: <time>`, or `last received: never` when
none has.

If you hold a telemetry token older than the quiet window (24 hours unless
your administrator changed it), a Claude Code or Codex session of yours was
uploaded in that window and no telemetry from you arrived in it, the status
also prints a warning, and your administrators see you under **Telemetry gone
quiet**. Their telemetry is not getting through. Run `agnes telemetry headers`: it must print
an `Authorization` header, and an error there is why Claude Code sends
nothing. Fix that, run `agnes telemetry enable` and restart Claude Code and
Codex. The warning clears once telemetry from them arrives again. Using the
CLI alone, this status check included, never counts.

## What is sent

Your prompts, the agent's answers, the tools it called with their content,
token counts, and which operating system the client runs on. Whatever appeared in a session is part of it, so never paste
passwords or keys into one.

To keep the content of one session off the server, type `/agnes-private` in it
(in Codex, ask it to run `agnes mark-private`). The server erases your
messages, the agent's replies and the tool inputs and outputs it already
received from that session and keeps what the session sends afterwards without
them; the session stays listed with its token counts, models, timing and which
tools, skills and subagents it used. See
[Privacy and your data](/documentation/privacy-and-your-data).

## Who can read it

You, in your [Activity center](/me/activity), and the administrators of this
{{ brand }} instance, in their session overviews. Your sessions show up
attributed to you because the token is yours. When your administrator has
turned it on, **Download** on a session in the Activity center saves it as a
JSONL file, the same format an uploaded session has; nobody else can download
your sessions there.

## What it is used for

When your administrator has turned on session analysis, a session that has
been quiet for 30 minutes is analysed like an uploaded one: what the task was,
whether it succeeded and, with corporate memory on, the moments where you
taught or corrected the agent. A session that is both sent and uploaded is
analysed once. See [Privacy and your data](/documentation/privacy-and-your-data).

## Stop

```bash
agnes telemetry disable
```

This restores both files to what they were, removes only what `enable` wrote,
and revokes the token. Sessions already sent stay on the server; see
[Privacy and your data](/documentation/privacy-and-your-data) for how to have
them removed. If your organization manages these tools centrally, an
administrator may set telemetry for your machine; see your administrator.

If the token was revoked on the server (from the token page or by an
administrator), nothing is sent until you run `agnes telemetry enable` again:
it checks the stored token, replaces a revoked one with a new token for this
device and updates Claude Code and Codex. If the server cannot be reached,
`enable` keeps the stored token and says so.
