# Organizational structure: who is who, who reports to whom, what each person answers for, which agents they run — market research and plan

**Status:** Research and proposal for decision, 2026-11-06. Nothing is built here; §4 lists the decisions, each with a proposed default.
**Owner:** Zdeněk Šrotýř.
**Refs:** the Directory (PR [#4789](https://github.com/keboola/agnes-the-ai-analyst/pull/4789), merged, switch `directory`); the open design *Organization directory and capability catalog* (PR [#5016](https://github.com/keboola/agnes-the-ai-analyst/pull/5016), draft, pinned); the hackathon branch `hack/workforce` (the `org_chart` switch, issue #4864, and the personal agent's Job Description); the [agent work loop design](2026-10-05-agent-work-loop-design.md) (job descriptions for agents); the company-graph map rulings [03](../maps/company-graph/issues/03-core-ontology-and-company-extension.md), [06](../maps/company-graph/issues/06-what-stays-out-of-the-shared-graph.md) and [11](../maps/company-graph/issues/11-source-readers-for-remaining-kinds.md); Linear TEAG-119 (Groupon: personal brain v2 wants access "by org-chart level"); the directory admin guide (PR [#6748](https://github.com/keboola/agnes-the-ai-analyst/pull/6748), TEAG-1550); the Bot Father design (PR [#6745](https://github.com/keboola/agnes-the-ai-analyst/pull/6745) to `rnd`) and the conversational agent creation it builds on (TEAG-1507: PRs #6753, #6769, #6770, #6780, switch `agent_chat_setup`); the MAD³HACK sources on `hack/workforce` (`docs/superpowers/specs/mad3hack/01-radek-grok-plan.md`, `03-padak-product-doc.md`, `06-agent-google-account.md`, and §7b of `2026-10-19-mad3hack-kickoff-preread.md`).

## 0. In plain words

The ask: everyone in the company should be able to see who is who, who reports to whom, what each person is responsible for, which agents a person runs, and where those agents keep a record of whom they helped with what. And before designing it, look at what the market does.

The short answer is that Agnes already holds three partial answers, in three places, and the market mostly confirms the direction while adding three rules we had not written down:

- **The reporting line exists.** The Directory on `main` (switch `directory`, off by default) stores each person's unit, the units above it, their manager and title, imported by an admin, and answers "who is X's manager", "who reports to X" and "who is in unit Y" over REST, the CLI and two MCP tools. It has no page.
- **Responsibilities exist as a hackathon feature.** On `hack/workforce` every person can publish a **Job Description** (Markdown: role, what they own, the topics to contact them about and the ones they do not handle) as an artifact everyone can read, and other people's Chiefs of Staff search those descriptions by topic to decide whom to ask. The same branch has a first Org chart, keyed by the shape that #4789 replaced.
- **"Who helped whom with what" is designed, not built.** PR #5016 defines a **Capability** as a claim that a person or an agent can be asked for one kind of work, backed by evidence (an artifact someone else opened, an agent question answered, a delegation served…) and confirmed by both the receiver and the holder. Its evidence rows are exactly the record of who helped whom with what.
- **Agents already have an owner.** Every agent profile has one `owner_user_id`, is shared with groups through grants, runs under its owner's authority, and can be transferred by an admin. Nothing shows this on a person.

What the market adds, in one sentence each: the directory is a mirror of the identity provider, not a thing people maintain by hand; accountabilities are declared separately from the reporting line and from inferred expertise; and an agent belongs under an accountable person as a tool with an escalation path, drawn as an agent and never as a colleague, because managers who are told an AI is an "employee" catch fewer of its errors. An agent may in turn have agents under it and lead a unit of its own (the owner's direction, 7 Nov); every such branch still hangs under one accountable person, and no person ever reports to an agent.

The plan (§3) promotes these pieces into one **People** section of Agnes, built on the Directory, in five slices behind three switches, and lists what that changes for #5016 and for the hackathon branch.

## 1. What the market does

Vendor pages and press were read as summaries (several sites are outside this session's network allowlist, so claims are hedged where only secondary coverage was reachable). Sources are listed at the end.

### 1.1 People directories and org charts

| Product | What it is | What to take |
|---|---|---|
| **Sift** | Directory, people search, interactive org charts, rich profiles; search by name, role, department, location, skills or reporting line. The highest-rated of the four on G2. | A directory is first a **search**, then a chart. Reporting line is one more filter, not the home page. |
| **Pingboard** (Workleap) | Simple directory plus org chart; praised for ease of setup. | A small company wants the chart with no modelling effort. |
| **ChartHop** | Org chart plus workforce analytics and planning (headcount, comp scenarios). | Out of scope for Agnes: Agnes is not an HR system (#5016 §7). |
| **OrgChart** | A diagramming and succession-planning tool. | The drawing is a view, not the data. |
| **Slack Atlas** | Slack's directory and org chart for Enterprise+; the hierarchy is fed by the `manager` field populated through SCIM `managerId`; people without a Slack seat appear as view-only profiles. | **The identity provider is the source of truth.** Nobody edits the tree inside the collaboration tool. People outside the product still appear in the chart. |
| **Google Workspace, Microsoft Entra** | Both directories already carry the reporting line: Google's Directory API `relations[type=manager]` (also `dotted_line_manager`), `organizations[].title/department`, `orgUnitPath`; Microsoft Graph `manager`, `directReports`, `jobTitle`, `department`. | Agnes already talks to both as Group Sources. The Entra source already holds `User.Read.All`, which reads `manager`; Google would need `admin.directory.user.readonly` next to today's group scope. |

### 1.2 Roles and accountabilities, separate from the tree

| Product | Model | What to take |
|---|---|---|
| **Functionly** | *Functions* (the work the business must do) are assigned to *roles*, roles to *people*; one person holds one position but several roles; a library of 100+ preloaded accountabilities; dotted lines; the chart can be switched to show roles or accountabilities instead of names. | **Responsibilities are declared, structured and reusable**, and a person can hold several. They are a second axis next to the reporting line, not a free-text field on the person. |
| **Peerdom** | A map of people, teams, roles and work allocation; roles come first, people are attached to them. | Role-first works for self-organising companies, but reviewers want to start from the person too. Offer both views over one model. |
| **Holaspirit** (Talkspirit), **GlassFrog** | Roles and circles for holacracy-style governance. | Same lesson; too prescriptive to be Agnes's default. |

### 1.3 Expertise and "who should I ask"

| Product | Model | What to take |
|---|---|---|
| **Glean** | Two different searches: *people profile search* over declared fields, and *expert search* that infers expertise from a person's participation and contributions across the organisation; the directory itself is built from the identity provider. Its own guidance for agents: combine several signals (role, code, documents authored) before calling someone an expert. | **Declared and inferred are different things and both are needed.** This is exactly #5016's split between a Job Description (declared) and a Capability (evidence-backed). |
| **Atlassian Expert Finder** | Skills-based discovery; admins restrict who may use it. | Opt-in and admin-gated expertise lookup is accepted practice. |
| **Microsoft Graph people insights** (`/me/people`) | Ranks the people most relevant to you by communication and collaboration patterns, but a person appears **only when there is a public relationship** (org-chart links, a public group under 30 members); that two people communicated is never revealed otherwise; admins can disable "working with" for the tenant or a group. | **The rule for "who helped whom"**: show relationships that are already public, show detail only to the two parties, and give admins and people an off switch. |
| Intranet add-ons on Google Workspace (Steegle.One AI People Search) | Gemini matching of natural-language questions over the Workspace directory. | A language model over a good directory already answers most "who" questions; the data model matters more than the ranking. |

### 1.4 Agents in the organization

| Product | Model | What to take |
|---|---|---|
| **Workday Agent System of Record** (generally available 2026) | Registers Workday's and third-party agents and manages their lifecycle "from registration to retirement": who created the agent, what it is authorised to do, which workflows it touched; a profile with *Built On* (platform), *Built By* (provider), its skills and analytics; an API for external agents; an *All Agent Definitions* report. | **An agent registry with an accountable owner, declared scope and a usage record.** Agnes has the registry (agent profiles), the scope (`agent_scope`, modes) and the usage (`agent_runs`, `llm_usage`); it lacks the place where a person sees them together. |
| **Microsoft Entra Agent ID** and **Agent 365** | Three relationships on an agent identity: **owner** (technical administration), **sponsor** (business accountability, mandatory; when a sponsor leaves, sponsorship moves to their manager according to third-party guides), **manager** (org-chart placement; an agent user with a manager appears in the Teams org chart). Agent 365 is the registry and control plane; it also lists "registry-only" agents with no identity and counts agents that have lost their owner. | **Separate technical ownership from business accountability, make accountability mandatory, and define what happens when the accountable person leaves.** Agnes has one `owner_user_id` for both roles; "orphaned agents" is a real failure mode we do not surface. |
| **isolved Agent View** (October 2026) | Puts AI agents on the People Cloud org chart next to people, including agents from other vendors; each agent gets an assigned manager, a performance record and an escalation path. | The pieces are right (accountable person, record, escalation). Placing agents as nodes of the people tree is the part §1.5 argues against. |
| **ServiceNow AI Control Tower** (2025, expanded 2026) | A registry of all AI assets with ownership metadata, risk classification and policy; practitioner guidance says register every agent as a configuration item with a named human owner. | Same lesson: a named human owner per agent, visible in one place. |
| **Slack Agentforce Hub** | Agents appear as teammates with a profile (description, skills, knowledge) in an agent directory; admins decide who may use which agent. | An agent profile people can read before they ask it. Agnes's `/agents` list has the data; the person's card should link to it. |

### 1.5 The counter-signal: do not make agents look like employees

- **Lattice, July 2024.** Announced that AI "digital workers" would get employee records, goals, a manager and a place on the org chart; reversed within about three days after a strongly negative reaction from HR and tech professionals. Its CEO said the point had been accountability, not treating agents as human.
- **Harvard Business Review, May 2026** (Kropp, Bedard, Wiles, Hsu and Krayer, BCG): a randomised experiment with 1,261 managers reviewing identical documents that contained errors. Managers told the document came from an "AI employee" caught roughly 18% fewer errors than those told it came from an "AI tool" (one secondary summary reports 16%), and reduced their monitoring by about 16%. Around a fifth of the managers said their organisation already lists agents on its org chart. The authors' advice: keep AI framed as a tool a named human operates, and do not give agents names and seats.

What this means for Agnes: an agent is shown **under the person who answers for it**, drawn as an agent (its avatar, an Agent badge, the accountable person on its card), with its scope, its usage and an escalation path. It may have agents under it and lead an agent-led unit, so it does appear in the tree; what it never gets is a "manager", a human report or the look of a colleague. It has an owner and a backup. The Directory's own glossary entry already says it describes the organisation and never changes who may reach what; the same holds for agents on it.

### 1.6 Eight lessons

1. **L1 — The directory mirrors a source of truth.** Reporting lines and titles come from the identity provider (or an HR export) and are not edited by the people in them; admin edits are for the exceptions, and each field says where it came from.
2. **L2 — Responsibilities are a second axis.** What a person answers for is declared, structured enough to search, held by the person, and distinct from both the reporting line and from inferred expertise.
3. **L3 — Declared and inferred stay apart.** A Job Description says what someone owns; a Capability says what others have confirmed they do well. Show both, never merge them.
4. **L4 — An agent sits under an accountable person, as a tool.** Owner (technical), accountable person (business), backup, escalation = the accountable person's manager. In the tree it is drawn as an agent, may have agents and an agent-led unit under it, and never has a manager or a human report; no name-as-colleague framing.
5. **L5 — Orphaned agents are a first-class failure.** When the accountable person leaves, something must happen, and a human confirms it.
6. **L6 — "Who helped whom" follows the public-relationship rule.** Aggregates for everyone, detail for the two parties, an off switch per person and per instance.
7. **L7 — Search first, chart second.** The home of the feature is a people search and a person card; the tree is one view.
8. **L8 — Not an HR system.** No headcount, compensation, reviews or lifecycle for people; the agent lifecycle (create, scope, transfer, retire) Agnes already has is enough.

## 2. What Agnes already has

| Need | On `main` | On `hack/workforce` | Designed in #5016 | Gap |
|---|---|---|---|---|
| Who is who | `users` (email, name, kind, Slack id); people search for pickers, rate-limited, 10 results, no listing; `GET /api/users` admin-only | `org_chart_people` (email, name, team, job title, location, manager) seeded from an employee table into an artifact; `GET /api/org-chart/people` lists everyone | Person profile `/people/{id}` (Catalog) | No people page or person card for non-admins |
| Who reports to whom | **Directory**: `user_org_attributes` (email, unit, unit path, manager email, title, source), `org_sources`; `GET /api/directory/person\|unit`, `agnes directory`, MCP `directory_person`, `directory_unit`; admin import JSON/CSV, full replace per source; audited reads; glossary **Directory**, **Unit** | `my_reports`, `manager_of` tools; people fill in their manager on the artifact page | Units as a tree with leads, memberships, solid and dotted reporting lines, validity ranges, sync from Google and Microsoft | No automatic feed; units have no id, lead or description; no page |
| Responsibilities | Per-resource ownership only: Metric Owner, Decision Owner (decision rights on a domain), memory curation grants, app collaborators, agent owner | **Job Description** on the personal agent: Markdown published as an artifact everyone can read; `GET /api/v1/chief-of-staff/job-descriptions?topic=` returns best matches with the matching lines and `can_be_asked`; `agnes cos job-description` | Capability (declared or evidence-backed, confirmed by both sides); the agent work loop design gives *agents* a job description with accountable human, backup, contacts and escalation | Nothing on `main`; the hack's model hangs on the Chief of Staff, not on the person |
| Where agents record whom they helped | Implicit only: `agent_runs(owner_user_id, triggered_by_user_id)`, `agent_exchanges(asker, answerer)`, `agent_questions(addressee)`, `issue_participants`, decision `requested_by`/`decided_by`, the outcome report (`agent_run_report_outcome`, which names no beneficiary); memory revisions carry user, session and turn but no run | — | **Capability evidence**: kind, reference, receiver, receiver confirmation; eight automatic kinds (§5.2) | No explicit record an agent can write; no place a person sees it |
| Which agents a person has | `agents.owner_user_id`; sharing through `resource_grants`; `personal_agents`; admin transfer that keeps config, schedules, memories and grants and revokes PATs | — | "An agent sits in its owner's unit"; D6 unit-owned agents | Not shown on any person; no backup or escalation; orphaned owners not surfaced |

### 2.1 What the pages reuse, and what they invent

| Shown on the pages | Where it already is | Status |
|---|---|---|
| Unit, unit path, manager, title, the source and its date | `user_org_attributes` (unit, unit_path, manager_email, title, source, updated_at), `org_sources` | exists |
| Who has an account; name, email, Slack binding; "Not in the directory" | `users` (name, email, kind, slack_user_id), `resolve.person` | exists |
| An agent's name, description, draft or ready, owner, the groups it is shared with | `agents` (name, description, status, owner_user_id), `resource_grants` | exists |
| An agent's one-line job | `agents.role` | exists, **not used by the prototype yet**: it should be the job line on every agent card |
| "Needs you", the last run, cost | `agent_runs` (status, report_kind, attention_reason, cost_usd), `llm_usage` | exists |
| Who an agent may ask, who is asked | `agent_contacts`, `agent_questions.addressee_user_id` | exists, **not used yet**: the design's *backup* is an Agent Contact marked as the backup, not a new column |
| Scope and budget, the "limits" of a hire | `agent_scope`, the `*_mode` columns, `token_budget_monthly`, `run_review`, `check_before` (TEAG-1507) | exists |
| Job Description | `personal_agents.job_description*` on `hack/workforce`; for an agent its `instructions` and `role` | hack / exists |
| Metric Owner, Decision Owner, curation | `metric_owners`, decision rights, curation grants | exists |
| An agent as an account in the directory | `agents.identity_user_id` and `users.kind='service'` (D3, `0382_agent_identity`), the Google Workspace user with `relations.manager` = the owner (`06-agent-google-account.md`, as built) | hack |
| Parent agent, agent-led unit, Help Records, correction reports, directory sync, Responsibility lines | nothing | new |

Two rulings bind the design and are kept unchanged:

- **The Knowledge Graph is not a directory** (company-graph tickets 03 and 11, Jordan, 4 Nov): people and teams are named only through an object the caller can already read, get no anchors and no membership edges, because a person entity "would turn a rate-limited lookup into a browsable directory". The Directory *is* that browsable directory, by an explicit, admin-switched decision (#4789: "visibility is by design: the directory describes the organization to everyone signed in, the same as the identity provider's own directory, and grants nothing"). The two coexist: agents reach people through the directory tools, never through graph anchors.
- **Personal memory and chats stay out** of anything shared (ticket 06, #5016 §5.2). No "who helped whom" record is ever derived by reading a private conversation.

## 3. Proposal

### 3.1 Principles

- **P1** The Directory is the one model of where people sit; the People section is its face. Nothing here grants access (#5016 D1).
- **P2** Every fact shows its source (`sync`, `import`, `admin`, `self`); people edit only what is theirs to declare: their Job Description and their opt-outs. A wrong manager or unit is reported, not edited (L1).
- **P3** One model for people and agents: an agent appears on its owner's card and in its owner's unit, with the same words (Job Description, Responsibility, Capability) the person has (#5016 §3, agent work loop §glossary).
- **P4** Agents are tools under an accountable person: owner, backup, escalation to the owner's manager. An agent may report to another agent of the same accountable person and may lead an **agent-led unit** whose members are agents; a person never reports to an agent and an agent never has a "manager" (L4, §1.5).
- **P5** "Who helped whom" is public in aggregate, private in detail, and can be switched off by the person and by the admin (L6).
- **P6** Postgres only, on-prem parity by construction: the feeds are the identity providers the instance already trusts; no new outbound destination.

### 3.2 One People section

The Catalog of #5016 §6, made concrete with today's archetypes (`web/src/patterns/README.md`):

| Page | Archetype | Shows |
|---|---|---|
| `/people` | IndexPage | Search by name, title, unit, responsibility; results as person cards; a filter by unit. The empty state explains "Not in the directory". |
| `/people/{id}` | DetailPage | Name, title, unit path (each level a link), manager, direct reports; **Job Description** (§3.3); **Capabilities** once #5016 layer 2 exists, marked *confirmed* or *declared*; **Agents** (§3.4); **Helped** counts (§3.5); "Ask" to the person's shareable agent where one exists. Own page: edit Job Description, opt-outs, "report a correction". |
| `/people/units/{path}` | ListPanePage | The unit tree in the pane, members and sub-units on the right, the unit's lead once units have one (#5016 §4.1). This is the org chart as a tree; a drawn chart is a later view over the same data. |
| Person card popover | existing `PersonPicker` and every place a name shows (artifact owner, agent owner, comment author) | Title, unit, manager, one-line Job Description, link to the page. |
| `/admin/directory` | SettingsOverview + ListPanePage | Sources (synced, imported, counts, matched and unmatched), the import today only the CLI offers, who is listed, the help-record switch, pending correction reports. |
| `/agents` and the agent builder | existing | Owner with a link to their card; accountable person, backup and escalation (§3.4). |

A clickable proposal of these pages (People, a person's card, Units with an agent-led unit, an agent with agents under it, the reporting-lines tree, Admin → Directory, and the cards and the Help Record confirmation) is on the canvas [Agnes People section](https://claude.ai/artifact/J3yddPWiFd3yMmQYnkMM57); it is drawn with today's archetypes and tokens, and the names in it are invented. Two independent reviews of the prototype and what changed because of them: [2026-11-07-people-ui-prototype-reviews.md](2026-11-07-people-ui-prototype-reviews.md).

REST × CLI × MCP, as the triple-surface rule requires: `GET /api/directory/people?q=` (search; listing a unit's members already exists on `/unit`), `agnes directory search`, MCP `directory_search`. Existing `directory_person` gains `job_description`, `agents` and `helped` in its answer so an agent asked "who should I ask about refunds, and whom do I escalate to?" answers from one call.

**Agents see the structure too, as the person they run for.** The Directory already gives agents `directory_person` and `directory_unit` (MCP, audited, hidden while the switch is off), and the plan adds `directory_search` and the new fields of a card. An agent reads them under the identity of the person running it, so it sees exactly what that person would see on the pages: everything with the default visibility, only the person's own chain with D1's `chain` mode, Help Record detail only when the person is one of the two parties. An unattended run (a schedule, a trigger) reads as the agent's owner. The sources and the import stay admin-only and have no MCP write. The admin queue stays admin-only, but since 13 Nov 2026 an admin may also decide a correction report over MCP (`admin_directory_correction_decide`, with `admin_directory_corrections` and `admin_directory_orphans` to read): an admin who works through an agent should not have to switch to the web or the CLI to clear the queue, and the tool calls the same admin route, so it is refused for anyone who is not an admin and audited like the web and the CLI. Agents appear in what agents read as well: a person's card lists the agents they own that the caller may run, so one agent can find a colleague's agent and ask it through the existing agent-to-agent path. The Knowledge Graph stays out of this (rulings 03 and 11): people are reached through the Directory tools, never through graph anchors.

### 3.3 Responsibilities: the Job Description, promoted from the hack

- The hack's Job Description moves from `personal_agents` to the Directory person: one per person, Markdown, published as an artifact everyone signed in can read (as today), with `updated_at` and source `self`. A person without a Chief of Staff can still have one.
- A Job Description optionally carries **Responsibility** lines: short statements ("Month-end close", "Stripe reconciliation") with optional topics, the unit the responsibility belongs to, and a backup person. They are what search matches and what the agent work loop's job description for agents already calls a Responsibility, so one word covers people and agents.
- Next to the declared text the page shows **derived** responsibilities read from existing records, never editable here: Metric Owner (`metric_owners`), Decision Owner (decision rights), memory domains curated, data apps collaborated on, agents owned. A Functionly-style library of reusable responsibilities is not built; the derived list is Agnes's library.
- An HR export may carry a job description column; the import takes it as source `import`, and a self-written one wins (P2: it is the person's to declare).
- Search: the hack's topic matching (`matched_words`, excerpt, `can_be_asked`) stays as the ranking of declared text; when #5016's Capabilities exist, confirmed capabilities rank above declared responsibilities (L3).

### 3.4 Agents under people

- A person's card lists the agents they own that the viewer may run or that are shared with any group: name, description, "shared with N groups", link to the agent. Draft agents and the Personal agent never appear on someone else's card.
- Every agent shows, in the builder and the `/agents` list: **accountable person** (the owner), **backup** and **escalation** (the owner's manager from the Directory, falling back to the unit's lead once units have one). Backup is the only new field; it is the agent work loop's `backup`, so the two designs share it.
- **Orphans (L5).** When an owner's account is deactivated, their agents go to a *Needs you* admin queue item ("3 agents without an active owner") with one-click transfer to the backup, else the manager, through the existing transfer route. Not automatic: an agent runs under its owner's authority (`docs/agents.md`), so a transfer changes what it can reach and a human confirms it. This narrows #5016 D6 (unit-owned agents) to what the market shows is needed first.
- A unit page shows "agents in this unit: N" and lists them under their owners, never as members.
- **Placing an agent in another unit.** By default an agent sits in its owner's unit. The owner can place it elsewhere (an agent Tomáš owns that works for Treasury): the agent page's Accountability section gets a **Unit** field, "Owner's unit · Controlling" by default, with Change opening the unit picker; the change is a Settings Change with Undo and is audited. Placement never moves accountability or access: the agent keeps its owner, who still answers for it, and the unit's people gain no right to run it unless the owner also shares it with the unit's group. The unit page lists such an agent with "answers for it: Tomáš Novák, Controlling", so the accountable person stays visible from the other unit; the owner's own card still lists it. An agent under a parent agent follows the parent's unit and cannot be placed on its own; adding an agent to an agent-led unit means giving it that unit's lead as its parent. The unit's lead is told when an agent is placed in their unit and can ask the owner to take it out (v1); a lead's approval before placement is a later option. The other way to move an agent is to transfer it to someone in that unit, which moves accountability with it.
- **Agents under an agent.** An agent may name a parent agent with the same accountable person (one optional parent, no cycles). The child runs under that person's authority exactly as today, appears under its parent on the person's card, in the unit and in the tree, and escalates through the parent to the accountable person. Work moves between them with the existing Agent Handoff, which stays one level deep: a handoff is never handed on. The `/agents` list groups an owner's agents under the agent they report to.
- **Agent-led units.** A unit may be led by an agent instead of a person. Its members are agents; a person is never a member, so nobody reports to an agent, and the unit counts toward its parent unit's agents, not its headcount. The unit shows its lead agent and the accountable person, carries a dashed outline wherever a unit of people has a solid one, and sits under the owner's own unit in the tree. When units gain stable ids (S5 of #5016), the lead becomes `person` or `agent`; until then an agent-led unit is a record of its own under the `people` switch.

### 3.5 Where agents record whom they helped with what

The answer is #5016 §5: **Capability evidence**. One evidence row says *who* (the holder: a person, or an agent and through it its owner), *did what* (the kind and a reference), *for whom* (the receiver), *when*, and whether the receiver confirmed it helped. Eight kinds are already derived from things Agnes records (an artifact someone else opened, an agent question answered, a delegation served, an agent task delivered, memory taught, a decision recorded, a certification resolved, a channel answer reacted to).

What this document adds:

- **One explicit kind, `help_recorded`.** An agent that did something for a person no automatic kind catches calls one tool (`record_help`: `helped_user_id`, `what` ≤ 120 characters, optional `ref`) at the end of its run or session. It is stored as evidence with the receiver unconfirmed, and the receiver gets the same one-click card as every other kind. Rate-limited like Can't-Answer Reports (per hour, per session). Private conversation text is never read; the agent states the `what` itself.
- **A name people can say: Help Record** _(not built yet)_, one piece of Capability evidence read as "X helped Y with Z". The glossary decision is in §5.
- **Visibility (L6, P5).** Everyone who sees a card sees counts ("helped 14 people in the last 90 days, mostly on refunds" — the topic from the Conversation Topic taxonomy, never a quote). The list of records is visible to the helper and the helped only; each can hide one; a person can turn counts off on their card; the admin pages show counts and never content. Admins see a record's reference only when they may already open the referenced object.
- **Memory stays what it is.** An agent may still note in its own Memory Notebook what it did for whom (scope `agent_user`); that is private to the owner and is not a Help Record.

### 3.6 Sources and precedence

- **Directory sync** (#5016 §4.2, phase 1): the Entra Group Source reads `manager`, `jobTitle` and `department` with the `User.Read.All` it already holds; the Okta source reads the profile's `title`, `department` and manager with its existing `okta.users.read`; Google needs `admin.directory.user.readonly` next to today's group scope, and the admin page says so until it is granted. Each writes an `org_sources` row (`entra`, `okta`, `google`) and replaces it on every sync, which is the import contract that already exists.
- **Import** stays for HR exports and instances without a provider (BambooHR, Personio, HiBob, Workday: CSV or JSON in the existing `DirectoryRowIn` shape; a connector only if a customer asks).
- **Admin edit** for the exceptions, **self** for the Job Description and opt-outs. Precedence per field `admin > import > sync` as #5016 §4.2, with one addition: a `self` value exists only for the Job Description and always wins there.
- **Corrections.** The hack let people fill in their own manager on the org chart page. Under L1 that becomes "Report a correction" on the person's own card, which lands in the admin queue; the admin fixes it at the source or as an admin edit.

### 3.7 Switches and slices

Every slice is a feature under CONTRIBUTING's rule, Postgres only, verified by running it, with its user-docs page and changelog fragment; tests only as basic coverage of the new feature.

| Slice | Switch | Done when |
|---|---|---|
| **S1 People pages** over today's Directory: `/people`, `/people/{id}`, `/people/units/{path}`, the card popover, `directory_search`, user docs | `people` (new, rollout, off; requires `directory` on, else the pages say so) | A non-admin finds a colleague by name, sees their unit, manager and reports, and an agent answers the same from `directory_search`. |
| **S2 Directory sync** from Entra, Okta and Google into `org_sources` | `directory_sync` (new, rollout, off) | On an instance with an Entra Group Source, every signed-in person's manager and title appear without an import; the admin page shows the last sync and its counts. |
| **S3 Responsibilities**: Job Description on the person, Responsibility lines, derived ownerships, topic search, the `job_description` field on `directory_person` | `people` | A person publishes a Job Description; a colleague's agent asked "who owns Stripe reconciliation" names them and their escalation. |
| **S4 Agents under people**: agents panel, accountable/backup/escalation on agents, the orphan queue and transfer | `people` | Deactivating an owner produces one admin queue item whose single click moves their agents to the backup or manager; a person's card lists the agents they share. |
| **S5 Help Records and Capabilities**: #5016 layers 2 and 3 plus `record_help`, counts on cards, opt-outs, "who can help with…" | `capabilities` (new, rollout, off) | An agent records help; the receiver confirms with one click; the helper's card shows a count and only the two see the record. |

The hack's `org_chart` switch is not promoted. One switch gates one feature: the People section is one feature across S1, S3 and S4 (CONTRIBUTING: "a feature split across several PRs reuses its switch"); the sync and the capability layer are separable features with their own switch, as #5016 §11 already plans.

### 3.8 What this changes for #5016 and for `hack/workforce`

| | Keep | Change | Drop |
|---|---|---|---|
| **#5016** | Layers, principles, model, evidence kinds, confirmations, D1–D5, D7, phasing | Catalog becomes the People section with today's archetypes (§3.2); D6 narrows to accountable person, backup and the orphan queue (§3.4); Capability gets the `help_recorded` kind and the Help Record name (§3.5); the glossary gains Job Description and Responsibility next to Capability (§5) | Nothing |
| **`hack/workforce`** | Job Description (text, artifact publishing, topic search with `can_be_asked`), as the base of S3 | It moves from the Chief of Staff to the Directory person and gains Responsibility lines; `my_reports` and `manager_of` are already answered by `directory_person` | The `org_chart` tables, the artifact seeding from an employee table, and people editing their own manager on a page (§3.6) |

### 3.9 Agents in the structure come from ownership; hiring stays outside this plan

Showing a person's agents in the structure needs nothing new: `agents.owner_user_id` says whose they are, `name`, `description` and `role` say what they do, `status` tells a draft from a ready one, and the group grants say who else may run them. The People pages read these and show every agent under the person who owns it: on the card, in the unit, in the tree. Two small additions make the hierarchy the owner asked for: a `parent_agent_id` on `agents` (same owner, no cycles) for an agent under an agent, and a flag on an Agent Contact that marks it as the backup. Nothing else about an agent changes, and no agent is ever created or placed from these pages.

Hiring (the catalogue of professions, linked professions, onboarding and graduation, an identity at hire) is a separate line of work: the conversational agent creation on `main` (TEAG-1507, switch `agent_chat_setup`), the Bot Father design (PR #6745 to `rnd`), Petr Šimeček's phase 3 and the MAD³HACK plans. This plan only promises that whatever creates an agent, the agent appears under its owner the moment it exists, with no extra input, and that a backup, a parent agent or a unit can be set later. The owner decided on 7 Nov to keep hiring out of this plan.

## 4. Decisions for the owner

Each with the default the rest of this document assumes. **Decided 7 Nov 2026, Zdeněk delegated:** every decision below takes its default; §4.1 records the two refinements the build needed and how the slices are delivered.

- **D1 — A browsable People section for everyone signed in.** Confirm #4789's visibility and #5016 D2: every human account sees names, titles, units, reporting lines, Job Descriptions and the agents a person shares; `chain` mode (reporting lines only for the person, their chain and admins) stays the opt-in restriction. *Default: yes.* Accounts the Directory does not know are listed as "Not in the directory"; an admin may exclude groups (external guests) from the listing.
- **D2 — Responsibilities are a Job Description per person, declared by the person, distinct from Capabilities.** With optional Responsibility lines and derived ownerships beside them. *Default: yes.* Alternative: responsibilities only as Capabilities (#5016 alone), which leaves a new joiner with nothing to show until evidence accrues.
- **D3 — Agents are shown under their accountable person as tools, drawn as agents, with backup and escalation; an agent may have agents under it and lead an agent-led unit; a person never reports to an agent and an agent never has a manager.** *Default: yes* (§1.5, §3.4; the owner asked for agent hierarchies and agent departments on 7 Nov). What this document still argues against is isolved's framing: an agent as a colleague with a manager and a performance record.
- **D4 — Orphaned agents go to an admin queue with one-click transfer; nothing moves automatically.** *Default: yes.* Alternative: Entra's rule, automatic move to the manager; rejected because an agent's authority is its owner's.
- **D5 — Help Records: explicit `record_help` plus the automatic kinds; counts public, detail to the two parties, opt-out per person, off switch per instance.** *Default: yes, under the `capabilities` switch.* Open: whether counts are shown by default once the switch is on, or only after the person turns them on; EU customers may want the second. *Proposed: shown by default, per-person opt-out, admin can turn counts off instance-wide.*
- **D6 — Switches:** `people` (S1, S3, S4), `directory_sync` (S2), `capabilities` (S5); `directory` stays the prerequisite; the hack's `org_chart` is not promoted. *Default: as stated.* Alternative: fold `people` into `directory`, which would put a people page on every instance that already runs the directory for its leaderboard the day the code lands.
- **D7 — Sources:** `admin > import > sync` per field as #5016; `self` only for the Job Description; corrections are reported, not edited. *Default: yes.*
- **D8 — Order:** S1 → S2 → S3 → S4 → S5. *Default: yes.* Alternative: S2 first where the pilot instance has an Entra source and no import; S1 first otherwise, because it shows value with the data already imported.
- **D9 — TEAG-119's "access by org-chart level".** Stays outside this plan: #5016 D1 keeps units from granting access, and the way to "everyone under X may read Y" is a group derived from a unit (a Group Source of kind `directory`), granted like any group. *Default: record it as the follow-up, build nothing here.*
- **D10 — Where an agent's place is stored.** *Default:* derived from `agents`: the owner gives the accountable person and the unit, `parent_agent_id` (new, same owner, no cycles) gives the agent above it, an optional `unit_path` on the agent (new) places it in a unit other than the owner's, and the backup is a flagged Agent Contact. No second model, no identity needed. Making an agent a Directory row of its own (by its identity email, so Agnes and Google Workspace show the same manager) waits for the identity work and is not part of this plan.
- **D11 — One edge, two labels.** The data has one edge (a manager, as §7b and Google's `relations.manager` have it); the UI says "Reports to" for a person and "Accountable person" for an agent, never "manager" for an agent (D3). *Default: yes.*

### 4.1 What the delegated decisions settle (7 Nov 2026)

- **D5, resolved.** Once `capabilities` is on, helped counts are shown by default. A person turns their own count off on their Job Description (`show_help_counts`), and an admin turns counts off for the whole instance with the `instance.yaml` key `capabilities.help_counts` (default on, read on every call, in Instance settings). The records themselves are unaffected by either.
- **D6, refined.** `capabilities` requires `people` on, the way `people` requires `directory`; while `capabilities` is off, Help Records and Capabilities are hidden and their routes answer `409 capabilities_disabled`. Help Records therefore ship under `capabilities`, not under `people`, from the first PR.
- **D1, refined.** `chain` mode stays the opt-in restriction. An admin excludes groups from the listing with the `instance.yaml` key `people.hidden_groups` (group keys; default empty): their members are neither listed nor found, and their own card says so to them.
- **D3, kept whole.** The agent-led unit is built as a record of its own (`agent_units`: lead agent, name, created by whom and when) under the `people` switch, in the third PR below; its members are the agents under its lead, it sits under the lead's effective unit in the tree, and nobody reports to it.
- **D8, delivery order.** The slices land on `rnd` in three PRs, each behind its switch and each merged by the build once verified locally: **PR A** People section (S1, S3, S4 without the agent-led unit, S5 Help Records) from `claude/people-section-rnd`; **PR B** Directory sync (S2) from `claude/rnd-directory-sync`; **PR C** the agent-led unit and Capabilities (S4 remainder, S5 remainder: the Capability model, holder and receiver confirmations, the automatic evidence kinds, "who can help with…" on web, CLI and MCP) from `claude/rnd-agent-led-units-capabilities`. S1 goes before S2 because the R&D instance already has an imported directory (D8's own alternative), and S2 is built in parallel, not after.
- **D9.** Nothing built; recorded as the follow-up it names.
- **D2, D4, D7, D10, D11.** As stated. The plans: [`2026-11-07-people-section-rnd.md`](../plans/2026-11-07-people-section-rnd.md) (PR A, with the completion checklist for all three), [`2026-11-07-directory-sync-rnd.md`](../plans/2026-11-07-directory-sync-rnd.md) (PR B), [`2026-11-07-agent-led-units-and-capabilities-rnd.md`](../plans/2026-11-07-agent-led-units-and-capabilities-rnd.md) (PR C).

**Settled while building PR B and PR C (rozhodnuto 7. 11., Zdeněk delegoval):**

- An agent-led unit is marked with an **Agent-led** badge in Units, the tree and `PlaceSection` instead of the dashed outline the prototype drew; the badge reads in both themes and on a plain list.
- Directory sync merges **per field across providers**: each of unit, manager and title takes the best non-empty value (fresh before stale, then Entra, Okta, Google), so one provider's gap never hides another's value. An admin correction turns only the corrected field into an admin value; the other synced fields keep their provenance and keep updating.
- `/documentation/admin-directory` came to `rnd` unchanged from #6748 (still open on `main`), because Admin → Directory links to it; the Directory sync section is appended to it, and `people.md` links there.
- `DELETE /api/directory/me/capabilities/{id}` answers 200 with the Capability, since retiring a declared one and dismissing a proposed one differ and the CLI and web say which happened. In the Inbox, "Not sure" (an explicit `capability_id: null`) links no Capability; omitting the key keeps the suggestion.
- Tracking for this build is on GitHub issues (#6806, #6825, #6826), not Linear.

## 5. Glossary decision

Nothing in `GLOSSARY.md` changes in this PR: no term is introduced until a slice builds it. The terms the slices will add, so the discussion can use them now:

- **Directory**, **Unit** — unchanged (already in the glossary). The section label is **People**; "org chart" stays on the avoid list except for a drawing.
- **Job Description** _(not built yet)_: what one person declares they own and should be contacted about, with the topics they do not handle, published for everyone signed in to read; also the agent work loop's name for the same thing on an agent. _Avoid_: profile text, bio, role description, Capability (confirmed by others, not declared).
- **Responsibility** _(not built yet)_: one line of a Job Description, searchable, with an optional topic and backup; the same word the agent work loop design uses for an agent. _Avoid_: duty, accountability, function.
- **Help Record** _(not built yet)_: one piece of Capability evidence read as "X helped Y with Z": who, what, for whom, when, and whether the receiver confirmed it. _Avoid_: kudos, credit, thanks, contribution (a Chat Channel contribution and a marketplace contribution are different things), assist.
- **Agent-led Unit** _(not built yet)_: a Unit led by an agent instead of a person, whose members are agents, under the accountable person of its lead; it never holds a person. _Avoid_: agent department, agent team, bot squad.
- From #5016 §13 when built: **Membership (Directory)**, **Reporting Line**, **Capability**, **Capability Catalog**.
- **Accountable person**, **Backup**, **Escalation** on an agent: the agent work loop design's words; they describe the owner and two people named by them, and grant nothing.

## 6. Non-goals

- HR system functions: headcount, compensation, reviews, employment dates, cost centres (L8, #5016 §7).
- Performance reviews, goals or a "manager" for agents; a person reporting to an agent; any "AI employee" framing in UI text, docs or changelog (§1.5).
- A drawn org chart in S1; the tree view is the chart. A diagram can be generated from the same data later.
- Units granting access (D9); SCIM provisioning of accounts; Slack profile sync; a cross-instance directory.
- Inferring expertise from private conversations (ticket 06).

## 7. Open questions and risks

- **Personal data.** Help counts derived from usage are personal data about both parties; the opt-outs and the instance switch in D5 are the mitigation, and the user-docs privacy page must describe them before S5 ships.
- **Email as the key.** The Directory keys on email; the hack and #5016 bind to `users.id` at first sign-in. A person who changes address needs the import to carry both or an admin merge; #5016 §4.1 covers the binding, not the rename.
- **Several units, dotted lines.** The Directory holds one unit and one manager per person; #5016 models memberships and dotted reporting lines but defers their UI to v3. S1 shows what the data has.
- **Instances without a provider.** CSV import stays the only feed; the admin page must make that path obvious.
- **Contractors and guests.** Whether non-employee accounts appear in People is the admin's listing choice in D1; the default lists every human account.
- **Load on sync.** Reading `manager` per user on Graph is one call per person; the existing per-user background resync cadence (#5016 §4.2) bounds it.
- **Agent hierarchies and authority.** A child agent runs under the same accountable person as its parent, so a hierarchy never widens what any agent may reach; the open question is whether a child may be *shared* more widely than its parent (proposed: no, sharing is per agent and a child's reach is capped by its parent's).

## Sources

Directories and org charts: [Sift vs ChartHop (G2)](https://www.g2.com/compare/charthop-vs-sift-sift), [Pingboard vs Sift (G2)](https://g2.com/compare/pingboard-vs-sift-sift), [best org chart tools (People Managing People)](https://peoplemanagingpeople.com/tools/best-org-chart-tools), [org chart software (Gartner)](https://www.gartner.com/reviews/market/org-chart-software), [Slack Atlas](https://slack.com/atlas) and [Customise profiles with Slack Atlas](https://slack.com/intl/en-gb/help/articles/22467765879315-Customise-profiles-with-Slack-Atlas), [Google Directory API users](https://developers.google.com/admin-sdk/directory/v1/reference/users) and [manage users](https://developer.google.com/admin-sdk/directory/v1/guides/manage-users).

Roles and accountabilities: [Functionly accountability map](https://www.functionly.com/orginometry/organizational-accountability/accountability-map), [Functionly positions, roles, responsibilities](https://functionly.com/help/understanding-positions-roles-responsibilities), [Peerdom (Software Advice)](https://www.softwareadvice.com/product/508594-Peerdom), [Holaspirit (GetApp)](https://www.getapp.com/hr-employee-management-software/a/holaspirit).

Expertise: [Glean expert search](https://docs.glean.com/tools/glean/expert-search), [About Glean Search](https://docs.glean.com/administration/search/about), [Glean people lookup skill](https://skills.sh/gleanwork/claude-plugins/people-lookup), [Microsoft Graph people insights](https://learn.microsoft.com/en-us/graph/people-insights-overview), [Steegle.One AI People Search](https://one.steegle.com/blog/introducing-ai-people-search-steegle-one).

Agents in the organization: [Workday Agent System of Record generally available](https://blog.workday.com/en-us/managing-ai-powered-future-of-work.html), [Workday ASOR product page](https://www.workday.com/en-gb/artificial-intelligence/agent-system-of-record.html), [Workday admin guide: register external agents](https://doc.workday.com/admin-guide/en-us/workday-ai/agents/external-agents/register-and-authenticate-external-agents.html), [TechCrunch on ASOR](https://techcrunch.com/2025/02/11/workday-launches-a-platform-for-enterprises-to-manage-all-of-their-ai-agents-in-one-place), [Entra Agent ID owners, sponsors and managers](https://learn.microsoft.com/en-us/entra/agent-id/agent-owners-sponsors-managers), [Agent registry convergence](https://docs.azure.cn/en-us/entra/agent-id/agent-registry-convergence), [Entra agent users (entrabot)](https://microsoft.github.io/entrabot/platform-learnings/entra-agent-users/), [isolved Agent View release](https://www.manilatimes.net/2026/10/21/tmt-newswire/globenewswire/isolved-places-ai-agents-on-the-org-chart-alongside-people-advancing-workforce-capital-management/2450754), [isolved AI agent management](https://www.isolvedhcm.com/ai-analytics/ai-agent-management), [ServiceNow AI Control Tower launch](https://www.businesswire.com/news/home/20250506205072/en), [ServiceNow AI Control Tower 2026 expansion](https://s205.q4cdn.com/916135447/files/doc_news/ServiceNow-expands-AI-Control-Tower-to-discover-observe-govern-secure-and-measure-AI-deployed-across-any-system-in-the-enterprise-2026.pdf), [Slack: turn agents into teammates](https://slack.com/blog/news/turn-agents-into-teammates-with-slack), [Forrester predictions 2026](https://forrester.com/blogs/predictions-2026-ai-agents-changing-business-models-and-workplace-culture-impact-enterprise-software).

The counter-signal: [Lattice scraps plans (SHRM)](https://shrm.org/topics-tools/news/technology/lattice-scraps-plans-to-treat-ai-bots-as-employees-after-backlash), [Inc. on Lattice](https://www.inc.com/ben-sherry/nevermind-hr-company-lattice-decided-to-bring-ais-into-org-chart-then-changed-its-mind.html), [HBR: Research: Why You Shouldn't Treat AI Agents Like Employees](https://store.hbr.org/product/research-why-you-shouldn-t-treat-ai-agents-like-employees/H096FN), [AHRI summary](https://www.ahri.com.au/?p=683232), [Charter summary](https://www.charterworks.com/why-you-shouldnt-give-ai-agents-a-name/), [Fortune on the BCG study](https://fortune.com/2026/05/28/ai-employees-org-chart-human-workers-blame-errors-bcg-study/), [MIT IDE: adding AI to the org chart](https://ide.mit.edu/insights/adding-ai-to-the-org-chart-do-it-with-intention/).
