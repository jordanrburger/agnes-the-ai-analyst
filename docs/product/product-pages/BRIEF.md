# Writing brief — Agnes product pages

Read `00-knowledge-map-and-structure.md` first; it defines the three layers,
the 11 pillars and the deep-page template. Research inputs are in `research/`.

## Decisions already made

- 11 deep pages (P1–P11), one technical deep dive (T), one front page.
- Primary reader of the front page and of sections 1–5 of every deep page: a
  **business user** who does not follow Agnes daily. Sections 6–8 are for
  builders (developers, hackathon teams).
- Every feature carries a status badge: **Available** (on by default),
  **Admin turns on** (shipped, off by default), **Experimental** (shipped,
  off by default, still changing). Designed-but-not-shipped work appears only
  in "What's next", clearly labelled as not available.
- Screenshots will be taken on devel (agnes.keboola.dev). You do not take
  them; you write a shot list.

## Output files

For each page write two files in `docs/product/product-pages/pages/`:
`<slug>.en.md` and `<slug>.cs.md`. Same structure, same section ids. The Czech
version is written natively (not a word-for-word translation), with full
diacritics. UI labels and feature names stay as they appear in the product UI
(English: "Artifacts", "Library", "Definitions"...), explained in Czech on
first use.

## Deep page template (P1–P11)

```
# <Pillar name>
> <one sentence: what it does for you>   [Status: Available | Admin turns on | Experimental]

## Why it matters            (business problem, before/after, 1 concrete scenario)
## What you can do           (capability cards: **title** — one or two sentences)
## How it looks              (screenshot blocks + captions + one short walkthrough)
## Who controls it           (roles, permissions, admin switches, limits)
---  (divider: "Below: for builders" / "Níže: pro stavitele")
## How it works              (diagram block + plain explanation of the mechanism)
## Build on it               (REST / CLI / MCP — minimal, verified examples)
## Extend it                 (extension points)
## What's next               (designed, not shipped — only if evidence exists)
## Learn more                (user docs, related pages P1–P11 / T)
```

A mixed-status pillar shows the badge per capability card, not only per page.

## Special blocks (rendered later into graphics)

Diagrams — describe, do not draw:

    ```diagram
    title: Chat turn
    kind: flow | sequence | layers | context
    nodes: User; Web chat; Sandbox; Broker; LLM provider; Data (DuckDB)
    edges: User -> Web chat: question; Web chat -> Sandbox: turn; ...
    caption: one sentence
    ```

Screenshots — what to capture on devel:

    ```screenshot
    path: /artifacts
    state: list with 5+ artifacts, one with a cover image
    crop: list area only, without the rail
    caption: one sentence
    ```

Charts, if a number tells the story: a `chart` block with the data and its
source. Never invent numbers.

## Rules

- **Facts only.** Every capability must be backed by a user doc
  (`app/user_docs/`), code, or a CHANGELOG / `changelog.d/` entry. Spec
  headers often say "proposed" while the feature shipped, and vice versa —
  status comes from `app/switches.py` defaults and the CHANGELOG.
- **Examples are verified.** Every REST path, CLI command and MCP tool name in
  "Build on it" is checked against the code (route decorators, `cli/commands/`,
  `app/api/mcp/`). If you cannot verify it, leave it out.
- **Plain language** in sections 1–5: outcomes, not internals. No jargon
  without a one-line explanation. No marketing superlatives.
- **No customer names**, deployment names, internal hostnames, secrets, or
  person names. Use `<your-agnes>` for the instance host in examples.
- Length: about 1,200–2,200 words per language for a deep page.
- At the very end of the English file only, add `<!-- sources: ... -->` with
  the file paths you relied on (for review; stripped before publishing).
- Write only your own page files. Do not edit code, do not run tests, do not
  start servers.
