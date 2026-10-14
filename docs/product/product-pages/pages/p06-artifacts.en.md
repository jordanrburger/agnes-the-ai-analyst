# Publish and collaborate

**In Agnes:** Artifacts

Turn an answer, a report or a dashboard into a document with one stable link that the right people can read, comment on and come back to.

> **Status:** Admin turns on

**Requires:** set up by your operator (a separate reader address and document storage) · Postgres app-state

## Why it matters {#why}

Analysis often ends as a file: emailed, copied, edited, forwarded, until
nobody is sure which numbers are current or what was agreed.

An artifact is a document behind one link. Each improvement is a new version
behind the same link, readers comment on the passage they mean, decisions
are recorded next to the document, and charts can refresh from live data.

**Scenario.** A sales lead publishes a pipeline report Agnes wrote in chat,
shares it with Sales as Commenters and turns on live data. Managers comment;
Agnes folds one comment into version 2 after she approves. She records
"Targets accepted" as a decision and marks the document **Final**.

**Artifact or data app?** An artifact is a *document* that Agnes runs for
you: versions, roles, comments and decisions, and it can still hold
interactive charts, a form and live queries. Choose a
[data app](p07-data-apps) when you need an *application* with its own code,
its own multi-step workflow and its own stored records.
[Which should I use?](p00-front#which)

## What you can do {#can-do}

Badges describe each capability once Artifacts is on for your instance.

### Publishing

**Stable link** · Available — Publish HTML or Markdown from a chat, a
Library file or **New artifact**, served from its own reader address.

**Versions** · Available — Every publish is a new version. Editors pin the
one the link shows and compare any two side by side.

**Draft, Final and expiry** · Available — **Final** freezes the content and
can carry an expiry date; readers see an "Expires on" bar and the owner gets
a reminder. Expiry never removes access.

**Look and writing** · Available — A **design system** applies your colours,
fonts and components; a **content system** sets the sections of a document
type and the rules of a writing style.

**Covers and link previews** · Available — Each artifact has a cover image.
A public link without a password shows the cover, title and summary when
pasted into Slack, LinkedIn or Facebook.

### Sharing

**Groups and named people** · Available — Give a group or a person the role
**Reader**, **Commenter** or **Editor**, then choose who can open the link:
only them, everyone signed in, or a **public link** with an optional
password.

**Access requests** · Available — Someone without access can ask the owner,
who approves them as Reader or declines.

### Reviewing

**Comments** · Available — Comment on a selected passage or the whole
document; `@` mentions notify a colleague.

**Decisions** · Available — Record what was decided, by whom, for which
version. Agnes can suggest decisions; an Editor accepts them.

**Form answers** · Available — A built-in feedback form or survey saves each
answer as a comment, after the reader confirms what is sent.

**Watch** · Available — Hear about new versions and comments through one of
your agents or a URL.

**Ask Agnes** · Admin turns on — A chat beside the document; select a
passage or a chart and ask. Anything Agnes would write waits for your
approval. Requires web chat; an Editor turns it on per document.

### Live data

**Shared** · Available — Charts run named queries; everyone sees the same
numbers.

**Per reader** · Admin turns on — Each reader sees only their own rows. An
admin approves the author, and each version passes a security check first.

### Presenting and finding

**Slides** · Available — Present any document full screen and share a link
that opens straight into the presentation.

**Search and Knowledge map** · Available — Search covers text, summaries
and decisions; the **Knowledge map** shows which artifacts link to each
other.

**New artifacts list** · Admin turns on — Two alternative list designs that
users can try and vote on.

## How it looks {#looks}

```screenshot
path: /artifacts
state: list with 5+ artifacts of mixed status (draft, final), one shared with me, two with cover images
crop: list area only, without the rail
caption: Your artifacts and the ones shared with you, with status and owner.
```

```screenshot
path: /artifacts/<id>
state: detail page of a Final artifact, People & access open with one group as Commenter and one named person as Reader
crop: People & access section and the page header with Share and Copy link
caption: The owner decides who can open the link and which role each group or person gets.
```

```screenshot
path: <reader host>/p/<share_id>/review
state: a passage highlighted, a thread with two replies and an @mention, side panel filtered to Open
crop: document and side panel
caption: Readers comment on the exact passage; the author marks each comment addressed in a new version.
```

**Walkthrough.** Ask Agnes to turn your analysis into a one-page report and
click **Publish**. Open **Share**, add your team as Commenters and send the
link. On a comment, choose **Incorporate into a new version**; approve
Agnes's change and version 2 is published. When everyone agrees, set the
document to **Final** and record the outcome under **Decisions**.

## Who controls it {#controls}

| Who | What they decide |
|---|---|
| **Operator** | Turns Artifacts on: reader address, document storage, Postgres. Decides whether public links are allowed at all. |
| **Admin** | Turns on Ask Agnes and the new list, sets the default expiry reminder, approves live-data authors, transfers ownership. |
| **Owner** | Shares, makes the link public, sets a password, issues a new link, answers access requests, deletes. |
| **Editor** | Publishes versions, sets Draft or Final, handles comments and decisions. |
| **Commenter** | Reads and comments. |
| **Reader** | Reads; comments while comments are open to everyone. |
| **Public visitor** | Reads a public link. Cannot comment. |

Artifacts are the one place where you share with named people as well as
groups; elsewhere access goes people → groups → grants. Do not put secrets
or personal data in a public artifact: a password helps, but a link can be
forwarded.

---
*Below: for builders*

## How it works {#how}

```diagram
title: Publishing and reading an artifact
kind: flow
nodes: Author (chat, CLI, MCP, web); Agnes API; Postgres (artifacts, versions, comments, grants); Object store (document files); Reader host; Reader; Live-data runner; Analytics data
edges: Author -> Agnes API: publish version; Agnes API -> Postgres: metadata, roles; Agnes API -> Object store: built document; Reader -> Reader host: open link; Reader host -> Postgres: check role; Reader host -> Object store: fetch version; Reader host -> Live-data runner: named query; Live-data runner -> Analytics data: SELECT as service account or as reader
caption: One API writes versions; a separate, locked-down reader host serves them and runs live queries.
```

An **artifact** is the document's identity: owner, settings, sharing and
version history. Each **version** is one immutable built document. The
**head** is what the link serves: the newest version, or one an Editor
pinned. The link carries a **share id** that can be rotated without changing
the artifact.

The main Agnes address runs the REST API and the `/artifacts` pages; the
**reader host** (`artifacts.host`) serves documents. Author content there runs
in a sandbox with an opaque origin and reaches nothing on the network except
its own reader host's live-data routes. A signed-in reader is recognised
through a one-time handoff, because the reader host cannot see the main
session cookie. Metadata is in Postgres; files are in an S3-compatible or GCS
bucket, or on local disk. The `artifacts` switch is `editable=False`: the
operator sets the host and object store in `instance.yaml` and restarts.

**Live data.** A version can carry `queries.json`: named SELECT-only queries.
In `shared` mode they run under an admin-managed service account and a
snapshot is refreshed on a cadence. In `viewer` mode each query runs as the
reader, so row-level access policies apply to that person. Viewer mode is
served only while the version's author is in the **Artifact live-data
authors** group (or is an Admin), checked on every read, and after the
version's code review passes (automatic with a configured model, otherwise an
admin approves by hand).

**Switches and settings.** `artifacts.chat.enabled` (Ask Agnes, default off)
and `features.artifacts_list_preview` (default off) are editable in
`/admin/server-config`. An artifact holds at most 50 live versions by
default (`artifacts.limits.max_live_versions`); a publish past the cap is
refused with `409 retention_full` and a hint, never silently evicted.

**Comments, forms and agents.** A form answer is stored as a comment. The
document's code never holds a write credential; an Agnes-owned confirmation
window shows what will be sent. When Agnes chat reads an artifact, the text
and query results reach the model marked as untrusted content, and every
write waits for the user's approval.

## Build on it {#build}

### Example: publish, share and revise a report safely

**Prerequisites.** Artifacts is on; you are signed in with the CLI
(`agnes auth login --server https://<your-agnes>`); you have `q3-review.md`;
to look up a group id, a personal access token created at `/me/profile`
and exported as `AGNES_TOKEN`.

```bash
agnes artifact create --markdown q3-review.md --title "Q3 review"
```

Expected result: one line with the id and head version, then the reader link.

```text
id=<id> title='Q3 review' head_version=1
https://<reader-host>/p/<share_id>
```

`--group` takes a group id or `everyone`, not a group name (unlike
`agnes app share`). Look up the id among the groups you may share into
(your own groups; every group for an admin, who can also run
`agnes admin group list`):

```bash
curl -H "Authorization: Bearer $AGNES_TOKEN" https://<your-agnes>/api/sharing/groups
```

Expected result: a JSON list such as
`[{"id": "everyone", ..., "is_everyone": true}, {"id": "<sales-group-id>", "name": "Sales", "is_everyone": false}]`.

Share it with that group and one named person, then read the open comments:

```bash
agnes artifact share <id> --group <sales-group-id> --level commenter
agnes artifact share <id> --user someone@example.com --level reader
agnes artifact comments <id> --status open
```

Publish version 2, refusing to overwrite a version someone else published
in the meantime:

```bash
agnes artifact update <id> --markdown q3-review.md --base-version 1 \
    --require-head --summary "Q3 revenue by region, EMEA added."
```

Expected result: `v2 — live` and the reader link.

**Typical error.** If a colleague already published version 2, the command
exits with `Error: … (HTTP 409)` and the code `base_not_head`, naming the
current head. Re-read the latest version, merge your change and retry with
`--base-version` set to that head.

### Reference

Every action in the web UI has a REST route, a CLI command and an MCP tool.
Where a command takes `<id>`, the share id or the reader link works too.

**CLI** (`agnes artifact`, `agnes design-system`, `agnes content-system`):

```bash
agnes artifact create --markdown report.md --title "Q3 review" \
    --content-system agnes/data-report@2 --writing-style agnes/plain-language@1
agnes artifact comment-status <id> <thread_id> --addressed-in 4
agnes artifact decision add <id> "Budget accepted" --outcome accepted
agnes artifact settings <id> --status final --presentation start
agnes artifact settings <id> --chat
agnes artifact data-settings <id> --mode shared --identity <service-account-id>
agnes artifact cover set <id> cover.png
agnes artifact access-requests list
agnes artifact watch add <id> --channel "Policy watcher"
agnes content-system check agnes/plain-language@1 --markdown report.md --language en
```

**REST** (base `https://<your-agnes>`, header `Authorization: Bearer <PAT>`):

```bash
curl -X POST https://<your-agnes>/api/artifacts \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Q3 review", "markdown": "# Q3 review\n\nRevenue grew 8%."}'

curl -X POST https://<your-agnes>/api/artifacts/<id>/versions \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"markdown": "# Q3 review\n\nRevenue grew 9%.", "base_version": 1, "require_head": true}'
```

Other routes under `/api/artifacts/{id}`: `PATCH` (settings), `/visibility`,
`/password`, `/rotate-link`, `/head`, `/versions`, `/diff/{a}..{b}`,
`/comments`, `/decisions`, `/data-settings`, `/data`, `/webhooks`, `/cover`,
`/reads`. Access requests are under `/api/artifacts/access-requests`; sharing
under `/api/sharing/artifact/{id}`.

**MCP** (Agnes MCP connector): `artifact_create`, `artifact_update`,
`artifact_get`, `artifact_list`, `artifact_read`, `artifact_query`,
`artifact_share`, `artifact_comment`, `artifact_comments`,
`artifact_comment_status`, `artifact_decision_add`, `artifact_settings`,
`artifact_data_settings`, `artifact_set_cover`, `artifact_clear_cover`,
`artifact_watch_add`, `artifact_webhook_add`, `design_system_list`,
`content_system_check`.

**For agents on the reader host:** `/llms.txt`, `/skill` and `/agent`
describe how an assistant should read and comment on an artifact;
`/p/{share_id}/export/markdown` returns the document as Markdown.

## Extend it {#extend}

- **Design systems** — versioned bundles of tokens, guidance and components
  (`agnes design-system create`, `fork`, `version`), checked so components
  carry no executable content.
- **Content systems** — your own document types and writing styles, published
  to the Store and checked with `agnes content-system check`.
- **Live data bindings** — `data-agnes-query="<name>"` and
  `data-agnes-key="<row key>"`, or `Agnes.bind(element, name, key)`, so Ask
  Agnes can pick a chart's numbers.
- **Webhooks** — signed `artifact.changed` events for versions, comments,
  reads and expiry, up to 5 per artifact. The body carries no content; the
  receiver reads details through the API.
- **Watch channels** — route new versions and comments to one of your agents
  with a standing instruction, or to a URL.
- **Assistant skills** — the built-in `artifact-publisher` plugin (skills
  `artifact-publisher`, `artifact-live-data`, `artifact-collaboration`,
  `artifact-content-systems`) teaches Claude Code and other assistants to
  publish, review and wire live data.

## What's next {#next}

Designed, not available:

- **Guest proposals** — a person outside the instance submitting a proposed
  version through an invitation. No guest accounts exist today; outsiders
  read public links only.

## Learn more {#more}

- User guide: [Artifacts](/documentation/artifacts), [Notifications](/documentation/notifications), [Chats, files and sharing](/documentation/chats)
- [Which should I use?](p00-front#which) — chat, agent, artifact or data app
- [Chat with Agnes](p01-ask-agnes) — the chat that writes and publishes artifacts
- [Agents that work for you](p05-agents) — agents as watch channels and expiry reminders
- [Data apps](p07-data-apps) — when you need an application with its own runtime
- [Skills and plugins](p08-skills-and-plugins) — the `artifact-publisher` plugin and the Store
- [Connect your own tools](p09-your-tools) — MCP connector and CLI
- [Governance, privacy and cost](p10-governance) — access, audit, public-link policy
- [Technical deep dive](t-technical-deep-dive) — reader host, jobs, object store

<!-- sources: app/user_docs/artifacts.md, app/user_docs/artifacts-preview.md, app/user_docs/artifacts-filters.md, docs/artifacts.md (Enable the switch, Visibility and sharing, Live data, Companion chat, retention cap, Webhooks, Watches, Expiry reminders, Presenting, Design systems, MCP tools, CLI cheat sheet), config/instance.yaml.example (artifacts section: chat.enabled, limits.max_live_versions, external_access), app/switches.py (artifacts editable=False with lock_reason; artifacts_list_preview editable=True default off), app/instance_config.py (artifact_chat_enabled), app/api/artifacts.py (require_head, base_not_head), src/artifacts/errors.py, src/artifacts/service.py (reader_urls_for), src/artifacts/viewer_authors.py, src/repositories/artifacts_pg.py (artifact_user_grants), cli/commands/artifact.py (create/update/share output and flags), changelog.d/artifact-cover-images.md, app/api/mcp/foundation_tools.py, src/_builtin_marketplace/plugins/artifact-publisher, docs/product/product-pages/REVISION-1.md -->
