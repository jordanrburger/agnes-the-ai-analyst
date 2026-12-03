---
title: "Admin guide: Instance mirror"
summary: Copy finished sessions and Brain knowledge from your production instance to a staging instance every hour, without paying to analyse them again.
section: For admins
order: 49
audience: admin
---

The instance mirror lets you test on a staging instance with the same sessions
and the same Brain knowledge as production. The staging instance (the
*target*) asks the production instance (the *source*) every hour for what is
new and finished, and copies it. The source only answers; it never writes to the
target and never waits on it.

## What is copied

| Copied | Not copied |
|---|---|
| Claude Code, Codex and Cowork sessions | Artifacts and data apps |
| Web chat and Slack conversations | Agent profiles, settings, secrets and tokens |
| The analysis of each session | Data tables and connectors |
| Memory signals, company memory, personal notes and agent notes | Private, restricted, erased and memory-off sessions |
| Proposals, checks, company decisions and open questions | Anything learned only from a private source |

A session comes over once the source has analysed it, so the target trails the
source by about one to three hours. Every read the target makes is recorded in
the source's audit log.

### Copying only recent sessions

Set `instance_mirror.since` to a date, for example `2026-11-27`, and the target
copies only sessions last active on or after that day (UTC), with their
messages, analysis and memory signals. Company memory, notes, proposals, checks,
company decisions and open questions are always copied in full, whatever their
date, and may quote an older conversation as their evidence; the older
sessions themselves, their messages and analysis never leave the source. Leave
it empty to copy all history.

Copies already made stay when you move the date later; `agnes admin mirror
reset` removes them and copies again from the new date. When you move the date
earlier, the daily check brings the older sessions over, or a reset does it at
once.

## How the target avoids paying twice

Every copy is marked as coming from the source. On the target, no Brain step that
calls a model or contacts a person acts on a marked copy: no analysis, no
proposals or checks, no questions to people, no digests or notifications. The
target spends money only on sessions people have on the target itself.

To test a changed step on real input (for example a new analysis prompt on 200
production sessions), release those sessions on purpose:

```bash
agnes admin mirror sample add chat:<conversation id> analyst:<session id>
```

The Brain then treats them as the target's own until you run
`agnes admin mirror sample clear`.

## People, groups and agents

- A person is matched by email, ignoring case. A person with no account on the
  target gets a normal account, as if they had signed in for the first time, and
  finds their own sessions and notes when they sign in.
- A group is matched by name. A missing group is created empty, so knowledge
  meant for that group reaches nobody new until the target's own group sync
  fills it.
- An agent is matched by its owner and name. Knowledge meant for an agent the
  target does not have is skipped and counted in the run report.

## Privacy

Private, restricted, erased and memory-off sessions never leave the source.
When the source later hides or erases something, the target deletes its copy:
most changes on the next hourly run, the rest at the daily check, which removes
every copy the source no longer lists.

## When the two disagree

- The target's own sessions and knowledge stay beside the copies.
- The source wins on copies: when a copied item changes on the source, the
  source's version replaces any change made on the target.
- A copied source gap cannot be merged with another gap on the target.
- `agnes admin mirror reset` deletes every copy and copies everything again.
  People and groups the mirror created stay.

## Turning it on

1. On the **source**, an administrator creates a service account, mints it a
   token with the `read:instance-mirror` scope (the service account's page, or
   `agnes admin service-account token <slug> --scope read:instance-mirror` from a
   signed-in admin session), and, when super admin mode is on, grants the account
   transcript access.
2. On the **target**, store that token:
   `agnes admin mirror token set --token-file <file>`.
3. On the target, set `instance_mirror.source_url` to the source's address on
   the server configuration page. `interval_minutes` (default 60) sets how often
   it runs, `entities` limits what it copies and `since` limits sessions to
   recent ones.

`agnes admin mirror status` shows the active `since`, the copies per kind, how many people were
matched or created, and the last runs with their reports. `agnes admin mirror
run` starts a run now; `--reconcile` also runs the daily check.
