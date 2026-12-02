# Data reach beyond the source's rules: webhook runs, channel answers, admin (2026-11-19)

Ticket: TEAG-1706. Source issue: #4063 (the parts that are not about memory; memory is TEAG-460).
Earlier analysis: `docs/superpowers/specs/2026-10-22-data-reach-posture.md` on branch
`docs/data-reach-posture`. This document replaces its sections on cases 1, 2 and 3 and keeps its rule
names (P1 to P7).

Code references were read on `origin/main` at `9717cab99a`. Line numbers move; find the code by name.

## 1. Intent

Three features let a person read data that the source's own rules would hide from them:

1. A run started by an inbound webhook acts with the agent owner's access on text the owner did not
   write. That text can steer the run into copying data somewhere others can read.
2. A bot answer in a Slack or Teams channel is built from the access of the person who mentioned the
   bot, and the whole channel reads it.
3. An admin reads every table row and every document, whatever the row policy or the SharePoint
   permission says, and the read leaves no mark.

A customer must be able to give Agnes to people who must not see sensitive data. Today we cannot
tell them it is safe. After this work we can say, per instance, what is closed by the product and
what depends on a setting.

## 2. Goals, non-goals, anti-goals

**Goals**

- A webhook run changes nothing outside its own session and sends nothing off the instance. It can
  read, and it can report to its owner.
- A channel answer never contains data that is limited to certain people.
- An admin's read past a row policy or a document permission is either impossible or an explicit,
  recorded grant. Every such read is marked in the audit log.
- One checklist tells an operator whether an instance's settings expose anything (section 8).

**Non-goals**

- Memory (cases 4, 6, 7, 8 of #4063): TEAG-460.
- A continued chat after access was lost (case 5). It needs a record of which tables a turn read,
  which TEAG-460 builds. It moves there.
- A shared agent's owner reading callers' sessions and notes (L1 to L4 of the earlier analysis). It
  belongs to the Agents domain and gets its own ticket.
- Copies saved to the Library or published as artifacts (case 9). Already decided: the person who
  publishes is accountable.
- A per-trigger declared data scope. Possible later; nothing here blocks it.
- Chat Channels (the in-app feature behind `chat_channels`). They already follow the group rule.

**Anti-goals** (a failure even if it technically works)

- A webhook run still writes to a shared place through a side door: a standing approval, an approval
  level, the kai engine's own allow list, the `agnes` CLI inside the sandbox, or a web request.
- A channel answer leaks restricted data through a resource type the rule forgot.
- The channel rule or the webhook rule gets a switch an admin can turn off.
- An admin regains the bypass by joining a group or editing a setting without a record.

## 3. Constraints

- Tables and SharePoint documents follow one rule (#4063, constraint). Every change below goes
  through the shared seams, not per source: `resolve_human_caller` (`app/auth/human_caller.py`),
  `admin_reach` (`app/auth/elevation.py`), the session origin (`src/source_access/session_origin.py`).
- The session origin is already stored (`chat_sessions.origin`): `webhook`, `schedule`,
  `slack_thread`, `slack_routed`, `teams_thread` and others. The channel rule hangs on it. The
  webhook rule cannot hang on it alone: a task opened by a webhook run continues in later runs
  stored as `schedule` (5.1).
- The Slack bot has no permission to list channel members, so the product cannot compare members
  with access. No new Slack permission is requested.
- No schema migration is expected, with one possible exception: the mark that travels with a task
  in part A. A new right is a `CAPABILITY` resource type like `transcript_access`, which needed
  none.
- Repository rules apply: Postgres-only app state, every route keeps its authorization and audit
  posture, user-visible words come from `GLOSSARY.md`, user docs change in the same PR, one
  changelog fragment per PR, no new environment variable.

## 4. Approaches

### 4.1 Webhook runs

| | Approach | Trade-off |
|---|---|---|
| a | The trigger declares a data scope the owner approved | The right long-term shape, but new schema, new UI and a migration of existing triggers |
| **b** | **The run reads as today but writes and sends nothing without its owner** | **No schema. Some trigger uses that fetch from the web stop working** |
| c | Keep today's behaviour, documented | Leaves the leak; inbound triggers stay locked off for good |

Chosen: **b**. It closes the leak with the origin that is already stored, and it does not block (a)
later. Decided on 2026-11-19 by the owner of technical direction as "a run started by outside text can
read but writes nothing shared without the owner".

### 4.2 Channel answers

| | Approach | Trade-off |
|---|---|---|
| **a** | **Hard rule: a channel answer uses only data that is not limited to certain people and that everyone on the instance may read** | **One sentence a customer understands. Where the Everyone group holds no data, the bot stops answering data questions in channels** |
| b | Answer privately, with a button to post it to the channel | Keeps the bot useful, but new UI in two bots and it relies on each person's judgement |
| c | Keep the notice | Leaves the leak |

Chosen: **a**, decided on 2026-11-19 by the owner of technical direction.

### 4.3 Admin reads of tables and documents

| | Approach | Trade-off |
|---|---|---|
| **a** | **In super admin mode the bypass needs a third right, granted explicitly** | **Reuses the rights mechanism from #5252. Applies only where the operator turned super admin mode on** |
| b | Break glass: a timed elevation with a reason | A new mechanism next to the one that exists |
| c | Only a super admin has the bypass | Gives the bypass to the operator, who is often the person not entitled to the data |
| d | Keep today's behaviour, documented | Leaves the gap |

Chosen: **a**, decided on 2026-11-19 by the owner of technical direction.

## 5. Design

### 5.1 Part A: webhook runs (Agents domain)

**Which runs.** A run is *started by outside text* when

- its session origin is `webhook`, or
- its session origin is `artifact_watch`: the prompt carries titles and diffs other people wrote
  (`src/artifacts/watches.py`), and the run acts as the watching person with their agent's
  approvals. Included (section 9), or
- it continues a task that such a run opened. `task_continue`, `task_wait` and `ask_contact` end in
  a later run started by `dispatch_task` (`src/agent_tasks/commands.py`). That run is stored with
  origin `schedule`, gets the first run's prompt as its own, and today would have the owner's
  standing approvals. The restriction therefore travels with the task.

**Rule.** In a run started by outside text:

1. **No card is answered for the run.** A standing tool approval and an approval level do not apply.
   Seam: `ChatManager._auto_allow_if_approved` and `_unattended_level_grant`
   (`app/chat/manager.py`). Every tool that needs a card is then denied as unattended, as today for
   an agent with no approvals.
2. **The tools that run without a card shrink to reporting and task handling.** Of `_POSTING_TOOLS`
   (`app/chat/runner.py`) these stay: `post_to_conversation`, `task_continue`, `task_wait`,
   `agent_task_list`, `ask_contact` and the read-only ones (`*_get`, `*_list`). Everything else in
   that list is refused: schedules, settings, agent creation, standing instructions, channel
   replies, hand-off to another agent, secret offers. The refusal lives on the server route each tool
   mirrors, not only in the runner, because the runner is inside the sandbox.
3. **Agent memory is not written.** `write_memory` and `POST /sessions/{id}/memories`
   (`app/api/agent_memory.py`) refuse with a reason the run can report to its owner. Automatic
   capture skips these sessions (`capturing_agent`, `src/corporate_memory/agent_capture.py`).
4. **Nothing is sent off the instance.** `WebFetch`, `WebSearch` and every tool of an outside MCP
   server are refused, also when the tool is marked read-only: the address or the query can carry
   data out. The wallet tools that run without a card under the owner's mandate (`paid_fetch`,
   `wallet_buy_access`, `apify_call_actor`; `_MANDATE_AUTHORIZED_TOOLS` in `app/chat/runner.py`)
   are refused too: they send a request out and spend money.
5. **The kai engine follows the same rule.** `mcp__host__remember` and passthrough tools marked
   non-mutating are refused in these sessions (`app/chat/kai_engine_provider.py`).

**Calls made by the author of this document, not yet confirmed:**

- `ask_contact` stays, because the owner chose the contacts. The question text is written by the
  model, so a steered run can put data into it. Accepted and documented.
- Agent memory is refused, not stored as a proposal. Agent notes have no pending state today; adding
  one is more than this fix needs.
- Rule 4 is stricter than the 2026-10-22 analysis proposed. It costs triggers that look something up
  on the web. Without it the leak named in #4063 ("an outbound tool call") stays open.
- Scheduled runs and "Run now" do not change. The owner wrote the prompt and gave each approval on
  purpose. A scheduled run that fetches a web page and holds a standing approval is the remaining
  risk; it is documented in `docs/agents.md` and in the user docs for schedules.
- The wallet tools are refused although the owner set a mandate. A mandate says how much the agent
  may spend, not that text from outside may decide what it buys.
- No rollout switch and no kill switch. Inbound triggers are off by default and locked to the
  operator, so no instance changes behaviour by upgrading unless it already runs triggers. An
  instance that uses artifact watches does change: such a run keeps reading and reporting to its
  person, and loses standing approvals and web access.

**Left to the builder**

- Where one predicate for "this run was started by outside text" lives, how `ChatManager` reads it
  for a live session, and how the mark travels from the first run to the later runs of its task.
  If the mark needs a column, that is the one migration of this work; report it before queueing.
- Workflow agent steps are sent with an origin that is not in `ORIGINS` and is stored as `unknown`
  (`src/workflows/agent_steps.py`), and a workflow can start from a webhook or a Jira event
  (`app/api/workflow_triggers.py`). Check whether the event's text reaches a step's prompt and
  whether action mode already limits the step's tools. Record the answer in the PR description.
  Workflows stay out of part A (section 9).
- Which of the refused tools already refuse an unattended session on the server (commit
  `f67a308393` did part of this); add only what is missing.
- Whether the sandbox itself can reach the network (Bash, `curl`) or call a write route with the
  session token through the `agnes` CLI. The goal covers both. If the sandbox has open egress and
  closing it is larger than this PR, close the write routes here and record the egress in the PR
  description.

### 5.2 Part B: channel answers

**Rule.** In a session whose origin is `slack_thread`, `slack_routed` or `teams_thread`, the session
reads an item only if all of these hold:

- the person who mentioned the bot can read it (today's rule);
- in a channel bound to an agent, the agent's scope includes it (today's rule);
- it is not limited to certain people: the table has no row policy, and the collection is not a
  SharePoint collection read in `document` mode. Chat Channels have a close test, `POLICY_OPEN`
  (`src/repositories/chat_channels_pg.py`), but it treats every collection that holds a SharePoint
  file as restricted, whatever the read mode. Here a SharePoint collection in `collection` mode
  that Everyone is granted stays usable: every Agnes user can read it anyway;
- the Everyone group can read it: a grant held by the Everyone group, an everyone-scope grant, or a
  package that carries it.

Direct messages and `/agnes` do not change.

**Seam.** The token of a channel session is resolved in `resolve_token_to_user`
(`app/auth/pat_resolver.py`). A bound channel already gets an `AgentPrincipal` whose `intersection`
is agent ∩ caller. An unbound channel gets a plain user dict. Both need the two new conditions in
the same place, so every reach check narrows at once. Chat Channels compute a similar intersection
(`merge_intersection`, `src/chat_channels/rules.py`), but it works from member ids and a channel's
declared scope and covers only tables and collections, so it cannot be reused as it is. The
Everyone reach is a new, small computation over the grants repository
(`list_for_groups(..., include_everyone=True)`, `src/repositories/resource_grants_pg.py`).

**What the person sees.** When a question needs data the channel cannot use, the bot says so in the
thread and offers a direct message: "That data is limited to certain people, so I can't use it in a
channel. Ask me in a direct message." The model learns this from the tool refusal hint, the pattern
`session_origin.py` already uses for refused origins. The notice `_notify_policied_scope`
(`services/slack_bot/events.py`) changes from "everyone in this channel can read it" to the new
rule. `_SLACK_ROUTED_HINT`, which wrongly says a routed thread answers as the agent's owner, is
corrected.

**Calls made by the author of this document, not yet confirmed:**

- A table with a row policy is out entirely, not filtered to the Everyone slice. A slice that fits
  nobody in particular is harder to explain than "not in channels".
- A channel may contain people who are not Agnes users (guests). The admin who enables a channel
  (an Everyone grant on the `slack_channel` resource) is accountable that its members may read what
  everyone on the instance reads. Documented.
- No switch. It is a security fix. The changelog entry says plainly that channel answers on
  restricted or not-shared data stop, and what an admin does about it: grant the data to Everyone,
  or people ask in a direct message.
- An open thread from before the upgrade keeps its earlier answers in context. Those answers were
  already public in that thread; nothing is done about them.

**Left to the builder**

- The exact list of what a channel session can read through grants today besides tables and
  collections (metrics and semantic models, artifacts, data apps, connector tools). The rule covers
  every type. A type that cannot be narrowed is refused in channel sessions, and the PR description
  lists it.
- The Teams wording, and whether the same notice exists there.

### 5.3 Part C: admin

**C1, small fixes.** Item 1 changes instances with super admin mode off; items 2 to 4 apply in
every mode.

1. **Other people's private collections.** With super admin mode off, an admin's
   `knowledge_search`, `collections_search` and file read no longer include a collection that
   belongs to another person and that nobody was granted. A chat upload is such a collection
   (`create_single_file_artefact`, `app/corpus_ingest.py`), and so is a file someone saved to the
   Library and never shared: the two are stored the same way and nothing tells them apart, so they
   are treated the same way. Today a browser-session admin gets them because
   `accessible_collection_ids` returns "all" (`app/auth/access.py`). Collections shared with
   anyone stay searchable, and admin management lists keep working. With super admin mode on
   nothing changes: a content admin already gets only granted and own collections, and a super
   admin reaches private content by the decision in #5252.
2. **Private chats in admin transcript views.** The admin transcript, download and search routes
   (`app/api/admin_sessions.py`), the per-user downloads (`app/api/admin_user_sessions.py`) and the
   export behind them (`app/chat/session_export.py`) withhold a chat with `private_since` set, the
   same way they withhold a chat that read a Personal Knowledge Repository. Today a chat made
   private only by a BigQuery delegated read is readable.
3. **Bypassed reads are marked.** When `is_admin_bypass` (`src/access_policy.py`) lets a read
   past a row policy or a document permission, the audit row of that read says so and names the
   tables or the collection. Today no audit row marks it.
4. **A paused admin loses the bypass, always.** The rollout switch `admin_pause_covers_reads`
   (since 2026-10-26, default off) is removed and its behaviour becomes the only one.

**C2, the bypass needs a right in super admin mode.**

- A new right, working name **Full data access** (`ResourceType.FULL_DATA_ACCESS`, family
  `CAPABILITY`, a singleton like `transcript_access`). The glossary skill settles the name.
- With super admin mode on, the row-policy and document bypass holds only for a person with this
  right. Everyone else in `Admin` is filtered by row policies and by their own SharePoint
  permissions, like any user. The seam is `is_admin_bypass` (`src/access_policy.py`, also used by
  `src/sharepoint_access/scope.py`). It shares `admin_reach` with the grant bypass
  (`is_unrestricted_admin`, `app/auth/access.py`), which stays, so C2 separates the two decisions.
- The right is held **only by explicit grant**. A super admin does not hold it implicitly, unlike
  the two existing rights. A super admin can grant it, also to themselves; the grant row is the
  record, and granting is audited like the other rights.
- With super admin mode off nothing changes: `Admin` keeps the bypass, now marked in the audit log
  (C1.3). The docs say that the hard boundary needs super admin mode.
- The grant bypass stays: an admin still sees and manages every table and collection without a
  package grant. Only the row policy and the document permission stop being skipped.
- Every other path where an admin reads rows past a policy needs the right too in super admin
  mode: the five policy preview routes (`require_admin_all_surface` in `app/api/admin.py`), raw
  SQL through `POST /api/query/hybrid` (`app/api/query_hybrid.py`), and the direct `bq.`, `sf.` and
  `kbc.` paths of `/api/query`, which skip the policied-target refusal for an admin. An admin
  without the right can still edit a policy. Cost: a content admin loses hybrid query until
  granted the right.

**What this does not close.** An admin writes row policies, so an admin can widen their own slice.
That is now an explicit change with a revision and an audit row, not a silent default. For
SharePoint in document mode the boundary is hard: Agnes cannot change SharePoint permissions.

**Unfiltered counts** of documents on admin pages (`app/web/source_state.py`,
`app/api/admin_extraction.py`) stay. They are numbers with no names or content. Recorded as by
design.

**Left to the builder**

- That no system path (scheduler, extraction, materialised tables) depends on a human admin's
  bypass. Restricted principals already never bypass.
- How the right appears on `/admin/access`, in the CLI and in `docs/RBAC.md`, following
  `transcript_access`. Like the other two rights it is not offered as an MCP tool.

## 6. Delivery

One pull request, as the repository's delivery rule asks (`CONTRIBUTING.md`, *Dev workflow*). The
four parts are independent and are built in parallel worktrees, then integrated on the task branch:

| Part | Content | Domain | Migration |
|---|---|---|---|
| A | Runs started by outside text (5.1) | Agents | possibly one column |
| B | Channel answers, Slack and Teams (5.2) | Shared | no |
| C1 | Admin small fixes (5.3, C1) | Shared | no |
| C2 | Full data access right (5.3, C2) | Shared | no |

The integrated branch is verified by running the scenario in a local app (`verify-agnes-app`): a webhook fired
with a payload that asks for a write, a mention in a channel session about a policied table, an
admin search for another person's upload. Tests follow the repository's test policy and are named
in the PR.

The PR updates `docs/sharepoint-document-access.md` (Known gaps), `docs/table-access-policies.md`
(The admin bypass), `docs/RBAC.md`, `docs/agents.md` and the matching pages in `app/user_docs/`.

## 7. What is accepted as by design after this work

- Scheduled runs and "Run now" act as the owner, with the owner's approvals.
- `ask_contact` can carry text from a webhook run to a contact the owner chose.
- With super admin mode off, an admin reads every table and document; the read is audited.
- An admin can widen their own slice by editing a row policy; the edit is recorded.
- Admin pages show unfiltered document counts.
- Channel transcripts from before part B may hold restricted data and still feed export and facets.

## 8. Checking an instance

Until every part ships, and afterwards for the settings-dependent parts, an operator answers
"does this instance expose anything?" from these values. The result for a given instance is recorded
in the ticket, not in this repository.

| Check | Exposed when |
|---|---|
| Switch `agent_inbound_triggers` | on, before part A ships |
| Agents that watch artifacts and hold a standing approval | any exist, before part A ships |
| Agents with a schedule and a standing approval or approval level `everything` (`approval_levels`) | any exist: accepted risk, tell the customer |
| Slack or Teams channels where the bot is enabled | any exist and a table with a row policy or a document-mode collection is reachable by a member, before part B ships |
| Tables with a row policy; SharePoint read mode | sets what "restricted" covers on this instance |
| Members of `Admin` | everyone listed reads all data while super admin mode is off |
| Switch `super_admin` and `access.super_admins` | off: transcripts, audit log and (after C2) the bypass are open to every admin |
| Switch `admin_pause_covers_reads` | off, before C1 ships: pausing admin mode does not stop the bypass |

## 9. Resolved question

**Which runs besides webhook runs count as started by outside text?** Decided on 2026-11-19 with the
approval of this document:

- **Artifact watch runs are included.** Their prompt carries what other people wrote into a watched
  artifact, and they are not behind `agent_inbound_triggers`. What such a run is for, reading the
  change and telling its person, is exactly what the rule keeps.
- **Workflow agent steps stay out of part A.** Workflows have their own action policy. The builder
  records what a webhook- or Jira-started workflow step can do, and that goes to the PR description.
