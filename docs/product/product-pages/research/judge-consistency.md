# Judge: consistency (REVISION-1)

Mechanical checks over all 26 files in pages/. Passed with zero findings: H1 per page (EN+CS), section ids (exactly why..more, identical order EN/CS), Czech/English canonical headings, divider text, all page slugs, all in-page `#anchors`, `{#which}` on p00, EN/CS counts of screenshot/diagram/code blocks and cards (all equal), card badge EN vs CS (identical per card), customer names, internal hostnames, "push" as a query mode, "Flea Market" (once, p08 only).

## Findings

| file | line | rule | problem | fix |
|---|---|---|---|---|
| p01-ask-agnes.cs.md | 35,39,44,49,54,58,65,69,73,77,81 | 2 badge format | All 11 cards use an en dash: `· <Admin turns on, Czech label> – text`; spec is `· Badge — text` (em dash) | Replace ` – ` after badge with ` — ` |
| p09-your-tools.cs.md | 33,38,44,48,55,59 | 2 badge format | Same en dash on all 6 cards | Replace with em dash |
| p04-company-knowledge.en/cs.md | 7 | 2 status | Status line is `Available; document facts, SharePoint and personal memory: Admin turns on` (CS likewise) - not one allowed badge | Use `> **Status:** Available` (cards carry their own badges) or put the mixed note in a `Requires:` line |
| p05-agents.en/cs.md | 6 | 2 status | `Available · each capability below carries its own badge` - extra wording | `> **Status:** Available`; drop the remark |
| p10-governance.en/cs.md | 5 | 2 status | `Available · some controls Admin turns on (marked on each card)` | `> **Status:** Available` |
| p11-agent-wallet.en/cs.md | 6 | 2 status | `Experimental — off by default and still changing` (CS likewise, in Czech: `Experimental — off by default...`) | `> **Status:** Experimental`; move the explanation into a `Requires:` line |
| p01-ask-agnes.en.md | 42 (cs 44) | 6 badge consistency | "Use the official definitions" is `Admin turns on`; the same capability on p03 (lines 34, 46) and p09 (37) is `Available`. Body text on p01 even says definitions exist on every instance | Make it `Available` and keep "needs web chat on" as a Requires note |
| p00-front.en.md / p04 | 23 vs p04 status | 6 badge consistency | p00 card for p04 says `Available`, p04 Status line is a mixed string (see above) | Resolved when p04 status becomes plain `Available` |
| p05-agents.en.md | 75 | 6 / REVISION §2 | "Start from another system" badge `Admin turns on` but body says "Set up by your operator" and T table says `editable=False` (operator only) | Add `**Requires:** set up by your operator`; check badge wording stays `Admin turns on` as on p10 Telegram |
| p01-ask-agnes.en.md | 82 | 6 (info) | Telegram described in p01 without a badge, p10 line 83 says `Admin turns on` + operator | OK as long as p01 stays one line; no change needed |
| all deep pages (p01-p11) | whole business half | 5 shape | Business half (H1 to divider, incl. header block) is 920-1130 words; target 600-900. EN: p01 1028, p02 1057, p03 1053, p04 991, p05 1131, p06 1049, p07 1073, p08 1038, p09 1030, p10 1065, p11 1127; CS: 921-1068 | Trim; informational, not a rule 1-9 check |
| p02 en/cs (2 vs 3 Requires), p03 (3 vs 4), p04 (1 vs 2), p08 (1 vs 2) | - | 8 parity | EN has one fewer `Requires:` line than CS (difference 1, below threshold) | Check whether CS added a line the EN lacks |
| p03 en/cs | 146 | 9 hostnames | `ossie.apache.org` external link | acceptable (public standard); no change |
| p06, p07, p02, p03 en/cs | various | 5 links | `/documentation/...` links (finding-data, connect-bigquery-account, cli-and-claude-code, metrics-and-definitions, artifacts, notifications, chats, data-apps) are instance paths, not page slugs | Intentional; confirm the pages exist in app/user_docs |
| perm scan (rule 7) | - | 7 | 32 hits for "directly" (and its Czech equivalent)/"same access"/"never exceed". All reviewed: agent "granted directly by an admin" matches §3 exception (p01 151, p02 122, p05 129/170, p10 34, T 358); the rest are non-permission uses (call validator directly, Anthropic directly, p11 185 "spend never exceeds a limit" = wallet limit). p09 en 134 caption "same access check" is a gate, not an access claim | No contradiction found |

## Feature -> badge table (EN)

| feature | pages and badges | consistent |
|---|---|---|
| Slack (ask) | p01 Admin turns on; p05 Admin turns on; p10 Slack notifications fine | yes |
| Telegram | p01 one-line (not askable); p10 Admin turns on + operator; p09 mention as channel | yes |
| Voice calls | p00 Experimental x2; p01 Experimental; p05 Experimental | yes |
| Memory mining | p04 Available; p10 Available | yes |
| Chat memory (preferences) | p01 Admin turns on; p04 Admin turns on | yes |
| Agent notebook | p04 Available; p05 Available | yes |
| Definitions in chat | p01 Admin turns on; p03 Available; p09 Available | NO (above) |
| Sources/provenance row | p01 Admin turns on (chat) | n/a |
| Shared chats (co-drive) | p01 Admin turns on; p10 text only | yes |
| Artifacts list | p06 Admin turns on only | n/a |
| Covers and link previews | p06 Available only | n/a |
| SharePoint | p02 Admin turns on; p04 Admin turns on | yes |
| BigQuery passthrough (own account) | p02 Admin turns on only | n/a |
| Row/column access policies | p02 Admin turns on; p10 Admin turns on | yes |
| Inbound triggers | p05 Admin turns on (operator) | yes, see Requires note |
| Wallet | p00 Experimental; p11 all Experimental | yes |
| Store sharing | p08 Available only | n/a |

## Counts per rule

- 1 H1: 0
- 2 status/badge wording and format: 5 pages x2 languages status lines (p04, p05, p10, p11 = 8 lines) + 17 cards with en dash (p01 cs 11, p09 cs 6) = 25
- 3 ids/headings: 0
- 4 divider: 0
- 5 links/anchors: 0 broken (18 `/documentation/` instance links noted, intentional); shape overshoot noted on 22 files
- 6 feature/badge mismatch: 1 real (definitions in chat, p01 vs p03/p09), 1 derived (p00 vs p04 status), 1 Requires note (p05 inbound triggers)
- 7 permission story: 0
- 8 parity: 0 over threshold (4 pages differ by 1 in Requires lines)
- 9 banned terms: 0
