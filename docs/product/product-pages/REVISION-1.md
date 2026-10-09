# Revision 1 — decisions after the GPT Astra review

Applies to every page. The full review is `research/astra-review-1.md`; read
the findings for your pages there (section 3 lists file + quote + code path).
Reviewed commit: 9010741966 (2026-10-09).

## 1. Canonical page names (H1) and UI destination

The H1 is the outcome; the line under it names where it lives in the product.

| Id | EN H1 | CS H1 | Product UI |
|---|---|---|---|
| p00 | Agnes | Agnes | — |
| p01 | Chat with Agnes | Ptejte se Agnes | Chat, Slack |
| p02 | Company data and access | Firemní data a přístup | Library, data packages |
| p03 | Metrics and business definitions | Metriky a byznysové definice | Definitions |
| p04 | Company knowledge | Firemní znalosti | Memory, Collections |
| p05 | Agents that work for you | Agenti, kteří pracují za vás | Agents |
| p06 | Publish and collaborate | Publikujte a spolupracujte | Artifacts |
| p07 | Data apps | Datové aplikace | Apps |
| p08 | Skills and plugins | Skills a pluginy | Library, Marketplace, Store |
| p09 | Connect your own tools | Připojte své nástroje | MCP connector, CLI, Claude Code, Codex |
| p10 | Governance, privacy and cost | Řízení, soukromí a náklady | Admin, Activity center, Notifications |
| p11 | Agents that can pay | Agenti, kteří umí platit | Wallet |
| t | Technical deep dive | Technický průvodce | — |

Related-page references are Markdown links with these slugs:
`[Agents that work for you](p05-agents)`.

## 2. Status badges and prerequisites

- EN: `Available` · `Admin turns on` · `Experimental`.
  CS: `Dostupné` · `Zapíná admin` · `Experimentální`. No other wording.
- Badge format on the page line: `> **Status:** Admin turns on` /
  `> **Stav:** Zapíná admin`. On cards: `**Title** · Available — text`.
- Mixed pages put the badge on every card. A card's badge is its own truth;
  never correct it later in the page.
- A separate **Requires:** / **Předpoklady:** line where it applies:
  Postgres app-state, an AI provider key, a per-group grant, an operator step
  (a switch that is `editable=False` in `app/switches.py` is not set in
  `/admin/server-config` — say "set up by your operator").
- "Available" means: on by default, may still need prerequisites.
- A feature shipped behind an off-by-default switch is never "What's next".
  "What's next" holds only designed, unshipped work.
- We document what runs on devel (main). Merged to main but not yet in a
  release cut counts as shipped and gets its normal badge.

## 3. One permission story (use this, do not invent another)

- **Your own access**: you see what your groups are granted. Most access goes
  people → groups → grants. Artifacts can also be shared with named people.
- **An agent**: works within its owner's access and may be narrowed further
  by its scope. One exception: an admin may grant an item to an agent
  directly. When the owner shares the agent, colleagues use it with the
  agent's authority (owner-derived), while row-level access policies apply
  to the person actually asking — each person sees their own rows.
- **A shared chat (co-drive)**: everyone in the conversation is limited to
  what all live participants can access together (intersection).
- **A data app**: Owner mode — viewers see what the owner's access allows
  ("sharing is publication"). Viewer mode — each viewer sees at most what
  both they and the owner may see.
- Admins can delete any agent and revoke its tokens; owners configure.

## 4. Claims that must change (from the review)

- Definitions guide the agent and attach **advisory warnings**; the validator
  never blocks a query. No "always the same number" guarantee.
- Sources under an answer show the **declared** sources and flag figures
  without one; not a complete provenance record.
- Server-only tables: the shared table file is never distributed, but
  `agnes pull` may download a caller-filtered snapshot of eligible
  policy-protected tables (size-capped).
- Cost guards differ by engine: BigQuery estimates and caps scanned bytes;
  Databricks caps returned bytes.
- Query modes are `local`, `materialized`, `remote`. Jira webhooks are an
  update mechanism into `local`, not a mode.
- Store review: private uploads get the static check; the LLM review runs
  when an item is published or shared; guardrails off changes the path.
- Data apps: tell users to open the app's own URL (isolated subdomain); do
  not show `/apps/<slug>/` as the launch address.
- Schedules: `daily HH:MM` is every day, UTC. Weekdays need
  `cron 0 7 * * 1-5`. Keep one consistent scenario.
- SharePoint folder reindex: not for anonymized-only scopes.
- Telegram: notifications only. It belongs on p10 (notifications) and p09
  at most as a channel; p01 says in one line that you cannot ask it.
- Memory mining: state precisely when it runs and how it relates to
  `corporate_memory_v2`; one consistent badge across p04 and p10.
- T: agent CRUD auth is per operation (table); remove "session auth only".
- Use **Store** (glossary). Mention "Flea Market" once only if the UI still
  shows it: "older pages still say Flea Market".
- Before/after passages: describe the problem, do not claim there is no
  alternative. No delivery-time promises.

## 5. Shape

- Business half (sections 1–5) about one third shorter: target 600–900 words.
  Implementation generations, backend names, queue deadlines, switch keys,
  protocol mechanics (x402, USDC) move below the builder divider.
- Below the divider: each page gets **one complete example** (prerequisites,
  call, expected result, a typical error) before the reference lists.
- New shared block on p00 and linked from p01/p05/p06/p07: **Which should I
  use?** — chat, agent, artifact, data app: what it is for, who maintains it,
  whose access it uses.
- Section ids are explicit and identical in both languages, appended to the
  heading: `## Why it matters {#why}` / `## Proč na tom záleží {#why}`.
  Ids: `why, can-do, looks, controls, how, build, extend, next, more`.

## 6. Canonical Czech section headings

| id | EN | CS |
|---|---|---|
| why | Why it matters | Proč na tom záleží |
| can-do | What you can do | Co můžete dělat |
| looks | How it looks | Jak to vypadá |
| controls | Who controls it | Kdo to řídí |
| how | How it works | Jak to funguje |
| build | Build on it | Jak na tom stavět |
| extend | Extend it | Jak to rozšířit |
| next | What's next | Co chystáme |
| more | Learn more | Kde se dozvědět víc |

Divider text: "Below: for builders" / "Níže: pro vývojáře".

## 7. Czech quality

Native Czech, not calques. Examples to fix: "oplocené" (fencing) → describe
the effect ("nespustí se dvakrát"); "činitelé" (principals) → "identita, pod
kterou agent jedná". Use vykání consistently.

## 8. Addendum after the judge pass (binding)

- Header block under the H1, each on its own line separated by blank lines:
  `**In Agnes:** …` / `**V Agnes:** …`, then the one-sentence outcome,
  then `> **Status:** <badge>` / `> **Stav:** <badge>` with the badge word
  ONLY (mixed pages: the page-level badge is the one most capabilities have;
  cards carry their own), then `**Requires:** …` / `**Předpoklady:** …`.
- "Admin turns on" means: off by default; your organization turns it on —
  in Server configuration, or by the operator when the switch is locked
  (`editable=False`). Locked switches always get
  `Requires: set up by your operator`. The legend on p00 says this.
- Card separator after the badge is an em dash `—` in both languages.
- Business half (everything above the divider except screenshot blocks,
  headings and cards included): at most 950 words.
- Shared chats (co-drive) are API-only today; never present an invite button.
  Joining needs `POST /api/chat/{id}/join-ticket` then the WebSocket.
- Creating a token needs a browser session: use `/me/profile`, never
  `agnes auth token create` in a prerequisites step.
- Guards force a decision, they do not guarantee an outcome (audit posture
  can be `exempt:<reason>`); anonymization of names/companies is
  detector-based and can miss; emails, IBANs, national IDs, phone numbers
  are pattern-matched.
