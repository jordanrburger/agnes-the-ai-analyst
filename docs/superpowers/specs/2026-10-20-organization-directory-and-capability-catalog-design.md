# Organization directory and capability catalog — design

Status: base design, written 2026-10-20 after reviewing PR #4789 (org
snapshot import for the Activity center leaderboard). That PR's push endpoint
survives as one import source of the directory described here; its data model
(fixed `tribe`/`team` columns, a manager as free text, full replace per
source, matching only people who already have an account) does not, for the
reasons in §12. Every open decision is listed in §10 with a recommendation, so
the document can be read as a map first and a spec second.

Since 2026-11-12 the organizational structure plan of 2026-11-06 (§3.8 there)
builds on this design and amends it: the Catalog became the People section,
D6 narrowed to an accountable person, a backup and the orphan queue, and a
Capability gained Help Records. What was built from both is on `main` since
2026-11-20, behind the `people` rollout switch, with directory sync behind the
`directory.sync.enabled` setting: the port from the R&D branch
([#7677](https://github.com/keboola/agnes-the-ai-analyst/pull/7677),
[#7678](https://github.com/keboola/agnes-the-ai-analyst/pull/7678),
[#7185](https://github.com/keboola/agnes-the-ai-analyst/pull/7185)) and the
stack after it, which added imports through plans with safety checks, history
and revert ([#5642](https://github.com/keboola/agnes-the-ai-analyst/issues/5642)),
a SCIM source, a main source of people, one directory sync inside group sync and
groups in People ([#7468](https://github.com/keboola/agnes-the-ai-analyst/pull/7468),
[#7477](https://github.com/keboola/agnes-the-ai-analyst/pull/7477),
[#7475](https://github.com/keboola/agnes-the-ai-analyst/pull/7475),
[#7548](https://github.com/keboola/agnes-the-ai-analyst/pull/7548),
[#7761](https://github.com/keboola/agnes-the-ai-analyst/pull/7761),
[#7768](https://github.com/keboola/agnes-the-ai-analyst/pull/7768)). Where this
document and the shipped behaviour differ, the user guide pages
`app/user_docs/people.md` and `app/user_docs/admin-directory.md` describe what
Agnes does. Not built: D1's group from a unit (a Group Source of kind
`directory`), so a grant to everyone in a unit still goes through a group an
admin or an identity provider fills.

## 1. In plain words

Agnes knows people only through groups: who may reach what. It does not know
where anyone sits in the company, who they report to, what they do, or what
they can be asked for. Three things want that knowledge:

1. **Reports by team.** The Activity center leaderboard, admin usage and LLM
   cost, and Session Analysis all want "by team", and a Google group is not a
   team.
2. **Help routing.** A person, or an agent working for them, wants to find who
   can answer a question: a colleague, or a colleague's agent, that has done
   this before and done it right.
3. **Escalation and continuity.** An agent question nobody answers, a decision
   nobody owns, a person who leaves: each needs "their manager" or "their
   unit" to fall back to.

This design adds three layers, each useful on its own and each read by the
next:

- **Directory.** Units in a tree, who belongs to which, who leads which, who
  reports to whom, and a person's title. Filled from the identity directory
  Agnes already talks to and from an admin import. Never grants access.
- **Capability.** A claim that a person or an agent can do one kind of thing
  for others, backed by evidence Agnes already holds, and published only once
  the people on both sides have confirmed it: the one who received the work
  says it was right, the holder says they may be asked for it.
- **Catalog.** The profile pages and the one search over both: "who can help
  with…", for people and for agents, reachable from the web, the CLI and an
  MCP tool, so delegation can target a capability rather than a slug.

## 2. What exists today

The design reuses these, and changes none of their meaning:

- **Groups and grants** (`user_groups`, `user_group_members` with a `source`
  per row, `resource_grants`): the only access model. `docs/RBAC.md`.
- **Group Sources** (`app/auth/group_sources/`: Entra, Okta; Google through
  `app/auth/group_sync.py`; Microsoft through `microsoft_group_sync.py`):
  the directories Agnes already reads at sign-in and in the background. The
  same APIs expose a person's manager, department and job title (Google Admin
  SDK `users.get`: `relations[type=manager]`, `organizations[]`,
  `orgUnitPath`; Microsoft Graph: `/users/{id}/manager`, `department`,
  `jobTitle`).
- **Membership Snapshot** and **Membership Change Tracking** (SharePoint):
  the pattern for keeping a per-person copy of directory state fresh and
  for saying when it is stale.
- **Agent profiles** (`agents`: `description`, `role`, sharing, `transfer_owner`),
  **Agent Contact**, **Agent Question**, **delegation**
  (`ChatManager.handle_delegation`, depth 1, under the caller's identity).
- **Corporate Memory**: Memory Item, Improvement Proposal (a change with
  evidence and a count of distinct supporters, applied only by a reviewer),
  Memory Domain and **Reaches**, Company Decision, Decision Owner, Decision
  Request.
- **Session Analysis**: Conversation Facet (`task_category`, `task_label`,
  `outcome_type`, no names or literal values), Conversation Topic (a durable
  recurring kind of request with a name).
- **Artifacts** with sharing, views and comments; **Certification Request**;
  **Metric Owner**.
- **Usage**: `app/services/usage_stats.py`, `app/api/admin_usage.py`
  (`by=workload|agent|user|model|purpose`), the Activity center.

## 3. Principles

- **One model for people and agents.** A capability's holder is a person or
  an agent; an agent sits in its owner's unit unless a unit owns it. Two
  catalogs would drift, and an agent would search one while a person searched
  the other.
- **The directory describes, it never authorizes.** Membership of a unit
  grants nothing; access stays with groups and grants (§10 D1).
- **Every fact has a source and a validity.** Each membership, reporting
  edge and attribute carries `source` and `valid_from`/`valid_to`, as
  `user_group_members.source` already does for groups. Reorganizations do not
  rewrite history, and "by team for last quarter" is answerable.
- **People before accounts.** Directory rows key on a normalized email and
  bind to a `users.id` when that person first signs in, so an import is
  complete even when half the company has never opened Agnes.
- **Nothing is published without confirmation.** A capability is a proposal
  until the receiver confirms the result was right and the holder confirms
  they may be asked. Evidence is shown as a summary, never as the
  conversation behind it.
- **Nothing customer-specific ships.** No level names, no directory product
  names, no export column names in code, docs or changelog. A customer's
  export format is mapped outside the repository.
- **Postgres only**, on-prem parity by construction: the directory is pushed
  in or pulled from the identity provider the instance already uses; no new
  outbound destination.

## 4. Layer 1 — Directory

### 4.1 Model

Alembic revisions only; PG-only repositories reached through the factory.

```
org_units
  id, slug, name, kind (free label: company, division, department, team, guild),
  parent_id (nullable, tree), source, valid_from, valid_to, created_at, updated_at

org_people
  email (normalized, PK), user_id (nullable, FK users.id, set at first sign-in),
  display_name, title, source, valid_from, valid_to, updated_at

org_memberships
  id, email (FK org_people), unit_id (FK org_units), role ('member' | 'lead'),
  is_primary (bool), source, valid_from, valid_to

org_reporting
  id, email (FK org_people), manager_email (FK org_people),
  kind ('solid' | 'dotted'), source, valid_from, valid_to

org_sources
  source (PK), kind ('import' | 'google' | 'entra' | 'okta'), last_run_at,
  last_generated_at, row_count, matched_count, unmatched_count, state
```

- A person's **unit** is their primary membership; a person with none is
  "Not in the directory" (a label, never a fake unit).
- **Lead** is a membership role, distinct from being somebody's manager: a
  unit's lead is who the unit escalates to; a person's manager is who that
  person escalates to. The two usually coincide and need not.
- `valid_to IS NULL` is the current state. A source that no longer reports a
  row closes it (`valid_to = now()`) instead of deleting it.
- An agent's unit is its owner's primary unit. A later option lets a shared
  agent carry `unit_id` directly (§10 D6).

### 4.2 Sources and precedence

Three ways rows arrive, all writing the same tables with their own `source`:

1. **Directory sync** (default where the instance signs people in through
   Google or Microsoft): the existing per-user background resync
   (`app/auth/group_resync.py`) also reads manager, department and title and
   upserts the person's rows. Google `orgUnitPath` and Graph `department`
   become units with `kind` from the provider. Fail-soft as the group sync:
   an error keeps the last complete copy.
2. **Import** (`POST /api/admin/directory/import`, CLI
   `agnes admin directory import <file.json|file.csv> --source <name>`): the
   generic successor of PR #4789's push. Rows carry `email`, optional
   `manager_email`, `title`, and `unit_path` (a list from the root down, e.g.
   `["Engineering", "Platform", "Data"]`); the importer creates missing units
   under the named source. A row is matched to a person by email; nobody is
   dropped for lacking an account. A column mapping for a customer's own
   export lives outside this repository (a fleet skill or a script that
   produces the generic file).
3. **Admin edit** (`PUT` on one person's unit, manager or title; source
   `admin`): for the ten exceptions every company has.

Precedence is per field, in instance settings
(`directory.precedence`, default `admin > import > sync`): a value from a
higher source shadows the lower one while both are valid, and the lower one
reappears when the higher is closed. No merging of partial rows across
sources.

### 4.3 Reads

- `GET /api/directory/me`, `GET /api/directory/people/{id}`: unit, path to
  the root, manager, lead, title, direct reports. Visibility per §10 D2.
- `GET /api/directory/units`, `/units/{id}` (tree, members, lead).
- `GET /api/admin/directory/sources`, the import and sync state.
- CLI `agnes directory me|person|unit|tree`; MCP tools `directory_person`
  and `directory_unit` so an agent can answer "who is my manager", "who is in
  Data", "who leads Platform". Reads are audited per the catalog in
  `src/audit_events.py`; the import is `directory.import` (counts only).
- One accessor in code, `src/directory/resolve.py`, with
  `unit_for(user_ids, at=None)` and `manager_for(user_id, at=None)`; every
  consumer calls it, none reads the tables.

### 4.4 First consumers

- **Activity center leaderboard**: team label and Teams panel from the primary
  unit (replaces the group roll-up when `directory.teams_from = unit`, see
  §10 D3). The "no team" bucket is "Not in the directory".
- **Admin usage and LLM cost**: `by=unit` next to `by=user`, with the unit as
  of each row's day so a reorganization does not move last month's spend.
- **Session Analysis**: facets and topics grouped by unit on the admin pages.
- **Agents**: the two MCP tools above.

## 5. Layer 2 — Capability

### 5.1 Model

```
capabilities
  id, holder_kind ('person' | 'agent'), holder_id, name, description,
  topic_id (nullable, FK the instance's Conversation Topic taxonomy),
  domain_ids (Memory Domains, for reach), state ('proposed' | 'confirmed' |
  'retired'), confirmed_by_holder_at, last_evidence_at, created_at

capability_evidence
  id, capability_id, kind, ref (opaque id of the thing), receiver_user_id,
  receiver_confirmed_at (nullable), occurred_at
```

A capability is a **claim** ("can do X for others"), its **evidence** and two
**confirmations**.

### 5.2 Evidence kinds

Only things that were demonstrably done *for someone else* count; private
Agent Conversations are never read, because a profile built from them would
reveal what a person works on.

| kind | what it is | receiver |
|---|---|---|
| `artifact_shared` | an Artifact the holder published that another person opened or commented on | the viewer or commenter |
| `question_answered` | an Agent Question the holder answered | the agent's owner |
| `delegation_served` | a delegation the holder's agent served | the caller |
| `agent_task_delivered` | an Agent Task the holder's agent delivered | the task's owner |
| `memory_taught` | a Memory Item the holder taught that an Improvement Proposal approved | the reviewer |
| `decision_recorded` | a Company Decision the holder recorded | none (counts once confirmed by the holder alone) |
| `certification_resolved` | a Certification Request the holder resolved | the requester |
| `channel_answer` | a Chat Channel answer by the holder's agent that a member reacted to | the reacting member |

Each kind already exists; this layer only records a reference and who was
on the receiving end.

### 5.3 Confirmations

- **Receiver confirmation.** The person who received the work says "this was
  right and helped": a one-click card where the work was delivered (the
  artifact page, the agent question card, the delegation result). It is the
  signal "someone approved that it was correct". Stored on the evidence row.
- **Holder confirmation.** The holder says "yes, people may ask me, or my
  agent, for this". Stored on the capability. Until it exists the capability
  is a proposal visible only to the holder.

A capability is **confirmed** when the holder confirmed it and at least one
evidence row carries a receiver confirmation. A capability declared by hand
with no evidence is allowed and shown as "declared, not yet confirmed by
anyone".

### 5.4 Automatic proposals

A background job (worker lane, same cadence family as Session Analysis) groups
new evidence by holder and by the Conversation Topic the underlying
conversation or artifact falls under. When a holder has N
(`capability.propose_after`, default 3) receiver-confirmed evidence rows in
one topic and no capability for it, it creates a **proposed** capability
named after the topic and tells the holder once. The holder accepts, edits
the name and reach, or dismisses; a dismissed topic is not proposed again
unless its evidence doubles. This is the Improvement Proposal mechanism
(evidence, distinct supporters, explicit acceptance), not a new one.

### 5.5 Decay and retirement

`last_evidence_at` older than `capability.stale_after` (default 180 days)
marks the capability **stale** in the catalog (shown, ranked last). The
holder retires it, or it retires itself after a second stale period, like a
Conversation Topic after cold refits. A retired capability keeps its evidence.

### 5.6 Reach

A capability carries Memory Domains, and reaches whoever those domains reach,
plus the holder's own unit and its lead. A capability in no domain reaches
everyone the holder's agent sharing reaches (an agent capability) or everyone
signed in (a person capability). The admin pages show **Reaches** the way
memory pages do.

## 6. Layer 3 — Catalog

- **Person profile** (`/people/{id}`): unit and path, manager, lead, title,
  confirmed capabilities, the agents they share, with "Ask" leading to the
  agent's conversation or to a direct message where the instance has one.
- **Agent profile** (the `/agents` page gains the section): `description`,
  `role`, confirmed capabilities, who may run it. The agent's own
  `description` stays the owner's words; capabilities are the confirmed
  record beside them.
- **Search** ("Who can help with…"): one query over confirmed capabilities of
  people and agents the caller may reach, ranked by receiver confirmations,
  then recency, then distance in the directory (own unit, then parent, then
  anywhere). Web, `agnes catalog capabilities <query>`, MCP tool
  `find_capability`.
- **Routing.** `delegate_to_agent` accepts a capability id as well as a
  slug: the runtime resolves it to a holder the caller may run and delegates
  as today, under the caller's identity. A person holder yields an Agent
  Question to that person instead. Nothing bypasses the existing authority
  checks.
- **Escalation.** An Agent Question that expires and a Decision Request with
  no Decision Owner go to the asker's manager, then the unit's lead, as a
  notification; neither gains any right by it.

## 7. Use cases and coverage

| use case | layer | when |
|---|---|---|
| Leaderboard team labels and Teams panel | Directory | v1 |
| Usage and LLM cost by unit, historically correct | Directory | v1 |
| Session Analysis by unit | Directory | v1 |
| "Who is my manager / who is in X" for agents | Directory | v1 |
| Person and agent profile pages | Directory + Capability | v1 |
| Declared capabilities with holder confirmation | Capability | v1 |
| Receiver confirmation on delivered work | Capability | v1 |
| Automatic capability proposals from evidence | Capability | v2 |
| "Who can help with…" search, MCP tool | Catalog | v2 |
| Delegation by capability | Catalog | v2 |
| Escalation to manager and lead | Directory + Catalog | v2 |
| Memory Domain shared with a unit | Directory | v2 |
| Unit-owned shared agents, ownership on leave | Directory | v2 (D6) |
| Onboarding: a new unit member gets the unit's stack and packages | Directory | v3 |
| Offboarding: manager inherits agents, artifacts, decisions | Directory | v3 |
| Token budget and Spending Mandate per unit | Directory | v3 |
| Dotted-line reporting, matrix memberships | Directory | model v1, UI v3 |
| Payroll, cost centers, employment type, start and end dates | none | out of scope: Agnes is not an HR system |
| Unit membership granting access | none | out by decision D1 |

## 8. Security and privacy

- The import endpoint and the admin edits are `require_admin`, audited with
  counts only, never emails. The MCP surface has no write.
- Capability evidence is shown as kind, date and count; the referenced
  artifact or conversation opens only for someone who may already open it.
- A person's capabilities reach only what §5.6 says; a person can retire any
  capability of theirs at any time, which also hides its evidence.
- Directory visibility is a decision (D2); the default is that every signed-in
  person sees units, leads, titles and reporting lines, because that is what
  an org chart is for, with an instance setting to restrict reporting lines
  to the person, their chain and admins.
- Nothing leaves the instance: directory sync uses the identity provider the
  instance already trusts, and the import is pushed in.

## 9. Configuration

All new values are `instance.yaml` keys read on every call and editable in
Instance settings; none is an environment variable:

- `directory.sync_enabled` (default on where a provider with directory
  scopes is configured), `directory.precedence`, `directory.teams_from`
  (`unit` | `groups`, D3), `directory.reporting_visibility` (D2).
- `capability.propose_after`, `capability.stale_after`.

Directory sync needs one more read scope on the identity provider (Google
`admin.directory.user.readonly`, Graph `User.Read.All`); without it the sync
fills nothing and the admin page says so, the import still works.

## 10. Open decisions

Each with the recommendation the rest of this document assumes.

- **D1 — Does a unit ever grant access?** Recommendation: no. Access stays
  with groups. An admin who wants "everyone in Finance may read X" creates
  a group from a unit (a Group Source of kind `directory`, source
  `directory:<unit>`), and the grant goes to the group. That keeps one
  authorization model and makes the directory safe to import from anywhere.
- **D2 — Who sees reporting lines and titles?** Recommendation: everyone
  signed in by default, with `directory.reporting_visibility = chain` as the
  opt-in restriction. Units and leads are always visible.
- **D3 — Teams on the leaderboard: unit or groups?** Recommendation: an
  explicit setting, default `unit` once any directory source has run, never
  flipped by whether data happens to exist. A person with no unit is "Not in
  the directory" in both modes.
- **D4 — Granularity of a capability.** Recommendation: the instance's
  Conversation Topic taxonomy is the default granularity for automatic
  proposals; declared capabilities are free text with an optional topic.
  One hand-written taxonomy for every customer is wrong by construction.
- **D5 — Which evidence needs a receiver?** Recommendation: all but
  `decision_recorded`. A capability with holder confirmation only is shown as
  declared; search ranks confirmed above declared.
- **D6 — Unit-owned agents.** Recommendation: v2. A shared agent gains an
  optional `unit_id`; when its owner leaves, ownership transfers to the unit's
  lead through the existing `transfer_owner`, and the unit's Chat Channel, if
  any, keeps working.
- **D7 — History depth.** Recommendation: validity ranges from day one, no
  UI for history in v1, usage queries use `at=` from day one. Adding ranges
  later means a migration of every consumer; adding the UI later means a
  page.

## 11. Phasing

1. **Directory v1**: model, import, directory sync for Google and Microsoft,
   reads, the accessor, leaderboard and usage consumers, glossary. Replaces
   PR #4789's model; its CLI mapping moves out.
2. **Capability v1**: model, declared capabilities, holder confirmation,
   receiver confirmation cards on artifacts, agent questions and delegations,
   profile pages.
3. **Catalog v2**: automatic proposals, search, MCP tool, delegation by
   capability, escalation, unit-owned agents.
4. **v3**: onboarding and offboarding flows, budgets per unit, matrix UI.

Each phase ships behind its own switch, default off, and each phase's
`app/user_docs/` page lands with it.

## 12. What this changes for PR #4789

Kept: the intent, the admin push as an import source, the audit posture,
PG-only, the leaderboard as the first consumer, the glossary discipline.

Replaced:

- `tribe`, `team`, `leader` columns → a unit tree and memberships; the
  leaderboard reads the primary unit, with no fallback across level names.
- `manager_email` text → a reporting edge between two directory people.
- full replace per source, members keyed by `user_id` → validity ranges and
  rows keyed by email, bound to an account at sign-in; nobody dropped.
- mode decided by "any snapshot exists" → `directory.teams_from`.
- a customer's export column names and directory product name in code,
  docs and changelog → a generic import format; the mapping lives outside
  the repository.
- "Org Snapshot" and "Org Unit" glossary entries → the terms in §13.

## 13. Glossary terms to add

**Directory**: what Agnes knows about where people sit: units, who belongs
to and leads which, who reports to whom, and titles, with a source and a
validity for each fact. It describes and never authorizes. _Avoid_: org chart
(a drawing of it), org snapshot, HR data.

**Unit**: one node of the Directory tree, with a kind the source gives it
(company, division, department, team). _Avoid_: team (ambiguous with a Chat
Channel's members), group (the access concept), org unit.

**Membership (Directory)**: a person belonging to a Unit for a period, as a
member or as its lead; one membership is primary. _Avoid_: assignment, seat.

**Reporting Line**: who a person reports to for a period, solid or dotted.
_Avoid_: manager relation, hierarchy.

**Capability**: one kind of work a person or an agent can be asked for,
with the evidence that they have done it for others and the confirmations
of the people on both sides. _Avoid_: skill (a Store or marketplace item),
expertise, competence, job description.

**Capability Catalog**: the search over confirmed Capabilities of people
and agents the caller may reach. _Avoid_: expert finder, people search.
