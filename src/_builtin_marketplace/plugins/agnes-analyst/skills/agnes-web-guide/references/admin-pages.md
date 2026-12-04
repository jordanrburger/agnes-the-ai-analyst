# Admin pages

Admin-only (the rail shows the Admin row only to admins). Organized exactly
like the admin sidebar: Overview, then the MANAGE sections (People, Data, Access,
Improvement), then the three MAINTAIN sections. When a non-admin needs one of these, tell them to
ask their admin and name the page. The one exception is the Improvement page
(`/admin/improvement`): a memory curator who is not an admin opens its
Review, Corporate memory and Conflicts tabs from the Improvement row in the main menu or the
"Review proposals" link on `/memory`.

- `/admin` — Overview: the admin dashboard — what needs attention (failing
  syncs, pending submissions, signals), not a menu.

## Manage

### People

- `/admin/users` — accounts: who has signed in, their groups, per-user
  detail pages (where an admin can also edit the person's display name).
- `/admin/tokens` — API tokens (PATs) across the instance.
- `/admin/artifact-handover` — Artifact handover: deactivated people who
  still own artifacts, with how many each owns. Open one to see what a move
  changes for each artifact (live data, workflows, pins) and hand over all or
  some of them to one active person; the result is listed per artifact.
- `/admin/artifact-data-approvals` — Data approvals (only where the
  `artifact_data_approvals` switch is on): who an admin allowed the live data
  of which artifact, whether it still holds and why not, and revoking it.
- `/admin/service-accounts/{id}` — one service account (when service
  accounts for automations is on; its name on `/admin/users` opens it): owner
  group, purpose, its groups and grants, and its tokens with what each can do
  and when it expires. Edit, deactivate, mint a token (read-only by default)
  and revoke one here.
- `/admin/directory` — **Directory**: where people sit in the company. The
  sources imported into the directory, the correction reports people sent to
  apply or decline, and the agents without an active owner to transfer to
  their backup or their owner's manager. Only with the People section on.

### Data

One page with tabs, in pipeline order — where data comes in, what there is,
who receives it:

- `/admin/data-sources` — connected sources and their sync status; each
  source card's SYNC cell links to the run log.
- `/admin/tables` — the table registry: register a table, set its query
  mode and schedule. "How do I add a table?" lands here (or
  `POST /api/admin/register-table`).
- `/admin/data-packages` — bundle tables into packages and grant them to
  groups; this is what fills analysts' stacks.
- `/admin/brain` — the Brain at a glance for admins: health (Brain Score,
  what waits for a person, conversations analysed, Brain used in answers)
  and a map of every Brain page, admin pages included, under its part.
  Shown when the `brain_home` switch is on.
- `/admin/semantic-layer` — the instance-wide metric/glossary registry, and
  whether what was imported is complete and healthy: coverage, health
  checks, mutes, feedback.
- `/admin/semantic-sources` — where the semantic model comes FROM, upstream
  of `/admin/semantic-layer`: register a git / upload / connection source
  (any adapter — native, Keboola, Snowflake, Databricks), sync one now,
  remove one.
- `/admin/sync` — sync status dashboard: per-table extraction state and a
  manual trigger (reached from the SYNC cell on `/admin/data-sources`).
- `/admin/extraction` — the SharePoint extraction FLEET dashboard: one row
  per connection's crawl + facts pass — phase, files done/seen, a derived
  files/min, facts done/pending, token spend, estimated cost, and a "stuck?"
  flag on a checkpoint stale past 10 minutes. Defaults to connections with a
  run active right now; `?all=1` shows every connection (reached from the
  *All connections* button in a SharePoint source card's Run row on
  `/admin/data-sources`).

### Access

- `/admin/access/resources` — Access by resource: every grantable thing with
  the groups that hold it; open one to change a group's tier, revoke a grant
  or share it with more groups.
- `/admin/access/people` — Access by person: pick a person to see the groups
  they are in and everything those groups let them use, with the group each
  one comes through. **View as them** opens the product read-only as that
  person; exiting returns to the same person here.
- `/admin/access` — the groups workspace: members and grants side by side.
  A person's page (`/admin/users/<id>`) answers "what
  exactly does this user see?". The by-resource view now lives at
  `/admin/access/resources` (above) and lists every
  grantable thing on the instance including *Collections* and *Files in
  collections* — each naming its owner and, for a collection, its file count,
  so "what files exist here and whose are they" is answerable without opening
  any of them. Names, formats and sizes only; nothing on this page shows file
  contents. Its **View a page as them** button goes one step further and
  opens {{ brand }} with that person's access, read-only, behind a banner with a
  one-click exit — every write is refused while it is on, and it never
  confers admin authority (viewing as another admin included).

### Improvement

- `/admin/improvement` — the Improvement page, where reviewers work the
  Improvement Loop. Memory curators who are not admins get an Improvement row in the main menu
  (and the "Review proposals" link on `/memory`). It needs `corporate_memory_v2.enabled`
  and the Postgres app-state backend; otherwise there is no menu row and it
  redirects home. Its tabs:
  - Review (`/admin/improvement`): open, applied and rejected proposals. Each
    row shows what is proposed (the statement), why (the signal kind and how
    many people and conversations support it), who it is shared with (from
    its audience and the groups its domains are shared with; "Admins only"
    when a domain is shared with nobody), the check result in plain words
    (not checked yet, checking, passed, failed, couldn't check with the
    reason, stopped) and the next step. Each
    proposal (`/admin/improvement/proposals/<id>`) is edited and approved, or
    rejected, there; an admin can also move a semantic-layer proposal to
    memory.
  - Corporate memory (`/admin/improvement/items`): every approved item with
    who it is shared with, its revisions, evidence, checks and the chat
    conversations that used it; retire one from its page. An empty domain
    says how many proposals in it are waiting in Review. Memory domains are
    shared with groups on `/admin/access` and created, edited, deleted and
    restored with `agnes admin memory-domain`; there is no admin page for a
    domain. Opening a domain from the Memory page (`/memory`) shows a person
    what they receive from it.
  - Conflicts (`/admin/improvement/conflicts`): proposals that settle a
    disagreement between items.
  - Source gaps (`/admin/improvement/source-gaps`, admins only): open
    semantic-layer proposals and the annotations already written.
  - Data requests (`/admin/improvement/data-requests`, admins only, when Can't-Answer
    Reports are on): data that is not in {{ brand }}, one request per missing thing,
    gathered from what agents reported when they could not answer. Resolve one
    as added, a duplicate or declined.
  - Open questions (`/admin/improvement/questions`, admins only): what people
    needed the organisation to have decided, grouped from conversations. An
    answer goes to Review as a proposal after the next improvement run; a
    dismissed question comes back when someone new asks it.
  - Loop health (`/admin/improvement/health`, admins only): whether each
    corporate-memory job runs, what memory checks cost against the daily
    budget, the memory signals arriving, how many signal references found in
    conversations were stored or dropped (and why), how reviewers judged each
    kind of signal, and whether retrieval is on the lexical fallback.
  - Impact (`/admin/improvement/impact`, admins only): proposals created and
    approved, the share their memory checks verified, items delivered, and the
    success rate of chat and analyst conversations an item reached beside ones
    none reached (in the same Topics when topic clustering has an active run),
    per Conversation Theme, Category and Topic. This is not a measure of effect:
    who an item reaches isn't random.
  - There are five tabs: Conflicts is Review filtered on the Resolve conflict action (an Items involved
    column appears), and Loop health and Impact are one Health & impact tab
    (`/admin/improvement/health`, "Is it running" and "Is it helping"). The
    old Conflicts and Impact paths redirect there.
  - Topic Findings (`/admin/improvement/findings`, admins only, while
    session analysis is on): the Conversation Topics and
    Categories a daily check found with low success, recurring missing
    knowledge or repeated teaching, open ones apart from closed ones. Dismiss
    one from its row; a finding closes itself once its condition stays clear
    for a full window. It also lists
    named agents with low success on the same Topics too, each with whether it
    qualifies for an Instruction Proposal. `agnes admin session-analysis
    findings list|dismiss` does the same from the CLI.
  - Skill proposals (on the Improvement list, admins only, while
    `session_analysis.skill_proposals.enabled` is on): skills drafted from a
    low-success Topic Finding whose failures are procedural, marked Skill.
    They are never applied automatically; for now an admin reads the draft
    and can only reject it. The Skill column on Topic Findings says what was
    decided for each Topic and why.
  The same work is in the CLI as `agnes admin memory
  proposals|items|questions|pipeline|impact`.

## Maintain

### Content

- `/admin/marketplaces` — register/sync the marketplace repositories the
  instance ingests.
- `/admin/store` — store moderation: approve or reject published items. Hidden
  by default (`features.store_moderation_enabled`); redirects home when off.
- `/admin/store/submissions` — community submissions queue.
- `/admin/apps` — every app on the instance, whoever owns it, with its state, last
  use and opens. A row's menu moves the app to another owner (it must then be
  redeployed) or deletes it, with a choice to delete the tables it collected;
  Remove unused apps previews and deletes apps nobody has used for a while.
- `/admin/agents` — every agent people have built, whoever owns it: owner,
  how much of the owner's access it reaches, which groups can use it and
  whether agent tokens are still live for it. Flags agents whose owner has
  left; an admin can revoke an agent's tokens or delete it from here.
  The Requests tab (`/admin/agents/requests`) lists agent share requests
  waiting for a decision (Approve, or Decline with an optional reason); items
  leave it once decided. An agent with a waiting request shows a "Share
  pending" chip that leads there.
- `/admin/service-workflows` — what runs for the whole instance: the service
  workflows (each with its last and next run; New service workflow creates
  one) and, read-only, {{ brand }}'s built-in jobs grouped by area with their
  schedule and last run (a failed one is marked and links to its Inbox
  alert). A service workflow opens at `/admin/service-workflows/{id}`.
- `/admin/store/lint` — advisory quality findings on published skills (body
  size, weak trigger phrasing, likely duplicates). Never blocks publication.
  No sidebar row — reached from the Submissions queue's toolbar.
- `/admin/issues` — the "Report a problem" queue across every reporter:
  filter by status, open a report to see its auto-captured context and
  screenshot, reply, and Resolve with an optional note. Requires the
  Postgres app-state backend (issue reports are a Postgres-only table
  pair) — no sidebar row and the page redirects home on a DuckDB-backed
  instance.
  While the `issue_triage` switch is on, its menu opens **Issue triage**:
  each responder's open reports and how long the oldest has waited, the
  reports waiting for triage, and how often triage was unsure or failed
  over the last 7 days.
- `/admin/issues/connectors`: Issue Connectors, each one with its status,
  settings, when it last read its feed and events not yet posted. **New Issue Connector**
  creates one and shows its token once; a row's menu edits its settings,
  rotates its token (earlier tokens stop working), resumes filing and
  resyncs it. Shown wherever `/admin/issues` is.
Four pages in this section are **hidden by default** — they redirect home and
have no sidebar row unless the instance turned them back on, so do not send
anyone to one without checking `/admin/server-config` first. Each is one flag
(the pages themselves are intact):

- `/admin/studio` and `/admin/studio/suggestions` — the Studio authoring
  surface and its moderation queue (`studio.enabled`). The Library's builders
  (`/library` → "+ New") do the same authoring jobs; go there instead.
- `/admin/knowledge-digests` — the maintained-digests page
  (`features.knowledge_digests_enabled`). Only the PAGE is hidden: `agnes admin
  digest` and the nightly digest job keep working, so an instance can be
  running digests with nothing to show for it here.
- `/admin/news` — author the in-app news (`features.news_enabled`, which also
  hides the `/news` reader).
- `/admin/contribute-skill` — publish a pasted SKILL.md into the instance's own
  marketplace (`features.contribute_skill_enabled`). The Library's skill
  builder is the supported path.

### Instance

- `/admin/server-config` — Instance settings: branding, sign-in, feature
  switches, caps and providers.
- `/admin/database` — app-state database backend status and the
  DuckDB↔Postgres migration controls. No sidebar row: reached from the command
  palette (`g d`) or from the DuckDB-only notices that link it in context.
- `/admin/prompts` — the managed prompts (install, workspace CLAUDE.md,
  facts extraction) AND, on its "Template repository" tab
  (`/admin/prompts?tab=repo`), the Git repo every chat/analyst workspace is
  initialized from. One page: a prompt can bind to a file in that repo, so
  the repo and the prompts that read it are the same job.
- `/admin/datasource-credentials` — instance secrets for data sources.
- `/wallet` — the Agent Wallet for finance (Admins, Agent Wallet grant
  holders and Finance Readers, `wallet` switch on). Each section has its own
  address under /wallet, linked from the section bar at the top: Overview
  (balance, pending and available to spend, the attention queue of live
  conditions and notices to acknowledge or resolve, the spend trend, top
  spenders, and funding with a QR code of the wallet address), Purchases
  (Wallet Purchases with filters and a CSV export; each purchase has its own
  page at `/wallet/purchases/<purchase id>`), Reconciliation (ledger against
  the chain, unreconciled differences), Allowances (Spending Allowances with
  utilisation against each limit; each person has a page at
  `/wallet/allowances/<user id>`), Mandates (agent Mandates and their usage;
  each mandate has a page at `/wallet/mandates/<mandate id>`), Merchants
  (merchant limits or block; each merchant has a page at
  `/wallet/merchants/<merchant id>`), Access (purchased access), Notices (the
  notice history) and Settings (freeze/unfreeze, resume reconciliation,
  funding, and each person's own notice email setting). Send the user
  straight to the section or record they need.
- `/admin/mcp-sources` — external MCP servers offered to users, and
  per-tool grants. "+ Connect an MCP server" opens a catalog of popular
  servers, connects the one picked, reads its tool list, and grants it in one
  pass; a server that is not listed is added by URL from the catalog's footer. A saved source with `auth_method=oauth`
  needs one more step on its own detail page before any analyst can connect
  their own account: an admin registers the OAuth client there (auto-discovery
  or manual entry for a server without dynamic client registration).
- `/admin/linked-apps` — apps a connected MCP server lists, catalogued into
  the Library and granted to groups. The same three steps are offered while
  connecting the server; this is the door for one connected earlier.

### Activity

- `/admin/activity` — the audit log; also the cross-source "what failed
  today?" view.
- `/admin/telemetry` — usage telemetry, query telemetry and the LLM cost table (every workload, priced at write time). With the telemetry health switch on, its menu opens the Telemetry health page: whether session telemetry was refused, how close the receiver is to its limit, how far the reports are behind and who is covered.
- `/admin/sessions` — session transcripts, with tokens, cost and the
  session-analysis Outcome per session, and filters for surface (Claude Code
  vs exported web chat) and outcome. The Outcome chip opens the full analysis;
  it needs the Postgres app-state backend and is hidden without it. The search
  box reads the transcripts themselves (and the analysis summaries), on demand
  and bounded — it says how much of the window it actually read. The Review
  column is the human side: tags, a note, a reviewed/needs-review state and a
  good/bad call, with a queue fed by the analysis pipeline's own flags. A
  filter set can be saved by name and re-applied from the Saved view control.
- `/admin/chat` — web-chat session transcripts.
- `/admin/app-usage` — the Apps tab of the Activity center: how often each app was
  opened, by how many different people, and when it was last opened, for a window
  of today (since midnight UTC) to 365 days, with search, an owner and an opened filter and ordering.
  Counts only, no names. Hidden until the app opens switch is on; answers 404 while
  it is off.
- `/admin/adoption` — adoption overview per user.
- `/admin/artifacts` — the Artifacts tab of the Activity center: how artifacts are
  used, exposed, read and rendered (tabs Attention, Usage, Exposure, Live data,
  Reading, Services over a 7, 30 or 90 day window). Owners, sizes and counts, never
  content. The admin can turn off one artifact's public link and retry failed
  previews there, each with a reason. Shown while Artifacts is on.
- `/admin/session-analysis` — conversation facet analysis: task categories,
  why conversations failed, sentiment, and success rate across both the
  chat and analyst corpora. On by default; an admin can turn it off (`session_analysis.enabled`).

## API documentation (sidebar footer)

- `/documentation/api` — the API guide.
- `/docs` — interactive Swagger.
- `/redoc` — the ReDoc reference.
