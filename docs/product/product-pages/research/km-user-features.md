# Agnes user-visible feature inventory (for a business front page)

Repo root (worktree): /Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519
Paths below are relative to it. "Doc" = app/user_docs/<name>.md (front matter `requires:` = gate evaluated in app/documentation.py _GATES / app/web/spa.py). Switch defaults from app/switches.py.

## 1. Current /how-it-works page (app/web/templates/how_it_works.html, ~1940 lines)

Audience: a newly signed-in person of any role (mostly analyst/technical-ish; half the page is terminal install instructions). Tone: orientation + setup. Reached from Help menu in the rail ("How Agnes works", "Take Agnes to your tools" -> #connect). TOC (right-hand, 8 anchors, public contract asserted by tests/test_web_how_it_works.py; inbound links to #connect, #privacy):
1. Hero: "One knowledge layer. Everywhere you work." Agnes sits between company systems and AI tools; curates what AI may see (data, skills, plugins, shared memory) so answers are grounded. Three trust chips: data private/secure, you control access, works with your favorite AI tools. Diagram: Company knowledge + Your workspace.
2. "What Agnes knows" - four kinds of knowledge: Data packages (tables, schemas, metric definitions + business rules), Skills & plugins (curated + colleagues' "Flea Market" shares), Memory (shared analyst knowledge, searchable, versioned), Agents (named scoped agents with own authority + notebook). CTAs: Browse Data packages/Marketplace/Library, Your agents.
3. "Where you can use it" (#where) - 3 or 4 ways in, one layer: here in Agnes (chat, Library/Marketplace, agents), your own AI tool via MCP connector URL (Claude, Cursor, VS Code, ChatGPT; gated mcp_connector_ui), your terminal (CLI syncs granted data packages locally), Slack & Telegram (if admin enabled).
4. "Set up your tools" (#connect) - tabs: Connect your AI tool (copy connector URL {server}/api/mcp/http, per-tool guides, "connect with token" fallback) and Terminal & data agent (#cli: install Claude Code walkthrough, 3 steps: log in w/ token ~/.agnes/token, paste install script into Claude, verify with `agnes catalog`; macOS/Linux/Windows).
5. "Your first session": ask in plain English -> uses canonical metric + granted tables -> cited answers.
6. "Where your data goes" (#privacy): self-hosted; only see what you're granted; query results stay local with CLI; session transcripts are collected (prompts, tool calls/responses) so team can find failure patterns; /agnes-private goes off the record.
7. "Your usage & cost": per-session/per-turn token + cache recording, Activity center page with $ estimate (not a bill), agnes-usage data package (agnes_sessions, agnes_turns, agnes_telemetry, agnes_audit), counts not content.
8. "Reference & help": troubleshooting accordions, Plugin packages (Cowork zips), Agnes tools list, Passthrough tools, Marketplace skills list (personalised), "Keep going" CTAs.
Gaps (factual): no mention of Artifacts, Data apps, Agent Wallet, Voice calls, Notifications, Definitions/semantic layer by name, scheduled agents/triggers, Codex, comments/sharing, memory mining consent detail, Knowledge graph/Collections/SharePoint; "Memory" is one line. It is install-heavy (terminal/MCP) and framed around "knowledge layer", not outcomes for business users. Chat shown only if can_chat; several mentions conditional on switches (named_browse_destinations, agent_profiles, mcp_connector_ui).

## 2. Navigation map

Chrome: left rail (app/web/templates/_app_rail.html), nav_style=rail default (or `topbar`). Switch-dependent variants noted. Admin has its own sidebar (app/web/admin_nav.py). Route registry: web/spa-routes.json (React SPA routes under web/src/routes/*).

Everyone (signed in), main rail, in order:
- New chat `/chat` (only if can_chat; switch `chat`, default OFF + chat grant; Shift+Cmd+O)
- Search (Cmd/Ctrl+K) command palette (conversations, pages)
- Chats `/chats` (+ recent-chats list in rail)
- Artifacts `/artifacts` (switch `artifacts`, default OFF) [sub: /artifacts/design-systems; /me/artifact-watches "My watches" in user menu; /artifacts-access request access; preview lists /artifacts-preview, /artifacts-filters under `artifacts_list_preview`]
- Agents `/agents` (+ /agents/schedules) (switch `agent_profiles`, default ON; red count badge = schedules needing you)
- Library `/library` (data packages, files, memory, skills, plugins, apps, definitions). With switch `named_browse_destinations` (default off) it splits into: Marketplace `/marketplace`, Data packages `/data-packages`, Memory `/memory`, Library narrows to files & apps, Activity center joins rail. With `rail_library_bands` (off) the same three appear as rows linking to /library?scope=available etc. Legacy redirects: /corporate-memory, /apps, /stack, /catalog fold into Library.
- Wallet `/wallet` (switch `wallet`, default OFF)
- Activity center `/me/activity` (rail only under named_browse_destinations; otherwise user menu)
- Notifications bell `/notifications` (rail foot; requires Postgres app-state: _notifications_nav_enabled = use_pg())
- Getting started checklist + coach-mark tours (switch `onboarding`, default ON)
- Help menu: Report a problem + My reports `/me/issues` (switch `issue_reports`, OFF), How Agnes works `/how-it-works`, Take Agnes to your tools `/how-it-works#connect`, Documentation `/documentation` (+ /documentation/{slug}), What's new `/whats-new`, News `/news` (switch `news`, OFF), Keyboard shortcuts, Start over onboarding.
- Account menu: Profile `/me/profile`, Change password, My connections `/me/connections` (+ /connections/{source_id}), What Agnes remembers `/me/memories` (switch `chat_user_memory`, OFF), Activity center `/me/activity`, My watches `/me/artifact-watches`, My reports, Memory mining consent `/me/memory-mining`, Admin (admin only).
- Other user pages: Definitions/semantic layer `/semantic-layer` (+ `/semantic-layer/{slug}`; reached from Library "Definitions" strip), table detail `/catalog/t/{id}`, recipe `/catalog/r/{slug}`, data package `/catalog/p/{slug}`, data apps `/apps`, `/apps/detail/{slug}`, Studio `/admin/studio` (switch `studio`, OFF; authoring builders, non-admin accessible), Skill/plugin builders (Library "+ Add"), Store `/store/examples`, `/marketplace/guide/curated|flea`, MCP connect `/mcp-connect` and `/me/ai-connector` (switch `mcp_connector_ui`, ON), `/setup-advanced`, `/cli/auth/start`, `/privacy`, Wallet subpages (/wallet/purchases, mandates, merchants, allowances, access, reconciliation, notices, settings).

Admin only (rail "Admin" row -> /admin; sidebar "Exit admin"):
- Overview `/admin` (dashboard + "Finish setup" chain)
- MANAGE: People `/admin/users` (+ Tokens `/admin/tokens`); Data `/admin/data-sources` (tabs Sources, Tables `/admin/tables`, Data packages `/admin/data-packages`, Semantic sources `/admin/semantic-sources`; also /admin/sync, /admin/semantic-layer, /admin/extraction); Access `/admin/access` (groups, grants, simulate a person)
- MAINTAIN: Content (Marketplaces `/admin/marketplaces`, MCP sources `/admin/mcp-sources`, Publish apps `/admin/linked-apps`, Store moderation `/admin/store` [switch store_moderation OFF], Agents `/admin/agents` + requests, Submissions `/admin/store/submissions`, Issue reports `/admin/issues` [OFF], Studio suggestions [studio OFF], Corporate memory `/admin/corporate-memory`, Knowledge digests [OFF], News editor [OFF], Contribute a skill [OFF], Studio [OFF]); Instance (Server config `/admin/server-config`, Prompts `/admin/prompts`, Instance secrets `/admin/datasource-credentials`, Wallet `/wallet`); Activity (Audit log `/admin/activity`, Telemetry `/admin/telemetry`, Analyst sessions `/admin/sessions`, Session analysis `/admin/session-analysis` [OFF], Chat runners `/admin/chat`, Adoption `/admin/adoption`); API docs links (/documentation/api, /docs Swagger, /redoc). Also /admin/database (backend), /admin/store/lint.

## 3. Feature inventory

Audience legend: B = business user (chat/web), A = analyst (CLI/Claude Code), M = admin/operator, F = finance. "Default" = switch default in app/switches.py.

### 3.1 Chat (ask in plain language)
What: Web assistant that answers questions from the data, definitions and documents the person is allowed to see, running in a sandboxed agent session; steps are visible and answers cite sources.
- Streamed steps, Stop, starter questions, `/` skill/command picker, Cmd+K jump between chats, single-key shortcuts
- Attach files; results come back as files (HTML/CSV/etc.); Publish an HTML/MD file as an artifact; share a conversation; rename/search chats list (/chats)
- Permission prompts for risky tool calls (switch chat_approvals ON); built-in command guard; paused-turn safety stop; per-user daily AI spend limit; conversation limit
- Choose which agent to chat with (picker) - conversation runs as that agent
- Optional: data overview at start (chat_data_overview, OFF) so it answers sooner; chat remembers user preferences with approval (chat_user_memory, OFF; /me/memories); "discuss in Agnes" side-by-side with an artifact
- Builds data apps and artifacts from chat
Who: B (primary), A. Gate: `chat` default OFF (plus per-user chat grant); chat_provider default `kai-agent`. Docs: chats.md, getting-started.md, asking-good-questions.md, chat-data-overview.md (requires chat_data_overview), chat-memory.md (requires chat_user_memory). Paths: /chat, /chats.

### 3.2 Slack and Telegram
What: Ask the same assistant in Slack DMs, slash commands (/agnes, /agnes-new, /agnes-status) and mentions in enabled channels; Telegram bot exists (services/telegram_bot; README, how_it_works mentions it; no dedicated user doc page - only mentions in notifications.md and artifacts.md). 
- One-time "Link my Slack" account link (expires 10 min); same access as web; conversations appear in Chats labelled Slack DM/thread; approvals need the web chat
Who: B. Gate: instance-level install by admin (no switch in switches.py; UNCERTAIN how Telegram is enabled for users - docs only say "on instances where your admin has enabled it"). Docs: chats.md ("Using Agnes from Slack"). 

### 3.3 Agents (named, scoped assistants)
What: Build a focused agent (role, instructions, tone, name) over your own access, attach only the data, memory, files, plugins, skills and tool connections it may use, then run it from chat, schedule, CLI or API.
- Builder = conversation + editable config; start from templates (templates from Library); attach notes files; Preview; Mark ready (fixes address)
- Hard rule: agent never exceeds owner's access; says "out of scope" otherwise
- Sharing an agent (share requests, admin /admin/agents/requests); default agent = ordinary chat; agent memory/"notebook"; model + monthly token cap per agent
- Schedules (every Nh, daily HH:MM, cron; max 20; Run now; "Needs you" tab with failures/questions) /agents/schedules
- Triggers: signed inbound webhooks (agnes/github/linear) start unattended runs (agent_inbound_triggers, OFF); unattended approvals, git credentials, run history/transcripts; cancel runs (agent_run_cancel, OFF); durable runs (agent_job_durable_runs, OFF)
- Public agent API (/api/v1/agents/{slug}/responses, webhooks, structured JSON), `agnes agent` / `agnes chat` CLI; hand a request to another agent
Who: B/A builders; M admin overview. Gate: `agent_profiles` default ON. Docs: agents.md. Paths: /agents, /agents/schedules, /admin/agents.

### 3.4 Voice calls
What: Talk to an agent by voice - from its card in the browser or by dialling its phone number (or a shared switchboard number + 4-digit extension); transcript + summary land in your chats.
- Phone enrolment (Agnes calls and reads a code), optional Phone PIN, language choice, agent has instructions but no data tools, call belongs to caller only, limits
Who: B. Gate: `voice_calls` default OFF (needs Gemini key, Twilio). Doc: voice-calls.md (requires voice_calls). Path: /agents (agent card).

### 3.5 Artifacts (publish and share documents)
What: Publish a report, one-pager, dashboard or diagram (HTML or Markdown) at a stable link; keep improving it while the link stays the same; share with the right people; collect comments.
- Versions (numbered, history), Draft/Final, validity/expiry
- Sharing: groups + named people with Reader/Commenter/Editor roles; link limited / everyone signed in / public; cover image + link previews; request access flow with notifications
- Comments on passages/whole doc, mentions, form answers collected in-doc, "let Agnes fold a comment in"; Decisions log (accepted/rejected/deferred, supersede, AI-suggested drafts)
- Live data: named queries refresh charts/tables; shared or per-reader (row-level via viewer identity; admin-approved authors; security check)
- Design systems (/artifacts/design-systems) + document types + writing styles ("content systems": design proposal, data report, findings report, strategy brief, runbook, etc.)
- Present as slides, Download Markdown, Copy for an AI assistant, Watch (updates + /me/artifact-watches), Ask Agnes about this artifact with suggested questions, artifact-triggered agent instructions
- Create from chat, from Library file, or directly (New artifact); CLI `agnes artifact`
- Preview list designs: /artifacts-preview (sidebar of topics/people/agents), /artifacts-filters (search, saved views) under artifacts_list_preview (OFF)
Who: B, A, anyone. Gate: `artifacts` default OFF (restart). Docs: artifacts.md (requires artifacts), artifacts-preview.md, artifacts-filters.md. Paths: /artifacts, /artifacts/design-systems, /artifacts-access, /me/artifact-watches.

### 3.6 Library and finding data (data catalog)
What: One place that shows everything your agents can draw on: data packages, files, memory, skills, plugins, agent templates, apps, definitions - filtered to what your groups were granted.
- Search/filter by kind; "Not added yet" vs "In stack"; Add to my agents; required vs optional packages (required always sync; optional subscribe)
- Data packages and table detail pages (schema, freshness, local/live/saved modes), recipes; "request access" when a table is missing
- Files you upload; spreadsheets/CSV as tables; knowledge graph + Collections over documents (graph switch OFF)
- SharePoint folders: connect, crawl, reindex, source-ACL mirroring (switch `sharepoint` OFF; extraction_facts OFF; graph OFF)
- Data sources (admin-registered): Keboola, BigQuery, Jira, Databricks, Snowflake, SharePoint (README); modes local / materialized / remote / real-time push
- BigQuery per-user Google account passthrough: you see only what your Google account may see (doc requires bigquery_passthrough, instance-level gate) - connect-bigquery-account.md
- Row/column access policies for remote tables (access_policies, OFF)
Who: B, A, M. Gate: Library always on; named_browse_destinations OFF. Docs: finding-data.md, connect-bigquery-account.md. Paths: /library, /data-packages, /catalog/..., /me/connections.

### 3.7 Metrics, definitions and semantic layer
What: Organization's agreed definitions of metrics and business terms (canonical MRR, churn, etc.). When a registered definition exists, the agent must use it instead of inventing a calculation; sources shown on answers; report wrong answers.
- Definitions page with 3 tabs (metrics, datasets/models, glossary terms); metric SQL and relationships; admin semantic sources; `agnes` CLI access
Who: B, A, M authors. Gate: none (always on). Docs: metrics-and-definitions.md, asking-good-questions.md. Paths: /semantic-layer, /semantic-layer/{slug}, /admin/semantic-sources.

### 3.8 Knowledge and corporate memory
What: Organization's shared knowledge ("revenue from partner channel is booked a month late") kept in memory domains and handed to the agent so nobody repeats it.
- Forms: memory domains, document collections with hybrid search, maintained digests, knowledge graph (evidence-backed facts with verbatim quotes; per-caller visibility), personal chat memory (approve/undo)
- Memory mining: sessions can contribute lessons, with explicit user consent (/me/memory-mining); corporate_memory_v2 signals (OFF); session analysis (OFF)
- Shipped offline to analyst laptops via CLI
Who: B, A, M curators. Gates: corporate_memory_v2 OFF, session_analysis OFF, graph OFF, knowledge_digests OFF (admin page only), chat_user_memory OFF; baseline memory browse in Library is on. Docs: corporate-memory.md, chat-memory.md, privacy-and-your-data.md. Paths: /memory (or Library section), /me/memories, /me/memory-mining, /admin/corporate-memory.

### 3.9 Skills, plugins, marketplace and Store
What: Skills (recipes agents follow), plugins (bundles of skills/templates/commands/tool connections) and agent templates teach Agnes how your team works; curated by org plus community shares ("Store"/Flea Market).
- Find/add in Library or Marketplace, "Add to my agents", required plugins locked in; follow you into web chat (`/skill`), Claude Code (marketplace plugins auto-updated, /update-agnes-plugins), and agents
- Build your own (skill builder, content systems), publish to Store with automated static + LLM security review (guardrails ON), ratings/votes, versions; admin submission review/moderation (store_moderation OFF), Studio authoring (studio OFF)
- Connections to other systems via MCP sources (admin-registered, per-user sign-in options); Cowork plugin zip packages
Who: B/A users; M curate. Docs: skills-and-plugins.md. Paths: /library, /marketplace, /skills, /store/examples, /marketplace/guide/curated|flea, /admin/marketplaces, /admin/store/submissions, /admin/mcp-sources.

### 3.10 Data apps
What: Host a small web app (dashboard, intake form, internal tool) next to the data at a stable address behind Agnes sign-in, built by describing it in chat.
- Chat writes code, live preview, draft-then-publish (nothing published until you say), choose who sees it; app-owned tables for collected data; auto-sleep/wake; owner deploy/stop/logs/share; link an externally-running app ("Publish apps"); git push-to-deploy via CLI
- Building is a separate permission (admins have it)
Who: B builders (permission), all viewers. Gate: `data_apps` default OFF. Doc: data-apps.md (requires data_apps). Paths: /apps, /apps/detail/{slug}, /library, /admin/linked-apps.

### 3.11 Agent Wallet and Purchased Access (experimental)
What: Agents can pay for paywalled data services (x402) from a company wallet within a Spending Mandate (budget + task) a user grants; finance sees and contains spend. Purchased Access: agent buys prepaid access (e.g. Apify), shares with colleagues.
- Mandates, purchases, reconciliation, merchants, per-person allowances, notices, settings, QR funding, exports, freeze, Finance Readers group, intent check (wallet_intent_check ON), "what have I bought"
- Merchants doc: how a paid x402 service becomes discoverable
Who: B (give agent a budget), F/M. Gate: `wallet` default OFF. Docs: agent-wallet.md, agent-wallet-merchants.md, purchased-access.md (all requires wallet). Paths: /wallet and /wallet/*.

### 3.12 Notifications
What: Bell page with "Needs you" (access requests on your artifacts, schedules failed/asking, expiring artifacts, live data held for review, admin queues - persists until done) and "Updates" (mentions, shares, support replies, SharePoint reindex results, wallet notices, handled items).
- Act in place; channels via CLI/agent
Who: everyone. Gate: only needs Postgres app-state (no switch). Doc: notifications.md (requires notifications). Path: /notifications (rail bell).

### 3.13 CLI, Claude Code and Codex (for analysts)
What: `agnes` CLI sets up a local workspace where Claude Code (or Codex) works on real data copied down per your access; installs skills/plugins and keeps everything current.
- `agnes init/pull/query/push/catalog/update`; SessionStart hook updates, SessionEnd uploads session; per-profile multi-instance; Codex support (hooks trust once; same workspace); /agnes-private off-record; token login ~90 days; `agnes admin`, `agnes agent`, `agnes artifact`, `agnes stack`
- Windows/macOS/Linux; macOS client app exists (clients/macos) - UNCERTAIN user-facing detail
Who: A. Gate: none (claude_http_mcp OFF extra; mcp_fast_start_windows OFF). Docs: cli-and-claude-code.md, using-agnes-from-codex.md, getting-started.md. Paths: /how-it-works#cli, /setup-advanced, /cli/auth/start.

### 3.14 MCP connector (use Agnes inside Claude, Cursor, VS Code, ChatGPT)
What: One connector URL (/api/mcp/http, OAuth 2.1 remote MCP) gives your own AI assistant the same data, definitions, skills and permissions; per-user auth.
- Guides per client; token fallback; Team/Enterprise Claude.ai needs admin to add custom connector (copy-request-for-admin button); passthrough tools from admin MCP sources
Who: A, B who live in AI tools. Gate: `mcp_connector_ui` default ON. Doc: connect-your-tools.md (requires mcp_connector_ui). Paths: /mcp-connect, /me/ai-connector, /how-it-works#connect.

### 3.15 Session telemetry and usage/cost visibility
What: Sessions from Claude Code/Codex sent live (`agnes telemetry enable`) or at end (`agnes push`) so the team sees failure patterns and knowledge gaps; each person sees own sessions, tokens, $ estimate; admins see all.
- Activity center /me/activity (sessions, tokens by day/model, estimated cost); optional leaderboard (activity_leaderboard OFF); agnes-usage data package queryable; counts not content; web journey metrics (ON); admin: Analyst sessions, Session analysis (facets, topics clustering - OFF), Adoption, Telemetry
Who: A, B, M. Docs: session-telemetry.md, privacy-and-your-data.md. Paths: /me/activity, /admin/sessions, /admin/telemetry, /admin/adoption.

### 3.16 Privacy, trust and access control
What: Self-hosted; you only see what you're granted; agents never exceed owner; credentials brokered server-side (not in sandbox); off-the-record sessions; consent for memory mining; admins can read transcripts (per docs).
- people -> groups -> grants on resources; row/column policies (OFF); audit log; SharePoint ACL mirroring (acl_* switches); view-as/simulate a person
Docs: privacy-and-your-data.md, admin-access.md. Paths: /privacy, /me/profile, /admin/access, /admin/activity.

### 3.17 Onboarding, help and feedback
- Getting started checklist + coach marks (onboarding ON); Documentation viewer `/documentation` (this user_docs set, filtered by gates); What's new `/whats-new`; News `/news` (OFF); Report a problem + My reports (issue_reports OFF); Keyboard shortcuts; Troubleshooting doc (troubleshooting.md); asking-good-questions.md.

### 3.18 Admin features (for completeness)
- First-day setup chain (admin-guide.md): connect source, register tables, group into data packages, share with groups, add people (SSO: Google, Microsoft, Keboola, generic SSO, magic link, password; Microsoft group sync OFF; Keboola multi-project OFF), metrics/definitions, skills/plugins/tools, server config, session telemetry
- People/groups/tokens; Access simulate; Data sources/Tables/Packages/Semantic sources/Sync; Marketplaces, MCP sources, Store moderation, Studio, News, Digests; Server config, Prompts, Instance secrets, DB backend; Audit, Telemetry, Sessions, Session analysis, Chat runners, Adoption; Wallet admin; API docs
Docs: admin-guide.md, admin-access.md (audience: admin).

Switch defaults ON: onboarding, agent_profiles, mcp_connector_ui, guardrails, chat_approvals, chat_bootstrap_marketplace, web_journey_metrics, chat_stream_block_sealing, library_show_unverified_trust, wallet_intent_check, mcp_session_pool, chat_broker_admin_reads, chat_foundation_mcp_enabled, mcp_source_url_runtime_enforce.
Switch defaults OFF (user-facing): chat, artifacts, artifacts_list_preview, data_apps, wallet, voice_calls, studio, news, knowledge_digests, contribute_skill, store_moderation, issue_reports, chat_data_overview, chat_user_memory, session_analysis(+_clustering), corporate_memory_v2, graph, sharepoint, extraction_facts, access_policies, agent_inbound_triggers, agent_run_cancel, agent_job_durable_runs, named_browse_destinations, rail_library_bands, activity_leaderboard, claude_http_mcp.
NOTE: `chat` default is OFF in switches.py ("New feature - off by default") although docs/README present chat as core; real instances likely enable it. A front page must be capability-aware (rendered per instance) or phrase features as "where enabled".

Product vision (docs/product/vision.md): roles = Analyst (CLI + Claude Code), Business user (web chat, Slack, Telegram, data apps), Administrator, External caller (agent API/MCP). Primary-user decision (V3) is still OPEN. README tagline: "source-available, self-hosted AI harness for organizations: one governed home for the data, agents, skills, memory, and apps your organization's AI works with"; six README bullets: Data, Agents, Skills & plugins, Corporate memory & knowledge, Data apps, Agent surfaces.

## 4. Proposed pillars for a business front page (8)

1. Ask your data (Chat + Slack/Telegram + Voice) - plain-language questions, cited answers, shortcuts, files back. [3.1, 3.2, 3.4]
2. Trusted numbers (Definitions/semantic layer + data catalog/Library + data packages + BigQuery per-user access) [3.7, 3.6]
3. Shared company knowledge (corporate memory, collections, graph, SharePoint, chat memory with consent) [3.8]
4. Agents that work for you (builder, schedules, triggers, API, templates, sharing) [3.3]
5. Publish and collaborate (Artifacts: links, versions, comments, decisions, live data, slides; Data apps) [3.5, 3.10]
6. Skills, plugins and tools (Marketplace/Store, MCP sources, plugins into Claude Code/chat) [3.9]
7. Work where you already are (MCP connector for Claude/Cursor/ChatGPT/VS Code, CLI + Claude Code/Codex, Slack/Telegram) [3.13, 3.14, 3.2]
8. Governed and private by design (access via groups/grants, privacy, off-the-record, usage & cost, notifications, audit, admin setup; Agent Wallet spend controls as "controlled spending") [3.16, 3.15, 3.12, 3.11, 3.18]
Optional split: Wallet/Purchased Access as its own experimental card ("Let agents pay, within a budget") if finance audience matters.
