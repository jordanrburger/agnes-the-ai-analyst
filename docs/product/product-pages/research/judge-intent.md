# Judge verdict against the product owner's intent

Reviewed: INTENT.md, REVISION-1.md, all 13 `pages/*.en.md`; Czech spot-check
of p05, p11 and the headings/badges of all `*.cs.md`. Checked against the
worktree at commit 9010741966 (2026-10-09). Astra findings already fixed are
not repeated; the two still present are marked **(Astra, still present)**.

## Verdict in one paragraph

The set fulfils the intent. The three layers are there and read as one
product: p00 is a real front page with a decision table, every feature page
runs business → how it works → build → extend with one complete example,
and T answers the layer-3 question ("queues, how agents message each other")
directly and correctly. The permission story from REVISION-1 §3 is now told
the same way on p00, p01, p02, p05, p07, p10 and T. What remains is a short
list: one p00 overpromise, inconsistent page headers, an overclaim on p10,
a shipped item in p11's "What's next", a few user-visible features with no
home in the set, and T lacking an index into the per-feature builder halves.

Scores: (a) fit to layer purpose, (b) business-to-code layering,
(c) clarity of the business half for a business reader, (d) usefulness for a
coding agent. `–` = not applicable.

| Page | Verdict | a | b | c | d |
|---|---|---|---|---|---|
| p00 Agnes | REVISE | 4 | – | 4 | – |
| p01 Chat with Agnes | PASS | 5 | 5 | 4 | 5 |
| p02 Company data and access | PASS | 5 | 5 | 4 | 5 |
| p03 Metrics and business definitions | PASS | 5 | 5 | 4 | 5 |
| p04 Company knowledge | REVISE | 4 | 4 | 3 | 4 |
| p05 Agents that work for you | PASS | 5 | 5 | 4 | 5 |
| p06 Publish and collaborate | PASS | 5 | 5 | 4 | 5 |
| p07 Data apps | PASS | 5 | 5 | 4 | 5 |
| p08 Skills and plugins | PASS | 4 | 5 | 4 | 5 |
| p09 Connect your own tools | PASS | 5 | 5 | 5 | 5 |
| p10 Governance, privacy and cost | REVISE | 4 | 4 | 4 | 4 |
| p11 Agents that can pay | REVISE | 5 | 5 | 4 | 5 |
| t Technical deep dive | REVISE | 4 | – | – | 4 |

## Fixes per REVISE page

### p00 Agnes

1. Card "Chat with Agnes": "invite colleagues into the conversation" promises
   a button that does not exist (p01: invitation is API-only, no Invite
   control). Replace with "share a conversation with colleagues (through the
   API for now)" or drop the clause.
2. Shot list caption: "An answer that reports a figure lists the sources it
   used." **(Astra #3, still present)** → "...lists the sources it declares
   and flags figures without one."
3. Card "Metrics and business definitions": "agents follow them and warn on a
   mismatch" → "agents are instructed to use them, and Agnes warns when a
   query appears to break one" (matches p03 and REVISION §4).
4. Card "Agents that work for you" is **Available** but every agent run needs
   the web chat, which is **Admin turns on**. Add "needs web chat" to the
   card so a business reader is not surprised.
5. "What your organization provides" lists sign-in as "Google, Microsoft, a
   Keboola stack or email links"; p10 lists "Google, Microsoft, Okta or
   another OpenID Connect provider, or local accounts". Use one list on both
   pages (Google, Microsoft, Okta/OIDC, Keboola, email link, password).

### p04 Company knowledge

1. Header differs from the set: `> **In Agnes:** Memory, Collections` sits
   above the tagline. Use the p01 form (tagline, then `**In the product:**`,
   then `**Status:**`), in both languages (`V produktu`).
2. Status line "Available; document facts, SharePoint and personal memory:
   Admin turns on" is a third phrasing of a mixed page. Use the p05 form:
   "Available · each capability below carries its own badge".
3. Card "Your sessions can teach the company · Available" advertises a
   capability whose extraction is a placeholder ("Today a run creates only one
   placeholder proposal per person"). In the business half, reframe it as a
   consent control ("Decide whether your sessions may be used to improve
   company knowledge") and move the placeholder fact below the divider,
   where it already is.
4. Business reader clarity: "Items marked **Required** reach every agent that
   may use the domain" sits next to builder terms (Automatic/Optional) used
   only below the divider. Use one pair of words (Required/Optional) above
   the divider and map them to the grant terms in "How it works".

### p10 Governance, privacy and cost

1. "Runs where you decide ... It contacts only your sign-in provider, AI model
   provider and connected data sources." Overclaim: Slack, Telegram, email,
   curated marketplace git repositories, MCP sources and (when on) the wallet's
   chain endpoint and discovery catalog are also outbound. Replace with "It
   contacts your sign-in provider, AI model provider and data sources, plus
   the services of features you turn on (Slack, email, marketplaces, ...).
   The on-prem guide lists every destination."
2. Sign-in list differs from p00 (see p00 fix 5); also the diagram node lists
   "Keboola, password, email link", which the prose omits.
3. Missing admin-visible features that belong on this page: **issue reports**
   (users' **Report a problem** / **My reports**, admin **Issue reports**),
   **Adoption** and **Session analysis** (how people use Agnes; only a
   switch name in the setup table today). Add one card "See how Agnes is
   used" (Activity center, Adoption, Session analysis) with its badge, and a
   card or line for issue reports.
4. Header lines 4–5 have no blank `>` line between them, so "In the product"
   and "Status" render as one paragraph. Same on p05 and p11.

### p11 Agents that can pay

1. "What's next" contains "Purchased Access on real money is implemented; its
   acceptance on mainnet is still pending." That is shipped work, which
   REVISION §2 keeps out of "What's next". Move it to the card "Buy shared
   prepaid access" as a one-line caveat or to Setup notes.
2. Header lines without blank `>` separators (see p10 fix 4).

### t Technical deep dive

1. Add a **feature map** right after section 0: one row per feature page
   (p01–p11) with the builder-half anchor (`p05-agents#how`, ...) and the key
   code entry point. A coding agent given only this page today cannot find
   the wallet ledger, knowledge-graph extraction or semantic-layer adapters,
   which live only in the feature pages.
2. Section 5 lists `agent_response` / `agent_run` on the agent lane but does
   not explain the run lifecycle p05 describes: durable runs
   (`agent_job_durable_runs`, completed by the gateway that hosts the
   session), the 15-minute start deadline (`start_deadline_passed`), and
   `end_reason`. Add a short "Agent runs as jobs" paragraph there.
3. "How agents communicate": add what happens when an unattended run needs a
   person (`APPROVAL_REQUEST` / `QUESTION_REQUEST` with no client attached:
   how it ends, where it surfaces, e.g. the Schedules "needs you" card and
   notifications). This is the hackathon-relevant edge of agent messaging.
4. Section 2 lists "the `/apps/<slug>` data-app proxy" under the api role;
   add "(served on each app's own subdomain; main-origin serving is refused
   by default, section 7)" so a reader does not take it as the launch URL.

## Notes on PASS pages (optional, not blocking)

- p05: header lines merge (see p10 fix 4). "Start from another system ·
  Admin turns on" followed by "Set up by your operator" is correct per
  REVISION §2 but reads as a contradiction; consider "Admin turns on —
  set up by your operator" in the badge text.
- p06, p07: header puts "In Agnes: **Artifacts**" outside the blockquote;
  normalize with the rest (see p04 fix 1).
- p08: header uses "**In Agnes:**" before the tagline; normalize.
- p02, p03, p05, p06, p07, p10, p11: business halves are 895–950 words, at or
  just above the 600–900 target. No cut required; trim only if editing anyway.

## Set-level

**Does p00 truthfully summarize p01–p11?** Yes, with four exceptions, all in
the p00 fix list: the co-drive invite (p01 says API-only), the Sources caption,
"agents follow" definitions (p03 says instructed, advisory), and the Agents
card not naming its web-chat prerequisite. Badges on p00 match the badges on
the feature pages. The "Which should I use?" table matches the permission
story on p05, p06, p07 and p10.

**User-visible features missing from the set** (checked against
`app/web/templates/_app_rail.html` and `app/user_docs/`):

| Feature | Where users see it | Suggested home |
|---|---|---|
| Report a problem / My reports, admin Issue reports | help menu `/me/issues`, admin nav | p10 (card) |
| What's new and News | help menu `/whats-new`, `/news` (News off by default, `features.news_enabled`) | p00 "Learn more" (one line) |
| Getting started / onboarding steps, home page | rail "Getting started", "Show setup steps" | p00 "Who it is for" or p09 |
| Chat data overview | user doc `chat-data-overview.md`, switch `chat_data_overview` (off) | p01 card, Admin turns on |
| Adoption, Session analysis | admin nav | p10 (card) |
| Admin mode / Exit admin | rail, `/me/profile#admin-mode` | p10, one line under Admin |

All other rail entries (Chat, Chats, Agents, Artifacts, Library, Data
packages, Marketplace, Memory, Wallet, Notifications, Activity center,
My connections, What Agnes remembers, artifact watches, How it works,
Documentation) and all other user guides map to a page.

**Does layer 3 answer "queues, how agents message each other"?** Yes. T §5
describes the queue concretely (one `jobs` table, `FOR UPDATE SKIP LOCKED`,
lease tokens, reaper, `NOTIFY agnes_jobs`, lanes with fixed concurrency, how
to add a `JobKind`), the coordination backend and its keys, and notification
fan-out. T §6 "How agents communicate" states plainly that there is no
message bus and tabulates every mechanism (delegation, agent API, triggers,
schedules, watches, outbound webhooks, notifications) with the identity each
runs under, plus shared state as the asynchronous medium. The starter
project is runnable end to end with expected responses, errors, verify and
cleanup. Gaps are the t fixes above (feature map, run lifecycle, unattended
approvals).

**Consistency across languages.** Canonical CS headings, ids `{#why}` …
`{#more}`, CS badges (`Dostupné`, `Zapíná admin`, `Experimentální`) and the
divider "Níže: pro vývojáře" are present on all feature pages. Czech prose in
p05 and p11 is natural and uses vykání consistently. The CS header label
mirrors the EN inconsistency (`V Agnes` on p04, p06, p07, p08; `V produktu`
elsewhere); fix both together.
