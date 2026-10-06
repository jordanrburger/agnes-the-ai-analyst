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

It asks {{ brand }} for a token that only the telemetry endpoint accepts, and
configures each client it finds:

- **Claude Code**: telemetry settings go into your `~/.claude/settings.json`,
  and the token is fetched by a helper command (`agnes telemetry headers`), so
  it is not written into the file.
- **Codex**: an exporter section goes into `$CODEX_HOME/config.toml`
  (`~/.codex/config.toml` by default). Codex keeps the token in that file, which
  is made readable by you only.

Settings you made yourself are not overwritten; `agnes telemetry enable
--force` replaces them. Use `--client claude-code` or `--client codex` for just
one. `agnes update` keeps the settings in place afterwards.

## What is sent

Your prompts, the agent's answers, the tools it called with their content, and
token counts. Whatever appeared in a session is part of it, so never paste
passwords or keys into one.

## Who can read it

You, in your [Activity center](/me/activity), and the administrators of this
{{ brand }} instance, in their session overviews. Your sessions show up
attributed to you because the token is yours.

## Stop

```bash
agnes telemetry disable
```

This restores both files to what they were, removes only what `enable` wrote,
and revokes the token. Sessions already sent stay on the server; see
[Privacy and your data](/documentation/privacy-and-your-data) for how to have
them removed. If your organization manages these tools centrally, an
administrator may set telemetry for your machine; see your administrator.
