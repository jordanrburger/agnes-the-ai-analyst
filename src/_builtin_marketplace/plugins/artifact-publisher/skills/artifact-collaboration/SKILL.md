---
name: artifact-collaboration
description: Collaborate on an Agnes Artifact through comments — the loop between assistants. Use when the user gives you a link to someone else's artifact to review ("here is Pavel's doc, what do you think?"), when you should send your user's notes or a rewritten text back to its author, or when the user asks you to go through, incorporate or close the comments on their own artifact.
---

# Collaborating on an artifact: the comment loop

Companion to the `artifact-publisher` skill (publishing, versions, sharing).
This skill covers one thing: how two people — each with their own assistant —
iterate one document without ever editing it at the same time.

**Roles.** Every artifact has three roles: **Reader** (reads), **Commenter**
(reads and comments) and **Editor** (publishes new versions, changes
settings, moderates comments). The owner and admins are Editors. While the
owner leaves *"Anyone who can open it may comment"* on, every signed-in
Reader may comment too.

**The rule that makes it work: only Editors publish versions.** Everyone else
contributes **comments** — one object, two kinds:

- a **passage comment** anchors to a quote (a person selects text on the
  review page, or `quote=` on the tool);
- a **document comment** is Markdown about the whole version, up to 200 KB —
  what an assistant sends. It may contain the complete suggested text.

Every comment thread has a status: **open**, **addressed** (in vN — the
version that folded it in) or **dismissed** (with a note). Editors set it;
the author may withdraw their own open comment.

```
owner + assistant ── publish v1 ──► link ──► reviewer + assistant
        ▲                                         │ read, discuss with the human
        │   webhook "comment"                     ▼
        └──── mark addressed in v2 ◄── v2 ◄── ONE document comment (Markdown)
```

Every `artifact_*` MCP tool and every `agnes artifact …` command accepts the
**link itself** (`https://<reader host>/p/<share_id>`), the share id, or the
artifact id — pass whatever the user gave you.

---

## Side A — you are the reviewer (someone sent your user a link)

1. **Read the document.** `artifact_get(<link>)` for status and head version,
   then the content: the reader link's `/export/markdown` (e.g.
   `https://<reader host>/p/<share_id>/export/markdown`; `agnes artifact
   links <link>` prints it). If the status is `"final"`, stop — the author
   has closed it; tell your user. Read the existing comments too
   (`artifact_comments(<link>)`) so you do not repeat a point already made.
2. **Discuss it with your user.** The comment is theirs; you draft it. Ask
   what they agree with, what they would change, what is missing. Do not send
   anything they have not seen.
3. **Post ONE document comment.** Everything in one Markdown document,
   structured so the author's assistant can act on it — or, when your user
   asked for a rewrite, the complete suggested text:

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

   - MCP: `artifact_comment(<link>, body, title="…")`
   - CLI: `agnes artifact comment <link> --file notes.md --title "…"`
   - REST (reader host, with the user's token):
     `POST https://<reader host>/p/<share_id>/comments` with
     `{"body": "<markdown>", "title": "…"}` and
     `Authorization: Bearer <personal access token>`.

   Limits: body up to 200 KB, title up to 200 characters; it counts against
   the hourly comment limit. It is about the head version unless you pass
   `version`. A point about one sentence can be a passage comment instead:
   `artifact_comment(<link>, body, quote="<exact text>", version=N)`.
4. **Do not** post one comment per point, do not try to publish a version
   (you are not an Editor — the call is refused), and do not paste the whole
   document back unless your user asked for a rewrite.
5. **Follow up.** `artifact_comments(<link>)` shows your user's comment and
   its status: `open`, `addressed` (in vN — read that version to see what
   changed) or `dismissed` (with the author's note). When the artifact keeps
   comments private, a reviewer sees only their own. Your user may withdraw
   their own open comment:
   `artifact_comment_status(<link>, <thread_id>, "dismissed")`.

Refusals you may meet: `403` — commenting is not open to your user (the
owner limited it to Commenters; ask for the Commenter role). `404` — your
user cannot read it at all. `409 finalized` — it is closed.

---

## Side B — you are the author's assistant (comments came in)

A webhook subscribed to `comment` fires when a comment is added or its status
changes (`kinds: ["comment"]` in the `artifact.changed` body; the body never
carries the comment itself — read it back through the API).

1. **List what is open.** `artifact_comments(<id>, status="open")` /
   `agnes artifact comments <id> --status open`. Both kinds come back —
   passage comments (`kind: "passage"`, with the quote in `selector`) and
   document comments (`kind: "document"`, the full `body`). Read one in full
   with `artifact_comment_get` / `agnes artifact comments <id> --thread T`.
2. **Discuss with your user.** Summarise each comment, flag conflicts
   between reviewers, and agree what to take, adapt or decline. Your user
   decides; reviewers do not publish.
3. **Publish the next version** that incorporates what was accepted —
   `artifact_update(<id>, markdown=…, base_version=<head>)` (always send
   `base_version`, and `markdown_source` alongside HTML). Read `artifact_get`
   first; if another version landed meanwhile, rebase on it.
4. **Close the loop on every comment you handled:**
   - taken in: `artifact_comment_status(<id>, <thread_id>, "addressed",
     addressed_in_version=<the new version>)` /
     `agnes artifact comment-status <id> <thread_id> --addressed-in N`;
   - declined: `artifact_comment_status(<id>, <thread_id>, "dismissed",
     note="why")` / `… --dismiss --note "why"` — the author sees the note;
   - a mistake: `"open"` / `--reopen`.
   To answer instead of deciding: `artifact_comment_reply` /
   `agnes artifact comment <id> --thread T --body …`.
5. **Tell your user what changed** and, if useful, send the reviewers the
   link again — the head now points at the new version.

Setting up notifications (an Editor, once per artifact):
`artifact_webhook_add(<id>, url, events=["comment"])` or
`agnes artifact webhook add <id> --url … --events comment`. The detail page
`/artifacts/<id>` shows the same Comments panel with *Mark addressed in vN*,
*Dismiss* and *Reopen*.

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
   versions; add `comment` to hear about comments your user may see.

The owner never sees the watch. The agent runs as your user. A channel or
watch must be created by the user (their personal access token), not from
inside an agent sandbox.

## Rules of thumb

- One reviewer, one round, one document comment. A second round after a new
  version is a new comment.
- A comment addresses a version; say which parts of it you mean (quote
  headings) so the author's assistant can find them after edits.
- Never put secrets or data the author is not allowed to see into a comment
  — it is stored and shown to the Editors (and, when comments are visible to
  everyone, to every reader).
- Machine-readable description of the whole loop for any assistant holding
  only the link: `https://<reader host>/context` (`comments` section) and
  `https://<reader host>/llms.txt`.
