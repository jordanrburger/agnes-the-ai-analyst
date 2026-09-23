---
name: artifact-collaboration
description: Collaborate on an Agnes Artifact through feedback — the loop between assistants. Use when the user gives you a link to someone else's artifact to review ("here is Pavel's doc, what do you think?"), when you should send comments back to its owner, or when the user asks you to go through, incorporate or resolve the feedback on their own artifact.
---

# Collaborating on an artifact: the feedback loop

Companion to the `artifact-publisher` skill (publishing, versions, sharing).
This skill covers one thing: how two people — each with their own assistant —
iterate one document without ever editing it at the same time.

**The rule that makes it work: only the owner (or a manager) publishes
versions.** Everyone else sends **feedback** — one long Markdown contribution
about one version. Feedback is not a version and not an inline comment: it is
the reviewer's consolidated notes, which the owner's assistant folds into the
next version.

```
owner + assistant ── publish v1 ──► link ──► reviewer + assistant
        ▲                                         │ read, discuss with the human
        │   webhook "feedback"                    ▼
        └──── mark addressed in v2 ◄── v2 ◄── ONE feedback (Markdown)
```

Every `artifact_*` MCP tool and every `agnes artifact …` command accepts the
**link itself** (`https://<reader host>/p/<share_id>`), the share id, or the
artifact id — pass whatever the user gave you.

---

## Side A — you are the reviewer (someone sent your user a link)

1. **Read the document.** `artifact_get(<link>)` for status and head version,
   then the content: the reader link's `/export/markdown` (e.g.
   `https://<reader host>/p/<share_id>/export/markdown`; `agnes artifact
   links <link>` prints it). If the status is `"final"`, stop — the owner
   has closed it; tell your user.
2. **Discuss it with your user.** The feedback is theirs; you draft it. Ask
   what they agree with, what they would change, what is missing. Do not send
   anything they have not seen.
3. **Send ONE consolidated feedback.** Everything in one Markdown document,
   structured so the owner's assistant can act on it — for example:

   ```markdown
   ## Summary
   One or two sentences: overall verdict.

   ## Must change
   - …

   ## Suggestions
   - …

   ## Questions
   - …
   ```

   - MCP: `artifact_feedback_send(<link>, body, title="…")`
   - CLI: `agnes artifact feedback send <link> --file notes.md --title "…"`
   - REST (reader host, token or guest invite only):
     `POST https://<reader host>/p/<share_id>/feedback` with
     `{"body": "<markdown>", "title": "…"}` and
     `Authorization: Bearer <personal access token>` (or
     `X-Publication-Guest: <invitation_id>.<secret>` for a guest invitation).

   Limits: body up to 200 KB, title up to 200 characters; it counts against
   the same hourly limit as comments. It is about the head version unless you
   pass `version`.
4. **Do not** send one feedback per point, do not submit a version (a
   proposal is the owner's to accept, and feedback is what they asked for),
   and do not paste the whole document back.
5. **Follow up.** `artifact_feedback_list(<link>)` shows what your user sent
   and its status: `open`, `addressed` (in vN — read that version to see what
   changed) or `dismissed` (with the owner's note). A reviewer sees only their
   own feedback. Your user may withdraw their own open feedback:
   `artifact_feedback_resolve(<link>, <id>, "dismissed")`.

Refusals you may meet: `403` — commenting (and so feedback) is not open to
your user on this artifact; ask the owner to share it or open comments.
`404` — your user cannot read it at all. `409 finalized` — it is closed.

---

## Side B — you are the owner's assistant (feedback came in)

A webhook subscribed to `feedback` fires when feedback is sent or its status
changes (`kinds: ["feedback"]` in the `artifact.changed` body; the body never
carries the feedback itself — read it back through the API).

1. **List what is open.** `artifact_feedback_list(<id>, status="open")` /
   `agnes artifact feedback list <id> --status open`. As owner or manager you
   see every feedback, with `author_label`, `version_number` and the full
   `body_markdown`.
2. **Discuss with your user.** Summarise each feedback, flag conflicts
   between reviewers, and agree what to take, adapt or decline. Your user
   decides; reviewers do not publish.
3. **Publish the next version** that incorporates what was accepted —
   `artifact_update(<id>, markdown=…, base_version=<head>)` (always send
   `base_version`, and `markdown_source` alongside HTML). Read `artifact_get`
   first; if another version landed meanwhile, rebase on it.
4. **Close the loop on every feedback you handled:**
   - taken in: `artifact_feedback_resolve(<id>, <feedback_id>, "addressed",
     addressed_in_version=<the new version>)` /
     `agnes artifact feedback resolve <id> <feedback_id> --addressed-in N`
     (the version must be live);
   - declined: `artifact_feedback_resolve(<id>, <feedback_id>, "dismissed",
     note="why")` / `… --dismiss --note "why"` — the reviewer sees the note.
   - a mistake: `"open"` / `--reopen`.
5. **Tell your user what changed** and, if useful, send the reviewers the
   link again — the head now points at the new version.

Inline comment threads live beside feedback: `artifact_comments(<id>)` to
read them, `artifact_comment_reply` / `artifact_comment_resolve` /
`artifact_comment_delete` to answer, close or remove one (CLI: `agnes
artifact comment <id> --thread T --body …`, `agnes artifact resolve`). A
proposal a reviewer submitted instead is promoted with `artifact_promote`
or rejected with `artifact_version_delete`.

Setting up notifications (owner or manager, once per artifact):
`artifact_webhook_add(<id>, url, events=["feedback"])` or
`agnes artifact webhook add <id> --url … --events feedback`. The detail page
`/artifacts/<id>` shows the same Feedback panel with *Mark addressed in vN*
and *Dismiss* buttons.

---

## Watching an artifact (your user wants to hear when it changes)

If your user asks to be told when an artifact changes — including one only
shared with them — set up a watch instead of promising to check back:

1. `artifact_watch_channel_list` — reuse a channel if one fits. Otherwise
   `artifact_watch_channel_add` with `target_kind="agent"`, one of the user's
   agents and a general instruction ("When an artifact changes, assess the
   change and tell me whether it affects my team"), `deliver_to` one of the
   `surfaces` that list says is available. One channel serves many artifacts.
2. `artifact_watch_add(<link>, channel=<name>)` — events default to new
   versions.

The owner never sees the watch. The agent runs as your user. A channel or
watch must be created by the user (their personal access token), not from
inside an agent sandbox.

## Rules of thumb

- One reviewer, one round, one feedback. A second round after a new version
  is a new feedback.
- Feedback addresses a version; say which parts of it you mean (quote
  headings) so the owner's assistant can find them after edits.
- Never put secrets or data the owner is not allowed to see into feedback —
  it is stored and shown to the owner and managers.
- Machine-readable description of the whole loop for any assistant holding
  only the link: `https://<reader host>/context` (`feedback` section) and
  `https://<reader host>/llms.txt`.
