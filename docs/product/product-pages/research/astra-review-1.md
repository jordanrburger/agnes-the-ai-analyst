## 1. Fit to intent

**The set has the three-layer outline, but it does not yet achieve the three-layer reading experience.** It is a feature inventory with business introductions, followed by an architecture reference. Several claims also promise stronger guarantees than the code provides.

Reviewed all 13 English pages and spot-checked Czech P5 and P10 against checkout `9010741966af`. Verification was static: code, routes, command definitions and switches—not a deployed instance. No files were changed.

**Layer 1: the front page is too long and too product-internal.**

[p00-front.en.md](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p00-front.en.md) opens with:

> “One governed home for the data, agents, skills, memory and apps your organization's AI works with.”

That assumes readers already understand why those five categories belong together. Explain the job first: ask questions about company information, automate recurring work, and share useful results—with controlled access.

The front page contains approximately **1,300 words of reader-facing prose**, excluding illustration specifications and source comments. Eleven equally weighted pillars, a scenario, personas, release notes and badge explanations make it a catalog rather than an introduction. “Durable runs,” “Definitions,” “Purchased Access” and “MCP” arrive before the reader needs them.

**Layer 2: the business-to-code sequence exists, but the business half is overloaded.**

The visible “Below: for builders” divider follows the brief. However, sections above it contain roughly **900–1,450 words per page**, excluding screenshot specifications. Several are mini manuals:

- P4 exposes old and rebuilt memory implementations.
- P5 includes queue deadlines, backend requirements and durable-run infrastructure.
- P10 mixes buyer questions, administrator procedures, privacy controls and operational details.

The technical halves predominantly enumerate commands and extension points. They seldom provide one complete example with prerequisites, inputs, expected output and failure handling.

**Layer 3: T is not sufficient as the sole starting document for a coding agent.**

[t-technical-deep-dive.en.md](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/t-technical-deep-dive.en.md) says:

> “Every path, route, CLI verb and MCP tool name below was checked against the code…”

Yet its authentication description is wrong, and its query-mode table invents a `push` mode; see section 3.

Its “Hackathon starter” offers seven project ideas, but no executable starting path. Add:

- A choice between **building against Agnes** and **changing Agnes itself**.
- Required runtime, configured services, switches and credentials.
- One minimal project from setup to observable result.
- Expected responses and relevant errors.
- Targeted verification and cleanup.
- Concrete setup-document links.
- A downloadable Markdown bundle containing the referenced contributor instructions.

The missing finished illustrations are **not** a draft defect: the brief explicitly requests shot lists.

## 2. Structure

The 11 pages can remain, but they should not be 11 equally prominent front-page choices.

| Pages | Problem | Change |
|---|---|---|
| P1 / P9 | Both describe ways to reach Agnes. P1 owns browser/Slack; P9 owns external assistants and terminal tools. The distinction is not obvious from the titles. | Keep both; name the distinction explicitly: **Chat with Agnes** versus **Connect your existing tools**. |
| P2 / P3 | “Trusted data” and “Trusted numbers” imply guarantees and initially sound interchangeable. | Keep separate: **Company data and access** versus **Metrics and business definitions**. |
| P4 | Corporate rules, document search, graph facts, personal preferences, agent notebooks and memory mining are crowded into one pillar. | Start with three reader questions: “Find documents,” “Apply company knowledge,” “Remember preferences.” Put implementation generations below the builder divider. |
| P5 | Agent creation and automation belong together, but “durable runs” is infrastructure presented as a customer capability. | Organize around interactive assistance, scheduled work and event-driven work. |
| P6 / P7 | Both promise dashboards, live data and forms. Their current cross-links draw a false read-versus-interact boundary. | Explain the actual choice: a published document with document collaboration versus an application with its own runtime and workflow. |
| P8 | Library, stack, Store, Flea Market, Curated Marketplace, skills, plugins and connections compete for attention. | Teach skill versus plugin first. Explain distribution locations only when readers need to find or publish something. |
| P10 | Security, deployment, identity, audit, privacy, cost and notifications form a catch-all. | Keep governance here; move everyday notification behavior into the workflows that generate it. |
| P11 | An experimental purchasing capability receives the same prominence as data access and chat. | Retain the deep page, but place it in an explicitly experimental front-page group. |

Three business questions are insufficiently answered:

1. **What must my organization provide before this works?** Data access, model configuration, administrators and—for some features—additional deployment setup.
2. **Where does information go when I use an external assistant?** “Self-hosted” and “no phone-home” do not explain the data flow to the user’s chosen AI tool.
3. **When should I choose a chat, an agent, an artifact or an app?** The set needs a short decision table, not another capability list.

Shared conversations are also underrepresented. T mentions:

> “SessionPrincipal (co-driven chat: intersection of live participants)”

But P1 does not explain this collaboration mode. The user guide explicitly identifies shared/co-drive conversations in [app/user_docs/chats.md:200](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/user_docs/chats.md:200). Either document the user-facing capability with its prerequisites or explain why it is excluded.

## 3. Factual errors and verified claims

I checked **22 concrete claims** across the set. The first 14 need correction or qualification; the remaining eight identify verified examples and defaults.

### Claims needing correction

**1. P0/P2: shared agents do not necessarily have only the caller’s resource grants.**

P0:

> “exactly the access that person has”

P2:

> “Agents never exceed the access of the person they work for.”

P5 itself says colleagues use an agent with its owner’s access. The implementation separates the agent’s resource authority from the caller identity used for row policies: [app/auth/session_principal.py:50](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/auth/session_principal.py:50).

**Correction:** distinguish direct user access, authority intentionally shared through an agent, and caller-bound row policies. Do not sell them as one identical permission set.

---

**2. P3: semantic constraints do not block query execution.**

[p03-trusted-numbers.en.md:173](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p03-trusted-numbers.en.md:173):

> “before it runs, so the rule is enforced”

And:

> “the validator stops a query that forgets them”

The query executes first; semantic validation is attached afterwards. The implementation explicitly says it “never blocks,” changes no status code and alters no rows: [app/api/semantic_models.py:1500](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/semantic_models.py:1500), [app/api/query.py:2502](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/query.py:2502).

**Correction:** “Agnes instructs agents to use registered definitions and adds advisory warnings for detected constraint violations.” Remove the guaranteed “same number” implication.

---

**3. P1/P0/P3: the Sources UI does not guarantee complete provenance for every numerical answer.**

[p01-ask-agnes.en.md:16](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p01-ask-agnes.en.md:16):

> “Under every answer it lists the sources it used”

The UI can display **“none declared”**. When no sources are declared and no figure is detected, it can display no row at all: [app/web/static/js/chat.js:3158](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/web/static/js/chat.js:3158).

**Correction:** describe declared sources, verification markers and missing-source warnings. Do not imply an exhaustive execution-derived provenance record.

---

**4. P2: `server-only` does not categorically prevent filtered data reaching a laptop.**

[p02-trusted-data.en.md:122](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p02-trusted-data.en.md:122):

> “it is never copied to anyone's computer”

`agnes pull` can create caller-filtered snapshots of eligible policy-protected server-only tables. The implementation applies eligibility checks and a size cap: [cli/lib/pull.py:1222](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/cli/lib/pull.py:1222), [cli/lib/pull.py:2991](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/cli/lib/pull.py:2991).

**Correction:** “The shared table file is not distributed; eligible caller-filtered snapshots may still be downloaded.” P10’s snapshot statement needs the eligibility qualification too.

---

**5. P0/P2: warehouse safeguards are not universally scan caps.**

P2:

> “a safety cap on how much one question may scan”

Databricks caps **returned bytes**, not warehouse scanning or compute expenditure. Its code explicitly distinguishes the two: [connectors/databricks/remote.py:19](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/connectors/databricks/remote.py:19).

**Correction:** say safeguards vary by engine: BigQuery scan estimates/caps; Databricks result-size caps. P2’s builder section already makes this distinction—the business section must retain it.

---

**6. P10: direct person-level sharing exists.**

[p10-governance.en.md:46](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p10-governance.en.md:46):

> “Nothing is granted to a person directly.”

Artifacts have direct user grants, stored in `artifact_user_grants`: [src/repositories/artifacts_pg.py:1948](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/src/repositories/artifacts_pg.py:1948).

**Correction:** “Core resource access uses groups and grants; some features, including Artifacts, also support named-person sharing.”

---

**7. T: agent CRUD is not uniformly session-only.**

T:

> “CRUD at `/api/v1/agents*` (session auth only, not a PAT)”

Agent listing accepts user PATs, including stack-surface PATs; updates accept qualifying user PATs. Creation, scope changes and token issuance have different gates: [app/api/agents_admin.py:822](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/agents_admin.py:822), [app/api/agents_admin.py:948](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/agents_admin.py:948).

**Correction:** replace the blanket statement with an operation-by-operation authentication table.

---

**8. P5: admins can delete agents they do not own.**

[p05-agents.en.md:146](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p05-agents.en.md:146):

> “Only the owner changes or deletes an agent.”

An admin deletion route exists: `DELETE /api/admin/agents/{agent_id}`. Admins can also revoke an agent’s tokens: [app/api/admin_agents.py:216](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/admin_agents.py:216).

**Correction:** owner-managed configuration, with explicit administrative deletion and token-revocation powers.

---

**9. P5: the listed switches are not all editable in Server configuration.**

P5 introduces them as:

> “Switches (in `/admin/server-config`)”

`agent_profiles` and `agent_inbound_triggers` are `editable=False`; their lock reasons require static configuration/environment changes, with restart for profiles: [app/switches.py:926](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/switches.py:926).

Artifacts and data apps also have deployment prerequisites and locked activation settings.

**Correction:** distinguish **admin-configurable** from **operator setup required**. The badge can stay, but its activation instructions must be accurate.

---

**10. P7: `/apps/<slug>/` is a misleading default launch address.**

P7’s screenshot and walkthrough use:

> `path: /apps/<slug>/`

Ordinary main-origin serving is refused by default. The supported isolated-origin path is the app subdomain; previews and explicitly permitted same-origin deployment are exceptions: [app/api/data_apps_proxy.py:481](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/data_apps_proxy.py:481).

**Correction:** tell users to open the app’s provided URL. Explain the isolated subdomain in the builder section.

---

**11. T: `push` is not a `query_mode`.**

T’s table labels a row:

> “push (Jira)”

Jira writes `query_mode='local'`: [connectors/jira/extract_init.py:116](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/connectors/jira/extract_init.py:116).

**Correction:** keep `local`, `materialized`, `remote` as query modes. Describe webhook/push updates separately as an ingestion mechanism.

---

**12. P8: not every Store upload immediately receives both review stages.**

[p08-skills-and-plugins.en.md:96](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p08-skills-and-plugins.en.md:96):

> “checks every Store upload in two stages”

Private uploads defer model review until publication/sharing. Disabling guardrails also changes the approval path: [app/api/store.py:3571](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/store.py:3571).

**Correction:** describe the default publication-review workflow and explicitly distinguish private drafts and disabled guardrails.

---

**13. P5: `daily 07:00` does not mean weekdays.**

P5:

> “adds a schedule `daily 07:00` on weekdays”

The parser treats daily schedules as daily. Weekday selection requires cron: [src/scheduler.py:269](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/src/scheduler.py:269).

**Correction:** use `cron 0 7 * * 1-5`, explicitly UTC. The later example uses Monday-only cron, so choose one scenario and keep it consistent.

---

**14. P4: on-demand SharePoint reindexing has an omitted exception.**

[p04-company-knowledge.en.md:30](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p04-company-knowledge.en.md:30):

> “Any reader of a collection can ask to reindex one folder right away”

The implementation refuses anonymized-only scopes with `ANONYMIZED_SCOPE`: [connectors/sharepoint/folder_reindex.py:275](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/connectors/sharepoint/folder_reindex.py:275).

**Correction:** qualify this as supported, non-anonymized SharePoint folders, subject to access checks.

### Additional verified claims

These checks establish code presence and contract shape, not successful deployment.

| # | Draft claim | Verification |
|---|---|---|
| 15 | P1: “Web chat is off by default.” | `chat.default=False`, [app/switches.py:381](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/switches.py:381). |
| 16 | P1/T: create a session, then send `{"input":"…"}` to `/api/v1/sessions/{id}/messages`. | Routes, body field and returned `session_id` match [app/api/agent_sessions.py:503](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/agent_sessions.py:503). |
| 17 | P4: `agnes collections search … --collection …`; MCP `collections_search` and `graph_search`. | CLI option exists in [cli/commands/collections.py:188](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/cli/commands/collections.py:188); both tools exist in `foundation_tools.py`. |
| 18 | P5: agent notebook mode defaults to `propose`. | Repository and model defaults agree: [src/models/agents.py:69](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/src/models/agents.py:69). |
| 19 | P6: `agnes artifact settings <id> --status final --presentation start`. | The command and presentation value exist: [cli/commands/artifact.py:1482](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/cli/commands/artifact.py:1482). |
| 20 | P7: three apps per person and 30-minute idle timeout by default. | Defaults are `3` and `1800` seconds: [app/api/data_apps.py:188](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/data_apps.py:188). |
| 21 | P9: `agnes auth login --server …`; browser login produces a 90-day token. | Command and login contract match [cli/commands/auth.py:252](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/cli/commands/auth.py:252). |
| 22 | P11: wallet off, intent check on, new wallet uses Base Sepolia. | Switch defaults match [app/switches.py:1009](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/switches.py:1009); network fallback matches [app/api/wallet_purchases.py:364](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/wallet_purchases.py:364). |

The sampled MCP names—including `agent_ask`, `agent_job_get`, `artifact_create`, `artifact_update`, `data_app_table_declare`, `library_list`, `skills` and the wallet tools—exist in [foundation_tools.py](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/app/api/mcp/foundation_tools.py).

## 4. Consistency across pages

**Permission explanations contradict one another.**

- P0: “exactly the access that person has.”
- P5: “Colleagues use the agent with *your* access.”
- P7: “Owner mode … everyone who opens it sees what you see.”
- P10: “Nothing is granted to a person directly.”
- P6: “Share with groups and people.”

These are not wording differences. They change what a reader believes sharing authorizes.

**Status vocabulary is not applied consistently.**

[p06-artifacts.en.md:307](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p06-artifacts.en.md:307) puts “New artifacts list” under:

> “Not available yet”

Then says it is:

> “shipped behind a separate preview switch”

That is shipped preview functionality, not designed-but-unshipped work. `artifacts_list_preview` exists and defaults off.

P2 labels its multi-source capability “Available,” including SharePoint, then later says SharePoint is off by default. The brief requires mixed statuses **per capability**, not a correction several sections later.

P0 defines Available as:

> “On by default on every instance.”

That obscures backend, provider, permission and deployment requirements. Keep the status badge, but add a separate prerequisites line.

**Naming hides the UI destination.**

“Trusted numbers” means **Definitions**; “Publish and collaborate” means **Artifacts**; “Company knowledge” spans several destinations. Use the product/UI name beside each outcome title.

P8’s:

> “Store … some pages call it the Flea Market”

documents terminology drift instead of resolving it. Pick the canonical term; mention a legacy label once if users still encounter it.

**The artifact/app boundary contradicts the capabilities.**

P6 sends users to apps:

> “when people need to click and enter data, not read”

But P6 itself offers forms, interactive charts and live queries. Explain the runtime/workflow distinction instead.

**Czech spot-check: P5 and P10 need a shared editorial pass.**

- P5 uses `[Status (Czech label): Available … Admin turns on … Experimental]`, English badge words inside Czech copy.
- P10 uses the Czech badge words, with inconsistent capitalisation of "Admin turns on".
- P5’s Czech for **“Triggers are signed, fenced and limited”** translates technical “fencing” literally.
- P10’s Czech for **“Agents are restricted ‘principals’”** is not useful Czech for restricted principals.

See [p05-agents.cs.md:215](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p05-agents.cs.md:215) and [p10-governance.cs.md:232](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/pages/p10-governance.cs.md:232).

Both preserve the corresponding English factual mistakes. Translation parity is not factual validation.

The brief also requires identical section IDs, but the files use translated headings without explicit stable IDs. Unless the renderer supplies a mapping, heading-derived anchors will differ across languages.

## 5. Readability for business users in sections 1–5

**Cut approximately one-third of the business sections.** The problem is repeated explanation and excessive breadth, not merely technical vocabulary.

| Page | What to cut or move |
|---|---|
| P1 | Reduce the capability list to asking, checking evidence, working with files and choosing channels. Move data-overview mechanics and detailed voice limits down. |
| P2 | Move the `local/materialized/remote` table below the builder divider. Business readers need “copied periodically” versus “queried live,” with freshness and cost implications. |
| P3 | Replace “canonical” with “agreed.” Move grain, SQL variants and six-domain coverage details out of the introductory cards. |
| P4 | Remove “corporate memory, rebuilt” and pipeline retirement from the business half. Describe what works today and the controls users actually encounter. |
| P5 | Move “durable runs,” Postgres and queue deadlines down. Replace token terminology with a short explanation of the chosen usage limit. |
| P6 | Consolidate the long capability list into publishing, sharing, reviewing, live data and presentation. Put expiry, covers, watches and knowledge-map details underneath those groups. |
| P7 | Remove the unsupported “two-week queue” versus “conversation in the afternoon” comparison. It reads like a delivery-time promise. |
| P8 | Do not explain eight distribution concepts before the reader has used one skill. |
| P9 | Keep the business section about tool choice and what becomes available. Move hooks, reload commands and client registration details down. |
| P10 | Organize around access, data movement, approval, privacy and cost. Move switch names and backend requirements to setup notes. |
| P11 | Explain the bounded purchasing task first. Move x402, USDC and blockchain mechanics below the divider while keeping experimental status and financial controls prominent. |

Repeated “Before/After” passages also overstate the baseline. P1 says:

> “Without Agnes each one becomes a request to an analyst, a wait…”

P7 says:

> “Until now that meant a separate project…”

Neither is universally true. Describe the specific problem Agnes addresses without pretending alternatives do not exist.

## 6. Top 10 changes, ranked by impact

1. **Rewrite the permission story across P0/P2/P5/P6/P7/P10/T.** Explain direct access, shared-agent authority, owner-mode publication and viewer-bound policies consistently.
2. **Remove false guarantees about correct numbers and enforcement.** Fix P3’s blocking-validator claim and qualify “every agent,” “same number” and complete Sources promises.
3. **Correct the data-export and warehouse-cost explanations.** Distinguish shared parquet distribution, filtered snapshots, scan caps and result-size caps.
4. **Replace the front-page inventory with a short orientation.** Target roughly 500–700 words: what Agnes does, three representative jobs, who it serves and clear next steps.
5. **Give T one runnable starter project.** Include prerequisites, credential type, commands, expected result, errors, verification and cleanup.
6. **Separate status from prerequisites.** Keep the agreed badges; add backend, provider, grant and operator-setup requirements. Move shipped previews out of “What’s next.”
7. **Add a “Which should I use?” comparison.** Chat, agent, artifact and data app; include who maintains it and whose data it exposes.
8. **Shorten the business halves by about one-third.** Move implementation generations, infrastructure behavior and command details below the divider.
9. **Standardize terminology and bilingual navigation.** Canonical UI names, one Czech badge vocabulary, explicit shared section IDs and working related-page links.
10. **Make verification maintainable.** Record the reviewed commit/date, retain claim-level code references, validate examples and link targets, and replace “last six weeks” with a dated release window.