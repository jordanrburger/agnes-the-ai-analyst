# Agnes product pages — knowledge map and proposed structure

Status: proposal for review (iteration 1). Research inputs are in `research/`:
`km-user-features.md` (what users see), `km-decisions.md` (why, decisions,
shipping status), `km-technical.md` (internals and extension points).

## Goal

People who do not follow Agnes daily can learn what the product offers and
what it can do, at three depths:

1. **Front page** — the whole product, high level, for end users and business.
2. **One deep page per feature** — layered: business value first, then
   capabilities, then how it works, and finally how to program against and
   extend it.
3. **Technical deep dive** — the internals no user sees (queues, processes,
   how agents talk to each other, extension points), written so a hackathon
   team can load it into a coding agent.

All pages are Agnes Artifacts on devel (agnes.keboola.dev), bilingual CZ/EN
with a language switch, illustrated (diagrams, charts, framed screenshots).

## Relationship to /how-it-works

The current `/how-it-works` page is an orientation + setup page. About half of
it is installation (MCP connector URL, CLI walkthrough). It never mentions
Artifacts, Data apps, Wallet, Voice, Notifications, Definitions, Codex or
Slack/Telegram setup; memory gets one line.

Proposal: the new front page becomes the "what Agnes is and can do" entry;
`/how-it-works` keeps the setup role (connect your tools, privacy, usage).
Final placement (replace vs. link beside it, feature flag) is decided after
the content settles.

## Status vocabulary (used on every page)

Many features are switch-gated and off by default, and several specs lag the
code. Every feature carries one badge:

| Badge | Meaning | Examples |
|---|---|---|
| Available | on by default | Agents, Library, Definitions, MCP connector, CLI |
| Admin turns on | shipped, off by default, admin enables per instance | Chat, Artifacts, Data apps, Corporate memory v2, Access policies |
| Experimental | shipped, off by default, still changing | Agent Wallet, Voice calls & Switchboard |
| Coming | designed, not shipped | not shown on the front page; listed only on the deep page "What's next" |

## Layer 1 — front page (pillars)

Hero: "One governed home for the data, agents, skills, memory and apps your
organization's AI works with." Self-hosted, you only see what you are granted,
works in the AI tools you already use.

| # | Pillar | Covers | Deep page |
|---|---|---|---|
| 1 | Ask Agnes | web chat, Slack, Telegram, voice calls | P1 |
| 2 | Trusted data | Library, data packages, sources, query modes, BigQuery passthrough | P2 |
| 3 | Trusted numbers | Definitions, metrics, semantic layer | P3 |
| 4 | Company knowledge | corporate memory, collections, knowledge graph, SharePoint, personal memory | P4 |
| 5 | Agents that work for you | builder, schedules, triggers, agent API, delegation, sharing | P5 |
| 6 | Publish and collaborate | Artifacts | P6 |
| 7 | Build small apps | Data apps | P7 |
| 8 | Skills and plugins | Marketplace, Store, MCP sources, plugins into Claude Code | P8 |
| 9 | Work where you already are | MCP connector (Claude, Cursor, ChatGPT, VS Code), CLI, Claude Code, Codex | P9 |
| 10 | Governed by design | access, privacy, audit, usage & cost, notifications, on-prem | P10 |
| 11 | Agents that can pay (experimental) | Agent Wallet, x402, Purchased Access | P11 |

Plus on the front page: "Who is it for" (business user, analyst, admin,
developer — one line each with an entry point), "What's new" (last ~6 weeks),
and a footer link to the technical deep dive.

## Layer 2 — deep page template (same skeleton for P1–P11)

1. **In one sentence** + status badge.
2. **Why it matters** — the business problem, before/after.
3. **What you can do** — capabilities as cards.
4. **How it looks** — 2–4 framed screenshots with captions, one walkthrough.
5. **Who controls it** — roles, permissions, admin switches, limits.
6. **How it works** — diagram + plain explanation of the mechanism.
7. **Build on it** — REST / CLI / MCP calls with minimal examples.
8. **Extend it** — extension points (plugins, connectors, design systems, webhooks...).
9. **What's next** — designed, not shipped (clearly labelled).
10. **Learn more** — user docs, specs, related pages.

Sections 1–5 are for business readers; 6–8 for technical readers; the page
says so with a visible divider ("Below: for builders").

## Layer 3 — technical deep dive (one page)

Outline from `research/km-technical.md`:

1. System context diagram (users, clients, Agnes, data sources, LLM providers).
2. One image, three roles: api / gateway / worker; single-process vs. role-split; Postgres + Redis.
3. Data plane: extract.duckdb contract, SyncOrchestrator, query modes (local / materialized / remote / push), remote engines, `agnes pull` distribution.
4. App state: Postgres canonical, repository factory, Alembic, DuckDB frozen.
5. Async: jobs table and lanes (heavy / light / agent / extraction), job kinds, scheduler sidecar, coordination (leases, pub/sub, replay), notification fan-out.
6. Agent runtime: chat turn lifecycle, credential-free sandbox, broker (LLM key, model pin, budget), restricted principals, delegation (depth-1, runs as the original caller), triggers and schedules. Agents have no message bus — they talk via delegation, the agent API, triggers, watches and webhooks.
7. Integration surfaces with entry files and minimal calls: REST `/api/v1`, MCP (SSE + Streamable HTTP/OAuth), CLI, AG-UI SSE, webhooks in/out, connectors, marketplace, Artifacts runtime (live data, forms), data apps.
8. Security model: groups + grants, access policies, restricted principals, audit posture, sandbox egress.
9. Configuration: instance.yaml overlay, switches, vault secrets.
10. Hackathon starter: five project ideas with the extension point each uses, and a "load this into your agent" block (the page's Markdown source).

## Open questions for review

1. Granularity: 11 deep pages, or merge some (Trusted data + Trusted numbers; Data apps into Publish)?
2. Status: show "Admin turns on" features on the front page with a badge (proposed), or only what a given instance has enabled?
3. Primary reader of the front page: business user (proposed) — vision.md decision V3 is still open.
4. Screenshots: taken on devel with a seeded demo account, or on a fresh local instance with sample data?
5. Owner account: published under the author for now; a service account for platform-wide docs later.

## Verification notes

- Statuses come from `app/switches.py` defaults and CHANGELOG 1.5.0/1.5.1 plus unreleased `changelog.d/` fragments, not from spec headers (several say "proposed" while shipped).
- `docs/architecture.md` is partly stale; the technical page follows `docs/c4/MODEL.md` and the code.
- Items marked [UNVERIFIED] in `research/km-technical.md` are checked before they reach the technical page.
