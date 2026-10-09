# Visual judge — rendered product pages (2026-10-09)

Method: every `site/out/*.html` rendered in headless Chromium (Playwright) with
`/_static/` rewritten to the repo's vendored `app/web/static/vendor/mermaid.min.js`
and `app/web/static/artifacts/fonts/`. 13 pages x EN/CS x light/dark x
1440x900 / 390x844 = 104 full-page captures, plus per-figure element captures
(EN light desktop, EN dark desktop, EN light mobile, CS light desktop), plus
automated checks: horizontal overflow, Mermaid render count vs figure count,
fallback shown, broken images, raw markdown artefacts, effective diagram font
size (14px x rendered width / viewBox width), JS errors, language-toggle click.

Scratch artefacts:
`/private/tmp/claude-501/-Users-padak-github-agnes-the-ai-analyst--claude-worktrees-artifact-sharing-presentation-mode-17b519/91dfbc66-26d9-4a91-addc-bdecd419f450/scratchpad/judge-visual/`
(`checks.json`, `png/`, `png/el/`, `png/sheet/`).

## What works (set level)

- All 13 pages render in both languages, light and dark. No JS errors (only
  the local font path, a harness artefact). Every Mermaid block renders an SVG
  (0 fallbacks) in both languages, and diagrams render after clicking the
  EN/CZ toggle (checked on all 13 pages; hash and `<html lang>` update).
- No horizontal page scroll at 390px on any page/language/theme.
- No raw markdown artefacts (`{#id}`, `**`, `<!--`, stray `]( )`) in rendered
  text. The `<!-- sources -->` comments stay HTML comments.
- Consistent system: topbar + EN/CZ pill, hero with "In Agnes" chip and status
  badge, Requires callout, card grids with Available / Admin turns on /
  Experimental badges (consistent colours, translated in CZ), framed browser
  screenshots with address bar, DIAGRAM-labelled figures, dark code blocks
  with Copy, full-bleed "Below: for builders" band, TOC with "for builders"
  split, CTA band and footer. Dark mode is well tuned (badges, diagrams, code,
  screenshot frames all re-themed).
- Cross-page links all resolve to the 13 published artifact IDs in
  `published.json`; `#which` / `#how` anchors exist on their targets; links
  carry the current language.

## Main problems (set level)

1. **Mermaid diagrams are too small to read.** Wide left-to-right flowcharts
   are shrunk to the 882px column. Effective label size on desktop: p03 5.3px,
   tech "Data sync flow" 5.0px, p02 6.5px, p04 6.7px, p08 7.0px, p01 7.5px,
   tech "Job queue" 7.4px. On a 390px phone every flowchart drops to 1.8–4px
   (tech page 1.8–3.7px): pure decoration. Only p05 "What an agent may reach",
   p10 "One request" and p11's sequence diagram are legible.
2. **Screenshots contain things that must not ship**: an "HTTP 502" log error
   (p07), customer/internal names (<customer>, <customer>, agnes-infra-keboola, kaide,
   TCRD ticket) in the artifact review shot (p00, p06), a purchase titled
   "OSINT: Hamrat al-Sheikh ..." under mandate "<sensitive mandate>" (p11), real
   colleague names (Access list p10, allowances p11, Library owners p00/p02/
   p04/p07, agent owners p05, artifact owner p06), `petr@keboola.com` and
   `apps.agnes.keboola.dev` URL (p07), "Good afternoon, Petr" (p01, p08), an
   A/B-test banner "Try a new Artifacts page" (p06), "Urgent: Agnes has not
   checked the wallet's payments for 9 hours" banners on 3 of 4 wallet shots
   (p11), test agents "Untitled / jsi test", "Wallet tester" (p05).
3. **Screenshots contradict their captions.** The chat shots in p00/p01
   ("lists the sources it declares") and p03 ("Answers name the definitions
   and tables they declared") show **Sources: none declared**, and both chat
   answers are in Czech inside the English pane (p03's answer is "I have no
   AWS data"). p04 "Shared knowledge, grouped by topic, with vote and dismiss"
   shows the Library (hash-named PNG files) under a `/memory/d/<domain-slug>`
   address. p02 table page caption promises "a sample, the admin's notes";
   the shot shows only columns and ~50% empty white.
4. **Shots are cropped through the left edge** of the app: chat title
   "...nding in room x402 last week" / "...s pricing information" (p00, p01,
   p03), builder chat text and suggestion chips cut (p05 x2, p11). The chat
   shots also render the UI at ~40% so body text is ~6px.
5. **Duplicate shots across pages**: same chat answer on p00 and p01; same
   artifact review shot on p00 and p06; same scrolled Library shot on p04 and
   p07; same Library top on p00 and p02; p05 builder and preview shots are
   near-identical. The set feels thinner than it is.
6. **Sticky TOC collides with the full-bleed builder band** on desktop: while
   the band scrolls past, the TOC links draw on top of the dark band in grey
   (unreadable). See `png/builder-divider-desktop.png`.
7. **Front-page hero is a 34-word sentence at display size** (5 lines EN, 8
   lines on mobile CZ) and carries feature-page meta chips ("In Agnes: the
   whole product", "Requires: see What your organization provides") that mean
   nothing to a business reader.
8. **Pillar card layout**: `.cards--pillars .card-title { margin-top: auto }`
   pushes titles to the bottom, so in a row with one long description the
   others get a large empty gap above the title (front "Ask and find" row).
9. **Mobile tables** squeeze 4 columns into 358px; snake_case switch names
   wrap per character (`agent _profi les`), the CZ "Co kdy použít?" table
   clips its 4th column behind an inner scroll.
10. **CZ leftovers on the front page**: card titles "Getting started",
    "Documentation", "What's new", "Report a problem" stay English in the CZ
    pane.

## Per page

| Page | Verdict | Concrete fixes |
|---|---|---|
| p00-front | REVISE | Shorten H1 to ≤10 words, move the rest to the lede (`pages/p00-front.*.md`); drop the "In Agnes / Requires" chips on the front page (`site/build.py` hero for the front page). Pillar cards: two of three link to Governance — point "Your company runs it" to the tech deep dive or on-prem section. Translate Help card titles in `p00-front.cs.md` lines 54–57 (keep UI label in parentheses). "Call an agent" card is the only Experimental item without its own page; fine, but link it to p01 `#voice` not the page top. Shots: replace chat shot (Czech answer, cropped title, Sources none declared — contradicts caption); replace artifact review shot (<customer>/<customer>/agnes-infra-keboola, TCRD, names); Library shot shows colleague names. Diagram "Where Agnes sits" ~10.5px desktop, 3.8px mobile. |
| p01-ask-agnes | REVISE | Chat answer shot: same as p00 (duplicate, Czech, cropped, no sources). Chats list shot: 13 rows of "Call with CEO · 1 min" + "Untitled chat" — reseed or crop to a varied list. Starter-questions shot: crop "Good afternoon, Petr" and the version/footer line. Sequence diagram "A chat turn" 7.5px desktop — use `wrap`/fewer actors or split. |
| p02-trusted-data | REVISE | Table-page shot (`catalog/t/{id}`): crop the empty lower half and pick a table that shows sample + notes, or fix the caption. Library shot duplicates p00. Diagram "From source to answer" 6.5px: split into two (sources→extract, extract→query path) or switch to `flowchart TB`. |
| p03-trusted-numbers | REVISE | Chat shot is Czech, says there is no data and "Sources: none declared" — the opposite of the caption; retake in EN with a metric answer that lists definitions. Admin semantic-layer shot is a sea of red "missing" with "SharePoint — test tenant" / "Folder Reindex E2E" rows; reseed or crop to healthy rows. Diagram "From a definition to an answer" 5.3px — worst in the set; redraw TB or split. |
| p04-company-knowledge | REVISE | First shot is the Library (hash-named PNGs, <colleague>, <colleague>, <colleague>) under a `/memory/d/<domain-slug>` address — replace with a real memory-domain page showing items, votes, dismiss. Memories shot is an empty state ("Nothing remembered yet") — seed two notes. Diagram 6.7px. Only 2 shots. |
| p05-agents | REVISE | Agents grid shot: remove test agents ("Untitled / jsi test", "Wallet tester", "Halama buyer") and owner names. Builder and Preview shots are cropped through the chat column and nearly identical — keep one, or take Preview with an actual answer. Address bars "(builder open on one agent)" read as fake URLs; use the real path and put the state in the caption. Diagram "Ways an agent run starts" 9.4px desktop / 3.4px mobile. Mobile setup-notes table wraps switch names per character. |
| p06-artifacts | REVISE | Artifacts list shot shows the A/B banner "Try a new Artifacts page… Design A / Design B / Not now" — dismiss before capture. Detail shot shows owner names. Review shot duplicates p00 and carries <customer>/<customer>/kaide/TCRD content and "Jordan Burger" — reshoot on a neutral demo artifact. Address `your-agnes<reader host>/p/<share_id>/review` is garbled; use `<reader-host>/p/<id>/review`. |
| p07-data-apps | REVISE | Detail shot shows **"Failed to load logs: HTTP 502"**, `petr@keboola.com` and a real `apps.agnes.keboola.dev` URL — retake on a running app with logs. Library shot duplicates p04. Diagram 8.4px. Only 2 shots, neither shows an app actually running — add one of the app itself. |
| p08-skills-and-plugins | REVISE (minor) | Library capabilities shot shows "sales-proposal … in <customer>'s letter format" (customer name) — crop or rename. Slash-picker shot shows "Good afternoon, Petr". Diagram 7.0px. |
| p09-your-tools | PASS (minor) | Shots are good and legible. Connector shot shows the real `agnes.keboola.dev` host in the URL field and command — replace with `<your-agnes>` or accept as devel. Diagram 8.3px; nodes "Claude Code"/"Codex" have crossing edges — consider grouping clients in a subgraph. |
| p10-governance | REVISE | Access "simulate" shot lists ~16 real colleague names (emails blurred, names not) — blur names too or seed demo users. "One request, the same checks everywhere" is a 264px-wide, 955px-tall single column — legible but wastes a screen; use LR with 2 rows or a compact stepped list. "Where Agnes runs" has an orphan "Your network" node (no edges) — make it a subgraph containing Agnes. |
| p11-agent-wallet | REVISE | Purchase shot: purpose "OSINT: Hamrat al-Sheikh end-of-season vegetation series", mandate "<sensitive mandate>" — political/military, replace. Overview, purchase and allowances shots all show a red "Urgent: … not checked the wallet's payments for 9 hours" banner and "Reconciliation Delayed" — retake when healthy. Allowances shot shows colleague names (Petr Šimeček, <colleague>, Matyáš Jirák, <colleague>, <colleague>). Builder Spending shot is left-cropped. Sequence diagram is legible but labels cross lifelines ("402 + price, payee, network"); enable `wrap` widths or shorten notes. |
| t-technical-deep-dive | REVISE | No screenshots (fine for layer 3), so diagrams carry it and they are the weakest: "Data sync flow" 5px (unreadable), "Process roles and topologies" has overlapping edge labels ("claim (SKIP LOCKED), heartbeat" over "notify:{user}", "routing lease chat:{id}, chat-out stream" over arrows), "System context" has two orphan nodes ("Administrator", "kai-agent turn engine") with no edges. Redraw sync flow TB, split topology into single-process vs role-split, connect or remove orphans. Page is 27k px desktop / 46k px mobile; the sticky TOC helps on desktop, on mobile it collapses at the top only — add a "back to top"/TOC button. |

## Top 10 by impact

### (a) Generator / CSS (`site/build.py`, `site/assets/`)

1. **Make diagrams readable** (`assets/page.js` `renderDiagrams` + `page.css`
   `.dg-canvas pre.mermaid svg`): after render, if
   `container width / viewBox width < 0.8`, set the SVG to
   `width: viewBoxWidth * 0.8px; max-width: none` so labels stay ≥11px and the
   existing `.dg-canvas { overflow-x: auto }` scrolls; add an "open full size"
   link (SVG in a new tab / lightbox). On ≤700px always do this. Pair with
   content fix #6.
2. **Sticky TOC vs builder band** (`page.css` lines 137 and 276–277): either
   give `.toc` a surface background and `z-index` above the band, or start the
   band's `::before` at the main column (`inset: 0 -100vmax -64px 0` on the
   right only) so the sidebar never overlaps it.
3. **Pillar cards**: remove `margin-top: auto` from
   `.cards--pillars .card-title` (line 202) so titles sit under the badge;
   keep equal heights via grid stretch.
4. **Mobile tables** (`page.css` @media ≤700px): let `.table-wrap` scroll with
   `min-width: 560px` on the table, and `white-space: nowrap` / `word-break:
   normal` on `code` inside table cells so switch names do not split per
   character.

### (b) Content (`pages/*.md`)

5. **Front-page hero** (`p00-front.en.md` / `.cs.md`): ≤10-word headline,
   current sentence becomes the lede; no "In Agnes / Requires" meta on the
   front page; translate the four Help card titles in CZ.
6. **Redraw the illegible diagrams** as top-to-bottom or split: p03 "From a
   definition to an answer", tech "Data sync flow", p02 "From source to
   answer", p04, p08, p01 sequence; fix overlaps in tech "Process roles"; remove
   or connect orphan nodes (tech "Administrator", "kai-agent turn engine"; p10
   "Your network").
7. **Captions must match shots**: p00/p01/p03 chat (sources), p04
   memory-domain, p02 table page. Either retake (preferred, see #8) or reword.

### (c) Screenshots (`site/shots/`)

8. **Remove what must not ship, reseed and retake**: p07-data-apps-3 (HTTP
   502, personal email, real URL); p11-agent-wallet shots (OSINT/<sensitive>
   purchase, Urgent reconciliation banners, colleague names); p00-front-3 /
   p06-artifacts-3 artifact review (<customer>, <customer>, agnes-infra-keboola, kaide,
   TCRD, names); p06-artifacts-1 (A/B banner); p10-governance-1 (colleague
   names); p05-agents-1 (test agents, names); p08 "<customer>" and "Good
   afternoon, Petr" (p01, p08). One clean demo seed (neutral users, demo
   artifacts, healthy wallet, running app) fixes most of these at once.
9. **Retake the chat shots in English with real declared sources**, full
   width (no left crop), at a zoom where body text is ≥10px in the frame:
   p00-front-1 / p01-ask-agnes-1 (same image), p03-trusted-numbers-2. Also
   un-crop the builder shots (p05-agents-2/3, p11-agent-wallet-2).
10. **De-duplicate**: give each page its own shots (p00↔p01 chat, p00↔p06
    review, p04↔p07 Library, p00↔p02 Library, p05 builder vs preview); p04
    needs a real memory-domain shot and a non-empty `/me/memories`, p07 a shot
    of a running app, p02 a cropped table page.

## Kept renders

- `.../judge-visual/png/sheet/p00-front-figs.png` — front figures (Czech chat, review shot with customer names)
- `.../judge-visual/png/sheet/p07-data-apps-figs.png` — HTTP 502 shot
- `.../judge-visual/png/sheet/p11-agent-wallet-figs.png` — OSINT purchase, Urgent banners
- `.../judge-visual/png/sheet/p03-trusted-numbers-figs.png` — 5px diagram, "none declared" chat
- `.../judge-visual/png/sheet/t-technical-deep-dive-figs.png` — tech diagrams
- `.../judge-visual/png/builder-divider-desktop.png` — TOC over builder band
- `.../judge-visual/png/sheet/m-p05-a.png`, `m-p05-b.png` — p05 mobile (tiny diagrams, table wrapping)
- `.../judge-visual/png/sheet/m-p00-cs-dark.png` — front page mobile CZ dark
- `.../judge-visual/png/sl/p00-en-d-0*.png` — front page desktop EN light slices
- `.../judge-visual/checks.json` — automated checks for all 104 renders
