# Final judge — before announcing (2026-10-09)

State judged: `pages/*.md` (last edit 14:57), `site/out/*.html` and
`site/shots/*.jpg` rebuilt 15:43–15:44 (another session was rebuilding during
this review; shots were converted PNG→JPG, content unchanged unless noted),
`news/news.json` (139 entries, reviewed through `d3c08cbc1e`),
`news/out/whats-new.html`. Code checked at `origin/main` (`7191f4b141`).

**Verdict:** the text is in good shape. Every finding from the four earlier
judges is fixed in the pages, and 15 new factual spot-checks are all
correct. What still blocks the announcement: real colleague names in three
screenshots, one timeline entry that tells the agent-sharing permission
story the wrong way round, the p00 "What's new" section not matching or
linking to the new timeline, and one front-page screenshot that does not
match its caption.

## Blocking (fix before announcing)

| # | File | Problem | Exact fix |
|---|---|---|---|
| B1 | `site/shots/p11-agent-wallet-4.jpg` | Allowances table shows six real colleague names (Person and Set by columns). Emails are blurred, names are not. | Blur the Person and Set by name cells too, or retake with demo users. |
| B2 | `site/shots/p07-data-apps-2.jpg` | Library rows show the owners "<colleague>" and "<colleague>", plus a partial email "<colleague>". The file names are hash names. | Blur the Owner column, or crop to the Apps band only (rows "BigQuery row and table security check" and "Little Calculator", with the owner blurred). |
| B3 | `site/shots/p02-trusted-data-1.jpg` | The Files band shows the owners "<colleague>" and "<colleague>", and test rows "Folder Reindex E2E" and "SharePoint — test tenant: Designer". | Crop at the end of the Data packages band (above "Files 24"). The caption is only about data packages anyway. |
| B4 | `news/news.json`, entry `2026-08-27-agent-sharing`, `summary_en` / `summary_cs` | "Its answers use the caller's own data access" contradicts REVISION-1 §3, p00 `#which`, p02 and p05. Code: `app/auth/session_principal.py:37-61` (authority comes from the owner; only row policies bind to the caller). | EN: "People an agent is shared with can now chat with it and call it, not only view it. It works with the agent's access, which comes from its owner; row-level rules still apply to whoever asks, and the owner sees token use per caller." CS: "Lidé, se kterými je agent sdílený, s ním teď mohou chatovat a volat ho, nejen si ho prohlížet. Pracuje s přístupem agenta, který vychází z jeho vlastníka; pravidla pro řádky ale platí pro toho, kdo se ptá, a vlastník vidí spotřebu tokenů po jednotlivých uživatelích." Then rebuild `news/out`. |
| B5 | `pages/p00-front.en.md:105-107`, `p00-front.cs.md:105-107` | "What's new" does not match the timeline. Its "artifacts for wider audiences" corresponds to no timeline entry. It omits major Sept–Oct entries (Artifacts launch and live data, signed webhook triggers, catalog of ~75 MCP servers, AI cost view). It does not link to the timeline, and the timeline is not in `site/published.json`. | Publish `whats-new.html`, add it to `links.json`, and replace the section with: EN "Since September: Artifacts with live data (Admin turns on), agents started by signed webhooks (Admin turns on), a catalog of about 75 tool servers, a Needs you notification inbox and Codex support (Available), voice calls and agents that can pay (Experimental). Every change since 1 August: [What's new timeline](whats-new)." CS likewise: "Od září: Artifacts s živými daty (Zapíná admin), agenti spouštění podepsaným webhookem (Zapíná admin), katalog asi 75 nástrojových serverů, schránka upozornění Needs you a podpora Codexu (Dostupné), hovory s agentem a agenti, kteří umí platit (Experimentální). Všechny změny od 1. srpna: [časová osa novinek](whats-new)." Make sure `build.py` resolves the `whats-new` slug and does not render it as "Page coming soon". |
| B6 | `site/shots/p00-front-2.jpg` (= `p02-trusted-data-2.jpg`, byte-identical) | The front-page caption "The Library shows what you may use, in one place" and address `/library` sit over a data-package page (Finance & Revenue). | Use the cropped Library shot from B3 as `p00-front-2.jpg`, or change the p00 block to `path: /catalog/p/{slug}` with caption "A data package explains what its data can answer." (EN/CS). |

## Nice-to-have

Screenshots:
- `p01-ask-agnes-2.jpg`, `p08-skills-and-plugins-3.jpg`: "Good afternoon, Petr" and a version footer. Crop above the greeting.
- `p00-front-3` / `p06-artifacts-3` (identical) and `p06-artifacts-2`: comment author and owner "Petr Šimeček". This is the product owner's own name, so it is fine if he agrees; otherwise blur it.
- `p06-artifacts-1.jpg`: the A/B banner "Try a new Artifacts page… Design A / Design B" is still there, and the subtitle names the internal host `artifacts.agnes.keboola.dev`. Dismiss the banner and retake.
- `p07-data-apps-3.jpg` (`little-calculator.apps.agnes.keboola.dev`) and `p09-your-tools-1.jpg` (`agnes.keboola.dev`): devel hostnames. Acceptable for an internal announcement; replace them with `<your-agnes>` for external readers.
- `p01-ask-agnes-3.jpg`: 13 rows of "Call with CEO · 1 min". The caption promises Slack, shared and call conversations. Reseed, or crop to a varied list.
- `p11-agent-wallet-1.jpg` / `-4`: "Reconciliation delayed… 10 h ago" / "Delayed" (the Urgent banner is gone). Retake when healthy.
- Left-cropped app chrome: `p00-front-1`, `p01-ask-agnes-1`, `p03-trusted-numbers-2` (chat title "…R trends"), `p05-agents-2`, `p11-agent-wallet-2` (builder chat column).
- Duplicates: p01-1 = p03-2, p00-2 = p02-2, p00-3 = p06-3.
- `p04-company-knowledge-3.jpg`: empty state "Nothing remembered yet". p04 has only this one shot.
- `p03-trusted-numbers-3.jpg`: a sea of "missing" with test sources. `p10-governance-1.jpg`: test groups `eval-*` and `adp-dev`. `p02-trusted-data-3.jpg`: half empty, and a test "BQ ACL sandbox" table.

Timeline vs pages:
- `news.json` `2026-08-12-answer-sources`: the title "Every chat answer lists its sources, checked against what it ran" overstates REVISION-1 §4. Use "Chat answers list the sources they declare, and flag any they never queried".
- `2026-09-03` "Service accounts for automations" links to `p10-governance#can-do`, but p10 never mentions service accounts. Add one line to the p10 card for tokens/automation, or relink to `t-technical-deep-dive`.
- `2026-09-02` scanned PDFs links to `p04-company-knowledge#can-do`; p04 has no OCR mention (it is on p02/p10). Relink or add a line.
- `2026-10-01` "Present any artifact as slides" is `Admin turns on` (parent feature), while the p06 card says `Slides · Available`. Both follow their own rule. Add `requires_en: "Artifacts, which your operator sets up."` so the difference reads as intended.
- `t-technical-deep-dive.en.md:140` / `.cs.md:140`: "kai-agent turn engine, or Docker / E2B sandbox" reads as if E2B were still a chat provider (the timeline says the e2b option was removed; `app/chat/config.py:48`). Use "kai-agent turn engine (E2B-backed sandbox) or Docker".
- `FINDINGS.md` #3 is half wrong. `stack_auto_membership` is `default=False` in the registry, but at runtime the default is `preset_flag_default()` = True under the only preset, `redesign` (`app/instance_config.py:905-943`). The timeline's "Available" is correct. Reword the finding as "registry display default disagrees with the runtime default".

## 1. Earlier judge findings

| Source | Finding | State |
|---|---|---|
| consistency | en dash after badge (p01 cs, p09 cs) | fixed (0 hits) |
| consistency | non-standard status lines p04, p05, p10, p11 | fixed (all status lines are one badge word) |
| consistency | p01 "Use the official definitions" Admin turns on | fixed: `p01-ask-agnes.en.md:41` is Available |
| consistency | p05 triggers need operator note | fixed: `p05-agents.en.md:79` |
| facts | p00 "invite colleagues" | fixed: `p00-front.en.md:29` |
| facts | "Admin turns on" excludes operator-only switches | fixed: `p00-front.en.md:114` |
| facts | p04 `agnes auth token create` prerequisite | fixed (only T explains why it fails, at :71 and :405) |
| facts | p06 `--group Sales` | fixed: `p06-artifacts.en.md:234` uses `<sales-group-id>` |
| facts | p10 finance-close example | fixed: uses `CC-100` (`p10-governance.en.md:284,300`) |
| facts | p10 audit and anonymization overclaims | fixed: `p10-governance.en.md:64-67, 214` |
| facts | p02 shared-agent scenario | fixed: `p02-trusted-data.en.md:26-29` |
| intent | p00 sources caption, definitions wording, agents need web chat, sign-in list | fixed (`p00-front.en.md:31,36,96`) |
| intent | p04 header, status, sessions card, Required wording | fixed (`p04…en.md:3-7,35,37,101`) |
| intent | p10 outbound overclaim, issue reports, Adoption, Session analysis | fixed (`p10…en.md:46-51,87-101`) |
| intent | p11 mainnet item in "What's next" | fixed (`p11…en.md:300-306`) |
| intent | T feature map, run lifecycle, unattended runs, app proxy | fixed (`t…en.md:19-29,160,335,339,381-383`) |
| visual | front hero too long; CZ help titles in English | fixed (`p00…:5`; `p00-front.cs.md:56-59`) |
| visual | TOC over builder band; diagram scaling | appear fixed in CSS/JS (`page.css:137,141`, `page.js:129`); not re-measured |
| visual | HTTP 502, OSINT/<sensitive> purchase, <customer>/<customer>/TCRD review, Urgent banners, test agents | fixed (shots retaken or removed; quarantined originals in `site/shots-quarantine/`) |
| visual | colleague names in shots | **still present**: p11-4, p07-2, p02-1 (B1–B3) |
| visual | "Good afternoon, Petr"; A/B banner; Call-with-CEO list; left crops; duplicates; empty memories | **still present** (nice-to-have) |
| visual | chat shots in Czech / "none declared" | fixed: English answer with two declared sources |

## 2. Timeline vs pages

- All 139 `link` targets resolve to an existing `{#anchor}` on the named page.
- No published field contains a ticket id, email, internal host or person name.
- Statuses agree with `app/switches.py` at `origin/main`. Examples: `issue_reports` off, `voice_calls` off, `wallet` off, `stack_auto_membership` runtime-on, `artifacts` and `data_apps` operator-only.
- Removed items (e2b chat provider, `/api/agents`, old CLI names, `agnes server`, `--token`, `?token=`, plugin system endpoints, skip-unchanged setting) are not described as available on any page. The one exception is the ambiguous wording on T:140 (nice-to-have).
- The major Sept–Oct entries are covered on their target pages: catalog p08, notification inbox p10, voice p01, signed triggers p05, Okta p10, per-person BigQuery p02, chat memory p01, Codex p09, agent git credentials p05.
- Contradiction: B4. Coverage gaps: service accounts, OCR (nice-to-have).
- p00 "What's new": B5.

## 3. Factual spot-check (15 new claims, origin/main): 15 correct

p01:65 no uploads in co-drive (`app/chat/kai_engine_provider.py:2259`) · p02:124 10 GiB snapshot cap (`config/instance.yaml.example:749`) · p02:131 BigQuery 5 GiB scanned / Databricks 1 GiB returned (`app/api/query.py:717`, example:797) · p03:162 three source transports (`app/api/semantic_models.py:280`) · p04:103 `corporate_memory_v2` off, PG-only (`app/switches.py`) · p05:50 notes wait for approval by default (`migrations/versions/0048_agents_v101.py:48`) · p05:209 hourly trigger rate limit, default 60 (`app/api/agent_triggers.py:77-78`) · p06:46 expiry never removes access (`docs/artifacts.md:2067`) · p06:138 default expiry reminder (example:2622) · p07:51 Owner mode default (`app/api/data_apps.py:1814`) · p08:106 guardrails on by default (`app/switches.py`) · p09:116 `/agnes-private` vs `agnes mark-private` (`app/user_docs/privacy-and-your-data.md:89-112`) · p10:41 row/column policies Admin turns on · p11:68-70 Purchased Access 14 days, Apify first (`src/wallet/access_adapters.py:359`) · T:66 `chat.enabled` off, restart, `503 chat_disabled`.

## 4. Rendered HTML

All 13 pages plus `whats-new.html` were rendered headless at 1440 and 390, EN and CZ (56 renders; `/_static/` mapped to the vendored mermaid and fonts).

| Check | Result |
|---|---|
| JS errors / failed requests | 0 |
| Broken images | 0 |
| Diagrams not rendered / fallbacks | 0 |
| Horizontal overflow at 390 | 0 |
| Empty sections | 0 |
| "Page coming soon" links | 0 |
| Placeholder or markdown leftovers | 0 (the only `}}` hits are JSON inside code blocks) |
| English prose in the CZ pane | 0 (one hit is a curl body in a code block) |

Captures: `…/scratchpad/judge-final/png/` (first-screen per page, contact sheets `sheet00-14.jpg` of every embedded shot), checks in `…/scratchpad/judge-final/checks.json`.

## 5. Privacy

Page and timeline text: clean (no customer names, emails, tickets, hostnames
outside the intended `artifacts.agnes.keboola.dev` links). Screenshots: B1–B3
blocking; own-name and devel-host items listed under nice-to-have.
