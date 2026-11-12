# Agnes feature map: why, value, status (research for product docs)
As of 2026-10-09. Repo: agnes-the-ai-analyst worktree. Latest cut: CHANGELOG 1.5.1 (2026-10-08). `changelog.d/*.md` = merged but not yet cut ("Unreleased").
Paths: SPEC = docs/superpowers/specs/, ADR = docs/adr/, DOCS = docs/.
Caveat on versions: CHANGELOG has been renumbered/restructured (0.x -> 1.0.0 on 2026-09-16), so older version cites below are approximate; spec file-date is the safer "designed on" evidence.
Switch defaults come from app/switches.py (resolution: env > admin server-config overlay > instance.yaml > default; docs/feature-flags.md). Rule: new user-visible features default OFF.

Product framing (docs/product/vision.md, status "MVP draft, decisions open"): one instance = one organization (no tenant boundary; separate customers = separate instances); four user kinds: Analyst (CLI + Claude Code/Codex), Business user (web chat, Slack, Telegram, data apps), Administrator, External caller (agent API/MCP/PAT). Target-customer decision V2 proposes mid-size data teams (100-2000 people). Primary-user decision V3 is still open. License PolyForm Small Business.

---
## 1. Chat & sessions
Problem/value: zero-install access to the full Agnes harness (skills, marketplace, slash commands, `agnes` CLI, sub-agents) from `/chat` and Slack, with per-session sandbox isolation (DOCS cloud-chat.md: "A zero-install web chat at /chat and a Slack DM bot, both backed by a per-session agent sandbox"). Built-in "remembers you" and a landing page driven by what the instance really has.
Key decisions:
- Providers: `chat.provider` default `kai-agent` (embedded kai-agent turn engine); docker/E2B alternatives. DOCS cloud-chat.md.
- Chat sessions are decoupled from the WebSocket: a run survives reload/tab close, partial answers persist (pause/resume). SPEC 2026-06-10-chat-session-pause-resume-design.md.
- Every web session runs as the user's auto-created default agent. SPEC 2026-09-30-chat-user-memory-on-engine-design.md.
- Chat landing: capability-derived suggestions, click = send, empty instance tells the truth (no confident questions about data that isn't there). SPEC 2026-09-11-chat-landing-design.md.
- Approvals/questions mid-turn, plus artifacts, are carried on the agent-session API (SSE) so CLI/desktop clients get the same cards; unattended sessions auto-deny. SPEC 2026-09-15-agui-approvals-artifacts-design.md; agent-less sessions resumable via /api/v1/sessions. SPEC 2026-09-15-agentless-sessions-v1-api-design.md.
- Next-action chips ("suggested actions") feed back into corporate memory. SPEC 2026-09-16-next-actions-memory-loop-design.md.
- Chat data overview in workspace. SPEC 2026-09-30-chat-data-overview-in-workspace-design.md.
- Admin-authority signalling: sandbox broker credential carries no admin authority (1.5.1 Changed). SPEC 2026-09-02-chat-admin-authority-signalling-design.md.
- Conversation limits visible before they bite (`GET /api/me conversations {running, limit}`, `agnes status`) - changelog.d/3616-agent-run-limits.md.
Status: SHIPPED. `chat` switch default off in switches.py (chat.enabled), chat.provider default kai-agent; `chat_approvals` default on; `chat_user_memory` and `chat_data_overview` switches default OFF (features.*). Chat memory server+chat merged 2026-10-05 (SPEC chat-user-memory header "built - #3352, #3361, #3426, #3436"); CHANGELOG 1.5.0 "Web chat shows what the agent wants to remember, and you decide" / "Start a conversation without memory". Keyboard shortcuts (Ctrl+Shift+O new chat), global Search in 1.5.1.
Deep dive: DOCS cloud-chat.md (2024 lines), cli-chat-jsonl.md, chat-keyless-auth.md, SPEC chat-landing, pause-resume, agui-approvals.

## 2. Agent profiles, agent API, delegation, switchboard, schedules, builder
Problem/value (SPEC 2026-07-21-agent-profiles-and-agent-api-design.md "Motivation"): users compose a personal stack (plugins/skills, MCP connections, RBAC-scoped data, memory) but could only use it interactively. Wanted: (1) name and scope a specialized agent ("Sales reporter"), (2) hand ONE credential to automation (cron, n8n, another system) and get answers programmatically, (3) run the composed agent from a terminal with LLM billing handled centrally - user never holds an Anthropic key.
Key decisions:
- Named agent profiles + Agent-as-API `POST /api/v1/agents/{slug}/responses` with idempotency keys; LLM broker extended into per-agent token budgets/model pin. SPEC 2026-07-21-agent-profiles-...; DOCS api-reference.md.
- Agent scope enforced live (not at creation). SPEC 2026-07-25-agent-scope-live-enforcement-design.md.
- Schedules are a property of the agent, no new engine; run through `agent_response` job. Cron previously assumed external. SPEC 2026-08-17-agent-schedules-design.md.
- Surface bindings (Slack channel -> agent) and grant-based mutating MCP tools so agents can have side effects; driving case: announcement-channel -> CMS draft agent. SPEC 2026-08-17-agent-surface-bindings-and-mutating-grants-design.md.
- `agent_runs` = single record of "an agent did something", every surface (rail presence, attention, /agents/<slug>) a projection. Wave 1 shipped; waves 2-6 proposal. SPEC 2026-09-09-agent-operations-surface-design.md (+ mock html).
- Autonomous coding agents: vault, unattended approvals, inbound triggers (webhook), execution profiles; driver = ticket-in -> draft-PR bot moved off a standalone Cloud Run service. Generic capability, inert until owner configures. SPEC 2026-09-23-autonomous-coding-agents-design.md; DOCS agents.md.
- Builder runs on the chat engine (streaming, can ask questions, can open catalog) instead of one-shot LLM call. SPEC 2026-09-21-agent-builder-on-engine-design.md; preview pane 2026-09-25-agent-builder-preview-pane-design.md.
- Git-bound system prompts (agents/ dir in the IWT repo; editor goes read-only; drift surfaced). SPEC 2026-09-21-git-bound-agent-prompts-design.md.
- Jobs complete when the turn ends, not when a worker slot notices (dev queue backed up for hours: 22 of 32 queued were agent_response). SPEC 2026-10-06-agent-job-completion-design.md (status: proposal) -> switch `agent_job_durable_runs`.
- Owner chooses per connection whose sign-in a shared agent uses; shared-agent tool calls record who drove (1.5.1).
- Run cancellation: `agent_run_cancel` switch; run-end reasons; transcripts (`agnes agent run show --transcript`). changelog.d/3583-*, agent-run-transcript.md.
- Agent notebook (memory) note add/edit/restore by owner (1.5.1).
- Voice + switchboard: see section 11 (Voice).
Status: SHIPPED. `agent_profiles` default ON; `agent_inbound_triggers` default OFF; `agent_job_durable_runs` default OFF (1.5.1); `agent_run_cancel` default OFF (changelog.d). Agent API earliest 0.74.x (2026-07-15), profiles 0.77.0 (2026-07-28). `agnes agent create/update/ask --background/job` in 1.5.1. Wave 1 of operations surface landed 2026-09-11.
Deep dive: DOCS agents.md (owner/operator guide), api-reference.md; SPEC agent-profiles, agent-operations-surface, autonomous-coding-agents.

## 3. Artifacts (publishing, sharing, content/design systems, forms, live data, comments, presenting)
Problem/value: a self-contained HTML/Markdown document an agent or user publishes from Agnes, readable at a stable link, commented inline, improved via proposed versions - a port of KBC Artifact Hub into Agnes identity and storage (SPEC 2026-09-15-publications-design.md section 1). Live data replaces "the simple-dashboard use of a BI tool for the common case" (SPEC 2026-09-22-artifacts-wave2-design.md).
Key decisions:
- Two hosts: main origin (REST, /artifacts pages) + separate reader host (`artifacts.host`) with stricter security posture. Roles Reader/Commenter/Editor; versions immutable, head can be pinned; draft/final; trash/restore/purge; passwords; link rotation. DOCS artifacts.md.
- Postgres-only (refuses DuckDB app-state); bytes in S3-compatible object store (also local-disk single-host, native GCS keyless). ADR 0006, 0007 (raw download mode), 0008 (store creds in vault), 0009 (reader-host TLS), 0010 (GCS native) - all accepted.
- Wave 2 principle: simplest thing a PM can try; every switch per artifact, off by default. Live data: `data_mode` none|shared|viewer, service-account identity for shared, `refresh_min_interval_s` default 3600, `remote_allowed`, `public_snapshot_allowed`. Readership analytics + webhooks/watches, guest proposals. SPEC 2026-09-22-artifacts-wave2-design.md; DOCS artifacts.md "Live data".
- Share with individual people (not just groups), status bars (draft/validity/"data held"), presentation mode (full-screen slides, keyboard paging, deep link). SPEC 2026-09-25-artifact-people-sharing-presentation-bars-design.md. Per-user grants limited to artifacts (generic resource_grants unchanged).
- Expiry reminders (email, Telegram/Slack, webhooks, optional agent) + workspace-wide OTLP usage telemetry. Expiry only marks content out of date, never revokes. SPEC 2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md.
- Ask Agnes in Artifacts: companion chat read-only (select passage/chart -> ask), writes (comment, version) in normal chat where approval cards exist; signed-in users only. SPEC 2026-09-27-ask-agnes-in-artifacts-design.md (status "proposed" in header; docs artifacts.md already documents the companion chat and Discuss-docked conversation, so treat as shipped in part - verify).
- Form responses: an answer is stored as a comment (no new store); author code never holds a write credential; Agnes-owned confirmation window shows exact text; payload travels in URL fragment; per-artifact `form_responses` switch default off. SPEC 2026-10-03-artifact-form-responses-design.md.
- Content systems: design system = how it looks; content system = how composed/written (outline, method, voice, checklist); versioned; deterministic `agnes content-system check`. SPEC 2026-10-04-artifact-content-systems-design.md. Writing styles (ASD-STE100, plain language, answer-first) as second kind + 3 new document types + worked examples as real artifacts. SPEC 2026-10-05-content-system-writing-styles-design.md. Six built-in content systems incl. `agnes/runbook@1`.
- Access requests: recipient of a link they cannot open can ask owner; accepted trade-off that holders of the current link learn existence; owner/Admin decide, Editors cannot. SPEC 2026-10-05-artifact-access-requests-design.md.
- Cover images + Open Graph link previews (author > extracted > generated card); tiles view. SPEC 2026-10-08-artifact-cover-images-design.md.
- Marking Final no longer closes comments (1.5.1).
- Plugins: artifact-publisher, artifact-live-data, artifact-collaboration skills.
Status: SHIPPED, behind `artifacts` switch (artifacts.enabled, default OFF; Postgres only). People sharing/presentation/live data/Ask Agnes appear 0.82-0.83 era (Aug 2026) in CHANGELOG; content systems, form responses, access requests, writing styles in 1.5.0 (2026-10-06); `/artifacts-filters` opt-in list with saved views and content-systems tab in 1.5.1; cover images in changelog.d (Unreleased); `features.artifacts_list_preview` switch default off.
Deep dive: DOCS artifacts.md (~3.6k lines), SPECs above, ADR 0006-0010.

## 4. Corporate memory & user (personal) memory
Problem/value: v1 was "a democratic wiki: AI extracts knowledge, everyone votes" - not enterprise-fit (DOCS corporate-memory-governance.md "Problem"). Rebuild = reviewed organizational knowledge with audience, domains, history; plus personal memory so chat "remembers its user" (SPEC chat-user-memory: "A person who said on Monday that volumes are wanted in hectolitres ... says it again on Tuesday").
Key decisions:
- Corporate Memory v2: item store with full revision history; proposals only through one review queue (admin or per-domain curator via `memory_domain_curation` grant); `approval_policy` default `review`; nothing imported from legacy store; turning v2 on switches legacy pipelines (CLAUDE.local.md collector, transcript verification, next-action mining) off. DOCS corporate-memory-v2.md; changelog.d/corporate-memory-v2-retires-legacy.md, corporate-memory-review-queue.md; ADR-corporate-memory-v1.md (docs/).
- Memory signals from session analysis feed proposals (1.5.0, same switch). DOCS session-analysis.md "Memory signals".
- Governance model: domains, curators, contradiction detection. DOCS corporate-memory-governance.md (design record; reviewed by Gemini/Sonnet/GPT).
- Personal memory: agent_memories with `memory_write_mode='propose'`; user sees/approves what chat wants to remember; `/me/memories` page; "Chat without memory" button; owner can add/edit/restore agent notebook notes. SPEC 2026-09-30-chat-user-memory-on-engine-design.md.
- Measurability: LoCoMo/LongMemEval harness; system under test = personal chat memory first. SPEC 2026-10-08-memory-benchmarks-design.md (design, awaiting review; no product code).
- Semantic-layer edits from findings (verified proposals): SPEC 2026-10-08-semantic-layer-edits-from-findings-design.md (Proposed, nothing built).
- Corporate-memory rebuild design spec (2026-10-01-corporate-memory-rebuild-design.md) is on PR #3273 branch, NOT on main.
- Knowledge platform around memory: unified knowledge (ingest, single-query search over docs+KB+catalog, local packaging for offline `agnes pull`) SPEC 2026-07-10-unified-knowledge-design.md; fact graph over collections SPEC 2026-08-27-fact-graph-over-collections-design.md (switch `graph` default off, `extraction_facts` off); evaluation/improvement loop SPEC 2026-09-05-knowledge-evaluation-and-improvement-loop-design.md.
Status: Corporate memory v2: BEHIND SWITCH `corporate_memory_v2` (default OFF, Postgres-only, live toggle); landed 1.5.0 (2026-10-06). Personal chat memory: behind `chat_user_memory` (features.chat_user_memory, default OFF), built 2026-10-05, 1.5.0. The legacy memory store was deleted (M7 part B); with v2 off no corporate memory is delivered. Memory checks and auto-approval are built: under `approval_policy: auto` a verified create or update applies once enough people support it, and a verified conflict applies only on its Decision Owner's own confirmed words.
Deep dive: DOCS corporate-memory-v2.md, corporate-memory-governance.md, session-analysis.md; SPEC chat-user-memory, unified-knowledge.

## 5. Data access: catalog, connectors, query modes, snapshots, access policies
Problem/value: one governed way to reach organizational data from laptop (CLI+DuckDB) and chat. Connectors each produce an `extract.duckdb`; SyncOrchestrator ATTACHes into master `analytics.duckdb` (DOCS DATA_SOURCES.md). Query modes local / remote / materialized. Agnes enforces at table grain via RBAC; Table Access Policies add row/column control.
Key decisions:
- Sources: Keboola, BigQuery, Jira, SharePoint, Google Drive/Gmail/Calendar, MCP sources, uploaded files/collections. DOCS DATA_SOURCES.md, sharepoint-extraction.md. Named source connections, single-source config. SPEC 2026-06-12-named-source-connections-design.md, 2026-09-21-single-source-config-design.md; data sources "two kinds" note SPEC 2026-09-03-data-sources-two-kinds-design-note.md.
- Table Access Policies: admin attaches ONE SQL SELECT per table; every server-side read substitutes the body with caller identity as bound variables (`$user_groups`); NULL policy = no behavior change. Superseded #698 (RLS) and #964 (masking). DOCS table-access-policies.md; SPEC 2026-08-11-table-access-policies-design.md.
- Policied tables cannot be raw-pulled (one shared parquet, no identity) -> `agnes pull` auto-snapshots a filtered copy instead of silently skipping (cap `access_policy_auto_snapshot_max_bytes` 10 GiB). SPEC 2026-09-16-pull-auto-snapshot-policied-tables-design.md.
- Source-native permissions: "exactly what the source would give that user" at finest grain; Agnes may only narrow, never widen; deny when unsure. Phase 1 = BigQuery: per-connection/per-table enforcement mode `service` (default) vs `passthrough` (reads under the person's own Google credential; IAM, policy tags, row access policies honored; no shared/materialized copies). Formal proofs (Lean 16 theorems, TLA+ 6 configs) in formal/source_permissions/. SPEC 2026-09-30-source-native-permissions-design.md; DOCS source-permissions.md (1091 lines). Origin: TEAG-114 (HR/audit users gated by BQ row/table security).
- SQL reference gate; SQL size cap. SPEC 2026-10-07-sql-reference-gate-design.md.
- Pull/sync manifest, `agnes pull/query/push`; datasets as data packages; catalog flip pages.
- MCP sources as data/tool connectors: catalog of ~75 servers, enable-then-connect model (admin enables for groups once; each person Connects own account), per-user credentials fail closed. SPEC 2026-10-06-mcp-enable-then-connect-design.md, 2026-07-13-per-user-mcp-credential-fail-closed-design.md, 2026-07-30-mcp-oauth-sources-design.md, 2026-09-30-mcp-connections-library-and-builder-chat-design.md, 2026-06-03-mcp-secret-handling-design.md.
Status: Core SHIPPED. `access_policies` switch default OFF (access_policies.enabled; table policies earliest 0.83.23, 2026-08-15). BigQuery passthrough SHIPPED in 1.5.1 (2026-10-08) (default mode remains `service`; "passthrough not read by Agnes in this release" for some paths). MCP catalog + connect panel in 1.5.1; `mcp_connector_ui` default ON. `graph`, `sharepoint`, `extraction_facts` default OFF.
Deep dive: DOCS DATA_SOURCES.md, table-access-policies.md, source-permissions.md, RBAC.md, sharepoint-extraction.md, unstructured-data-permissions.md.

## 6. Metrics & semantic layer
Problem/value: a semantic model says what data means - datasets, columns, joins, metrics - so agents compute "the" revenue the same way every time. Stored as an Apache Ossie (incubating; successor to Open Semantic Interchange) document; flat tables are projections regenerable from it (DOCS semantic-layer.md).
Key decisions:
- Canonical Ossie document + adapter seam + git transport; fixes a "live correctness bug" (dialect never read, composed metric SQL emitted verbatim). "The document is the owner" so fidelity improves without migration. SPEC 2026-08-13-open-semantic-layer-contract-design.md.
- Keboola importer, relationship-based JOIN metrics (7 of 36 metrics in one project, ~19%, previously skipped; "skip and count, never guess"). SPEC 2026-07-15-keboola-semantic-layer-importer-design.md, 2026-07-17-keboola-relationship-metrics-design.md; sources SPEC 2026-07-28-semantic-layer-sources-design.md.
- UI browser/editor + agent parity; chat-first authoring for sources with no upstream semantic layer (e.g. Jira). SPEC 2026-08-14-semantic-layer-ui-and-agent-parity-design.md, 2026-08-24-semantic-layer-chat-authoring-design.md. Skill `semantic-layer-building`.
- Grounded Analyst Workspace: port of upstream "Business User AI Workspace" PRD at full fidelity (metrics, glossary, citations). SPEC 2026-08-13-grounded-analyst-workspace-design.md.
- Edits from findings (verified proposals, semantic annotations). SPEC 2026-10-08-semantic-layer-edits-from-findings-design.md: PROPOSED, not built.
Status: SHIPPED (importer 0.74.88, 2026-07-15; Ossie contract 0.83.25, 2026-08-15). No dedicated off-switch found in app/switches.py. Findings-driven edits = planned.
Deep dive: DOCS semantic-layer.md (1018 lines), DOCS metrics/ dir, specs above.

## 7. Skills, marketplace, library
Problem/value: distribute Claude Code plugins/skills and agent templates to the right people with RBAC. Agnes ingests admin-registered marketplaces (git, nightly), re-serves a single aggregated RBAC-filtered marketplace (DOCS marketplace.md). Library is the one browse destination (skills, plugins, agent templates, MCP connections, memory band, data apps band).
Key decisions:
- Curated marketplace format (cover photos, demo videos, `marketplace-metadata.json`). DOCS curated-marketplace-format.md.
- Skill sharing: separate audience from safety; today a shared skill can sit "In review" forever with no reviewer (guardrails.enabled default True, no LLM creds). Phase 0 config applied, Phases 1-2 proposed. SPEC 2026-07-28-skill-sharing-audience-model.md.
- Skill curation linter (craft not just safety: descriptions, bloat, near-duplicates; "people dump everything in there"). SPEC 2026-07-13-skill-linter-design.md. Guidelines DOCS skill-guidelines.md.
- Library absorbs Memory browse; Data apps become a Library band. SPEC 2026-08-12-library-memory-dataapps-merge-design.md. MCP connections in Library. SPEC 2026-09-30-mcp-connections-library-and-builder-chat-design.md.
- Global (user-scope) distribution: `agnes global enable` makes skills/data available in every repo, not just analyst workspace. DOCS global-distribution.md; SPEC 2026-07-30-global-user-scope-distribution-design.md.
- Built-in plugins: operator skill (SPEC 2026-06-15-agnes-builtin-marketplace-operator-skill-design.md), `data-app-builder`, `agent-wallet` (shown only when wallet on), `artifact-publisher`.
- Contribute-skill / Store moderation behind switches.
Status: SHIPPED. `guardrails` default ON (grandfathered), `studio` OFF (retired), `contribute_skill` OFF, `store_moderation` OFF, `library_auto_share_admin_uploads` OFF, `rail_library_bands` OFF. Marketplace since 0.12.0 (2026-04-28); Curated Marketplace 0.38.0 (2026-05-06). Skill-sharing phases 1-2 = proposed.
Deep dive: DOCS marketplace.md, curated-marketplace-format.md, skill-guidelines.md, STORE_GUARDRAILS (referenced), global-distribution.md.

## 8. Data apps
Problem/value: analysts building dashboards/internal tools on Agnes data had to host elsewhere, losing Agnes auth, RBAC and data locality (SPEC 2026-07-21-data-apps-design.md "Context & goal"). Agnes hosts them next to the data.
Key decisions:
- Reuses MIT-licensed `keboola/data-app-python-js` runtime image verbatim; builds thin shell: registry+lifecycle, RBAC ingress at `/apps/<slug>/`, auto-sleep + wake-on-request, internal git hosting. Non-goals v1: Streamlit-specific runtime.
- AI authoring is first-class: the agent is the "primary app author", web UI secondary. Wave 3 mirrors Keboola KAI and reuses `dataapp-development` skill verbatim (Agnes = deployment "Path D"). SPEC 2026-07-23-data-apps-wave3-ai-authoring-design.md.
- Data access: owner-scoped service token (`AGNES_TOKEN`, rotated each deploy) -> reads run with the OWNER's grants regardless of viewer. Viewer identity + sharing designed to fix that. SPEC 2026-09-09-data-app-viewer-identity-and-sharing-design.md (Draft).
- Keboola data app linking. SPEC 2026-07-29-keboola-dataapps-linking-design.md.
- Authoring kit = built-in plugin `data-app-builder` (changelog.d/data-app-builder-builtin-plugin.md).
Status: SHIPPED behind `data_apps` switch (data_apps.enabled, default OFF); `data_apps_allow_same_origin` OFF. Waves 1+2 shipped in PR #1002 (verified 0.76.16, July 2026); hosted data apps in CHANGELOG 0.77.5 (2026-07-28). Viewer-identity design Draft - check before claiming.
Deep dive: SPEC data-apps-design, wave3; skill `keboola-data-app`.

## 9. Agent Wallet / x402
Problem/value: "Agents ... can reason, query data and call tools, but cannot buy a service they need to finish a task (a scraper run, a paid dataset, a print job)." x402 lets an HTTP service answer 402 with terms and accept a signed stablecoin payment. Agnes lets agents pay from company money within a budget a person gave them, without per-purchase approval (SPEC 2026-10-02-agent-wallet-design.md "Problem").
Key decisions:
- Custody: one operating wallet per instance (USDC on Base); key in vault, signing only via narrow `PaymentSigner` for validated EIP-3009 transfers to pinned USDC; treasury stays outside Agnes, finance refills by hand so balance bounds loss. ADR 0002 (proposed). Managed MPC rejected (mandatory third party, breaks on-prem).
- Autonomy: Spending Mandate (amount, task, expiry, optional per-purchase cap) funded from a user's Spending Allowance set by finance; org controls via allowances, merchant BLOCKLIST, freezes and after-the-fact review - no allowlist, no purchase approval. Only a person (interactive or own full-surface PAT) creates/widens/revokes mandates; agent tokens refused; not MCP tools. ADR 0003 (proposed).
- Ledger with uncertain settlement. ADR 0004 (proposed). Formal model DOCS wallet-formal-model.md.
- Brokered purchases: server makes the request, reads 402, validates, reserves, signs, retries; agent never holds key/signature/credential; SSRF-safe client. ADR 0005 (proposed).
- Purchased Access (prepaid tokens/API keys, e.g. Apify) via reviewed Access Adapter, credential to vault, exposed as an MCP source; shareable, capped by reach. ADR 0011 (accepted); SPEC 2026-10-03-wallet-shared-access-design.md ("accepted; implemented as release one, mainnet acceptance pending").
- Finance workspace `/wallet`, Finance Reader grant `finance-read`, reconciliation by chain date; self-edit mandates; purchase history; network (mainnet/testnet) shown explicitly.
Status: SHIPPED, EXPERIMENTAL, behind `wallet` switch (wallet.enabled, default OFF; `wallet_intent_check` default ON). First appears 1.5.0 (2026-10-06); finance workspace, mandate editing, merchant guide in 1.5.0/1.5.1; many wallet-* fragments in changelog.d (Unreleased). Purchased Access Postgres-only, experimental. ADRs 0002-0005 still "proposed" in files despite code shipping. Mainnet acceptance pending.
Deep dive: ADR 0002-0005, 0011; SPEC wallet design + shared-access; DOCS wallet-formal-model.md; user guides `agent-wallet`, `agent-wallet-merchants`.

## 10. Voice calls (+ switchboard)
Problem/value: "Anyone in the company can call an agent the way they would call a colleague" from browser or phone; first agent is CEO (instructions = CEO's "How to work with me" artifact) so people pressure-test an idea before the real CEO (SPEC 2026-10-08-agent-voice-calls-design.md). Target latency p95 < 1.5 s end-of-speech to first audio; ~10 concurrent calls per agent, private.
Key decisions: AI disclosure on pickup; Czech/English; speech-to-speech model; transcript+summary land in caller's chat list (owner sees only counts/minutes); caller identified by caller ID (phone PIN dropped in voice spec, then re-added for locked agents in switchboard spec); no data tools in first release. Switchboard: one shared Twilio number + permanent 4-digit Agent Extension (1000-9999, `<switchboard>,,<ext>` one-tap contact), locked agents require personal Phone PIN. SPEC 2026-10-08-agent-switchboard-design.md (approved by product 2026-10-08, second-model review).
Status: IN MAIN, UNRELEASED (changelog.d/agent-voice-calls.md, agent-switchboard.md, voice-*.md). Behind `voice_calls` switch (voice.enabled, default OFF); needs Postgres, a Gemini key, Twilio creds in vault. Voice spec header says "draft for product approval".
Deep dive: the two SPECs; changelog.d/agent-voice-calls.md.

## 11. Notifications
Problem/value: `publish_notification` was fire-and-forget to a desktop WebSocket nothing could authenticate; offline users lost it and owners without SMTP/chat never learned of access requests (SPEC 2026-10-06-notification-inbox-design.md). Outcome: persistent per-user inbox (rail bell, `/notifications`, REST/CLI/MCP so the user's own agent can read it).
Decisions: sections `needs_you` vs `updates`; items show when work already handled; admins get one rolled-up "waiting work" item; support-tracker replies land in inbox. Non-goals v1: per-user channel prefs, digests, live push, inline approve. Related: activity-center consistency SPEC 2026-07-28-activity-center-consistency-design.md.
Status: SHIPPED in 1.5.1 (2026-10-08) (spec says "approved and implemented 2026-10-06"). No separate switch seen.
Deep dive: the SPEC; CHANGELOG 1.5.1 "A notification inbox: nothing that concerns you is lost".

## 12. Session analysis & telemetry
Problem/value: operators could not answer "what are people using this instance for, and where does it fail them?" without shipping the corpus off-instance (SPEC 2026-09-14-session-analysis-facet-extraction-design.md). Turns every conversation (web chat, Slack, Telegram, agent API, uploaded Claude Code sessions) into PII-free facets (intent, category, success/failure, ~30 facets) at `/admin/session-analysis`.
Decisions: increment 2 adds embeddings and topic clustering (reference pipeline: 25k+ convs -> 121 leaf topics; migration 0146_session_topics) SPEC 2026-09-16-session-analysis-clustering-design.md; analysis-output verification SPEC 2026-07-25-analysis-output-verification-design.md; LLM observability SPEC 2026-09-08-llm-observability-design.md; usage package / per-turn tokens SPEC 2026-08-31-usage-package-and-per-turn-tokens-design.md.
Session telemetry ingest: OTLP endpoint receives Claude Code and Codex sessions (before, only `agnes push` transcript upload at session end from an `agnes init` workspace; a machine without that sent nothing and running sessions were invisible). Shown in existing overviews labeled by source/client/owner status; dedup of upload+telemetry ("Uploaded + telemetry"); `agnes telemetry enable`; service-account telemetry token; managed-machine guide. SPEC 2026-10-03-session-telemetry-ingest-design.md (status proposed), client setup 2026-10-04-session-telemetry-client-setup-design.md, store consolidation 2026-10-03-session-store-consolidation-design.md ("proposed, later"). Session transcript viewer SPEC 2026-09-23-session-transcript-viewer-design.md; retention `retention.session_transcripts_days` (1.5.0).
Status: Session analysis SHIPPED behind `session_analysis` switch (default OFF) and `session_analysis_clustering` (default OFF); first in 1.0.0 (2026-09-16). Telemetry ingest + `agnes telemetry` + admin visibility SHIPPED in 1.5.1 (2026-10-08). Store consolidation = planned.
Deep dive: DOCS session-analysis.md (899 lines), session-telemetry-managed-machines.md, observability.md.

## 13. Governance: RBAC, audit, privacy, anonymization, SSO, on-prem
Problem/value: enterprise control. Two-layer model: app-level = membership in seeded `Admin` group; resource-level = `(group, resource_type, resource_id)` grants; no role hierarchy (DOCS RBAC.md). Agnes authorizes its own entities and does not reach inside connected systems (hence source-native permissions, section 5).
Decisions:
- Group sources: Google/Okta/Entra directory adapters, one refresh engine, generic OIDC sign-in; groups read server-side by stored ID, no user tokens. SPEC 2026-10-03-group-sources-and-oidc-design.md (v5); DOCS auth-groups.md, auth-group-sources.md, auth-sso-okta.md, auth-sso-entra.md. External customer-owned Entra OIDC login configurable at runtime. SPEC 2026-08-28-external-sso-login-design.md. Keyless LLM auth SPEC 2026-07-15-keyless-llm-auth-design.md; Keboola auth provider, multi-project auth.
- Anonymize-in-front for file sources: crawl -> convert -> anonymize -> ingest, so "Agnes never holds the original at all"; filenames/paths anonymized per segment with per-instance key. Owner decision 2026-08-31: in-repo pipeline is the only one. DOCS anonymization.md; SPEC 2026-08-27-fact-graph-over-collections-design.md section 9.
- SharePoint ACL mirroring (modes `must_not`, stale-hours 72, sync 4 h; switch `acl_guarantee_mode`). SPEC 2026-08-28-sharepoint-acl-mirroring-design.md; group-scoped store entity visibility SPEC 2026-08-27-...; vocabulary "empty/blocked/forbidden" SPEC 2026-08-29-empty-blocked-forbidden-vocabulary-design.md.
- Audit log (versioned policies via audit, transcript view audited); support bundle + `agnes doctor`. SPEC 2026-08-23-support-bundle-doctor-design.md. Security review fixes sr-* in changelog.d; DOCS security/, leak-matrix.md.
- On-prem: runbook for own VM/hypervisor with no dependency on any Agnes-operator cloud account; verification status documented (phases 1-3 and 7 of 11 checks run end to end). DOCS on-prem-deployment.md (1563 lines), DEPLOYMENT.md; Postgres-primary app state SPEC 2026-07-20-postgres-primary-app-state.md; three-plane scalable architecture SPEC 2026-07-16-three-plane-scalable-architecture.md; prod upgrade cadence SPEC 2026-07-24-agnes-prod-upgrade-cadence-design.md; Datadog host monitoring; thin/universal install prompts.
- Native sandbox foundation MCP: ADR 0012 accepted; knowledge graph vocabulary ADR 0001 accepted.
- Vision-level non-negotiables still being decided (docs/product/vision.md): one org per instance.
Status: SHIPPED (RBAC from v14 era; Okta group source + Okta sign-in in 1.5.0/1.5.1; on-prem runbook 0.74.97, 2026-07-16; anonymization 0.92.0, 2026-08-29, ties to `sharepoint` switch default OFF).
Deep dive: DOCS RBAC.md, on-prem-deployment.md, anonymization.md, auth-*.md, security/, source-permissions.md.

## 14. Clients: Claude Code, Codex, CLI, MCP, Slack, Telegram, Desktop
Problem/value: meet people in the tool they already use. Analysts use CLI inside Claude Code (`agnes pull/query/push`); business users use web chat, Slack, Telegram, data apps; automation uses agent API/MCP.
Decisions:
- Multi-client: Claude Code AND Codex are first-class; one `CLIENTS` definition in src/clients.py, one adapter per client (cli/clients/<id>.py); Agnes never writes a client's trust state. Triggered by a customer running analysts on Codex wanting parity (global layer, workspace, session upload, onboarding). SPEC 2026-09-30-multi-client-codex-support-design.md; DOCS clients.md, client-acceptance-matrix.md; Codex acceptance suite SPEC 2026-10-06-codex-acceptance-suite-design.md; repo dev-kit for Codex SPEC 2026-09-29-codex-developer-kit-design.md.
- CLI: `agnes` with named profiles across instances (1.5.0), JSONL chat protocol for desktop/automation (DOCS cli-chat-jsonl.md), library CLI. Install prompt (thin/universal) at `/llms.txt?agent=codex`.
- MCP: Agnes exposes MCP (foundation tools, progressive docs, output guard SPEC 2026-08-03-mcp-progressive-docs-and-output-guard-design.md); registry listing DOCS mcp-registry-listing.md; SDK 2.3 upgrade in 1.5.1.
- Slack: Events API default, optional Socket Mode, mentions via per-channel allowlist grant (`SLACK_CHANNEL`), slash commands, Block Kit interactivity, live co-drive with intersection-of-grants authorization. SPEC 2026-06-03-slack-agent-expansion-design.md; bot tokens in vault SPEC 2026-06-04; DOCS slack-manifest-http.md/socket.md. Telegram bot since 0.20.0 (2026-04-29).
- Desktop: macOS "Agent Cockpit" PRD (agent as code, durable sessions, observable tool use, isolated workspace); chat over the CLI JSONL protocol. SPEC 2026-08-15-agnes-desktop-agent-cockpit-prd.md (PRD draft), 2026-09-15-desktop-chat-over-jsonl-design.md (design), 2026-09-15-desktop-web-ia-parity-design.md. Client code in clients/macos/.
Status: Claude Code + CLI + MCP + Slack + Telegram SHIPPED. Codex support SHIPPED in 1.5.0 (2026-10-06) (`agnes init/global enable --client codex`, `agnes push` uploads Codex sessions; Codex tab in How it works, 1.5.1). Desktop: macOS MVP exists, cockpit PRD/ design = in progress/planned.
Deep dive: DOCS clients.md, cli-chat-jsonl.md, HEADLESS_USAGE.md, global-distribution.md.

---
## Notable recent launches (last ~6 weeks, since ~2026-08-28)
Ordered by customer-facing weight.
1. Artifacts matured (Sep 15 - Oct 8): People sharing + presentation mode + status bars (SPEC 09-25), expiry reminders (09-26), Ask Agnes in artifacts (09-27), form responses (10-03, CHANGELOG 1.5.0), content systems + writing styles + worked examples (10-04/05, 1.5.0), access requests (10-05, 1.5.0), cover images + link previews (10-08, Unreleased), `/artifacts-filters` opt-in list with saved views (1.5.1). Still behind `artifacts` switch.
2. Agent Wallet / x402 (SPEC 10-02; 1.5.0 on 2026-10-06; finance workspace, mandates, Purchased Access): experimental, off by default.
3. Calling an agent: voice calls + Switchboard + extensions (SPEC 10-08; changelog.d, Unreleased): off by default.
4. Notification inbox (SPEC 10-06; 1.5.1, 2026-10-08).
5. Session telemetry for Claude Code and Codex via OTLP, `agnes telemetry enable` (1.5.1) plus session transcript retention (1.5.0).
6. Codex as a first-class client (SPEC 09-30; 1.5.0): `agnes init/global enable --client codex`, Codex session upload, named CLI profiles.
7. BigQuery passthrough: people read BigQuery under their own Google credential, IAM/policy tags honored (SPEC 09-30; 1.5.1).
8. MCP: ~75-server catalog with Connect panel, enable-then-connect (SPEC 10-06; 1.5.1); MCP connections attachable in agent builder (1.5.0).
9. Corporate Memory v2 review queue + memory signals from session analysis (1.5.0, off by default `corporate_memory_v2`); personal chat memory with approve/decline (1.5.0, `chat_user_memory`); /me/memories page (1.5.1).
10. Agent operations hardening (Unreleased/1.5.1): durable runs switch, run cancel, run transcripts, concurrency visibility, per-connection sign-in choice for shared agents, `agnes agent create/update/ask --background`.
11. Okta as group source and sign-in (SPEC 10-03; 1.5.0/1.5.1).
12. Admin/UX: global Search, keyboard shortcuts, admin "waiting for decision" markers, Activity Tokens KPI, many pages moved to the React app (1.5.1).
Earlier in window (Aug 28-Sep 15): usage package / per-turn tokens, LLM observability (09-08), session analysis facets+clustering (1.0.0, 09-16), agent operations surface wave 1 (09-11), agentless v1 sessions and AG-UI approvals (09-15), publications (Artifacts) first release (spec 09-15).

## Open items / cautions for doc writers
- Specs often say "Draft/proposed" while code shipped (ADR 0002-0005; telemetry ingest; Ask Agnes); confirm against CHANGELOG before stating status. When in doubt say "experimental, off by default".
- Not shipped (design only): semantic-layer edits from findings; session store consolidation; memory benchmarks; skill-sharing phases 1-2; corporate memory rebuild beyond M2a; agent operations waves 2-6; data-app viewer identity (Draft); desktop cockpit.
- Patterns Storybook SPEC 2026-10-06-patterns-storybook-design.md and C4 model docs/c4 are engineering-internal, not product features.
