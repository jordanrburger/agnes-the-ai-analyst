---
name: agnes-product-news
description: Run the weekly "What's new in Agnes" edition (draft business news entries from the CHANGELOG since the last reviewed commit, validate, and ship them to the in-app Agnes features pages through a PR for a human editor) and refresh the Agnes features pages and their screenshots. Use only when the user explicitly asks for the weekly news edition, a feature-page refresh, or a republish of the artifact copies.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob
---

# agnes-product-news

Keeps two things current: the **business news timeline** ("What's new in
Agnes") and the **feature pages** (an overview, eleven feature pages and the
technical deep dive). Both ship in the image and are what the in-app **Agnes
features** pages read (`/features`, `/api/agnes-features*`, behind the
`agnes_features` switch), so an edition is an ordinary PR to the repository:
CI, review and the changelog rules apply. A generator under
`docs/product/product-pages/` still renders the same content into standalone
HTML and publishes it as Agnes Artifacts on devel (`agnes` CLI,
https://agnes.keboola.dev); that copy is optional and never the source.

```
app/agnes_features/                     SHIPS in the image; the only editable copy
├── pages/<slug>.md                     page sources (English only)
├── news.json                           THE source of truth for the timeline: reader fields,
│                                       immutable entry id, edition metadata
└── media.json                          screenshot manifest: page, n, file, width, height, alt
app/web/static/agnes-features/<slug>-<n>.jpg   screenshots, n = order of the ```screenshot block
docs/product/product-pages/             does not ship (docs/ is excluded)
├── news/provenance.json                source_refs per entry id (CHANGELOG section, fragment sha, quote)
├── news/news.schema.json               entry schema (schema_version 2)
├── news/provenance.schema.json         provenance schema
├── news/EDITORIAL.md                   inclusion rules, field rules, what never goes in
├── news/build_news.py                  validates news.json + provenance, builds news/out/whats-new.{html,md}
├── page-sources.json                   what each page was checked against
├── REVISION-1.md                       binding writing rules for pages (names, badges, permissions, headings)
└── site/                               artifact generator: build.py (pages -> site/out), pages.json,
                                        published.json, links.json, publish.py, publish-state.json
```

Slugs: `overview` (served at `/features`), `ask-agnes`, `company-data`,
`metrics`, `company-knowledge`, `agents`, `artifacts`, `data-apps`,
`skills-and-plugins`, `your-tools`, `governance`, `agent-wallet`, `technical`.
`news`, `whats-new` and `overview` are reserved. The generator and the
artifact files keep the old artifact keys (`p00-front` ... `t-technical-deep-dive`,
`whats-new`); `APP_SLUGS` in `site/build.py` maps them. News entries keep their
`pillar` code (`p01` ... `p11`, `platform`), which follows the same order.

Build dependencies are not in the repo's lock; run every script through
`uv run --no-project --with markdown-it-py --with pillow python …` (written as
`$PY` below). Do not run the repo test suite and do not start servers for this
work.

```bash
PP=docs/product/product-pages
PY="uv run --no-project --with markdown-it-py --with pillow python"
```

## The weekly edition

One edition a week, reviewed by a person before it merges. The
checkpoint is `reviewed_through_commit` in `app/agnes_features/news.json` — the last
`origin/main` commit a human-approved edition covered. Never derive the range
from the newest entry's date: a quiet week, a late release cut or a re-dated
entry would silently drop or repeat changes.

### 1. Compute the source range

```bash
git fetch origin main
BASE=$(python3 -c "import json;print(json.load(open('app/agnes_features/news.json'))['reviewed_through_commit'])")
git merge-base --is-ancestor "$BASE" origin/main || echo "STOP: $BASE is not on origin/main"
HEAD=$(git rev-parse --short=10 origin/main)
HEAD_DATE=$(git log -1 --format=%cs origin/main)

git diff "$BASE" origin/main -- CHANGELOG.md
git diff --name-status "$BASE" origin/main -- changelog.d/
```

- `CHANGELOG.md` diff: new `## [X.Y.Z] - YYYY-MM-DD` sections. Their bullets
  are released; `date` = the section date, `date_basis: release_date`.
- `changelog.d/` with status `A`: a fragment merged to `main` but not yet cut.
  Read it with `git show origin/main:changelog.d/<file>`; `date` =
  `git log --diff-filter=A --format=%cs origin/main -- changelog.d/<file>`,
  `date_basis: main_merge`, its provenance `ref` = that commit sha
  (`git log --diff-filter=A --format=%h origin/main -- changelog.d/<file>`).
- `changelog.d/` with status `D`: the release cut folded the fragment into a
  release. If an existing entry came from that fragment (`date_basis:
  main_merge`), **re-date it**: release date, `date_basis: release_date`,
  its provenance pointing at the CHANGELOG section. Never add a second entry.
- If `$BASE..origin/main` touches neither path, there is no edition this week:
  only move the checkpoint (step 3) in a one-line PR, or skip the week.

### 2. Draft entries

Follow `news/EDITORIAL.md` exactly; it decides inclusion, dedupe and every
field. In short:

- Include new capabilities, material improvements, fixes that restore a core
  workflow or touch correctness/access/money/privacy/lost work, and every
  removal, deprecation, changed default and required user action
  (`action_required`, `action_en`). Exclude scaffolding,
  migrations, tests, refactors, CI and infra with no user outcome.
- Before adding, search `news.json` for the same `feature_key`. A later entry
  must be a new delta for the reader; otherwise extend the existing entry's
  provenance (and summary, if the reader-visible scope grew).
- `status` from the switch default in `git show origin/main:app/switches.py`.
  Anything inside web chat, Artifacts or hosted data apps carries their parent
  in `requires_*`.
- `link` is `/features/<page-slug>#<anchor>` (`/features#<anchor>` for the overview) with the anchors `why, can-do, looks,
  controls, how, build, extend, next, more` — check that the page section
  actually covers the change. If no page covers it, that is a page refresh
  (below), flagged in the PR.
- English only; UI labels as they appear in the product. No other language
  in any field.
- Never: customer or deployment names, internal hostnames, person names,
  secrets, ticket IDs (strip `TEAG-…`, `#1234` from quotes and fragment names).

Append the entries to `app/agnes_features/news.json` and their `source_refs` to
`news/provenance.json`, keyed by the new entry `id` (keep `coverage_start`), then set
`reviewed_through_commit` to `$HEAD`, `reviewed_through_date` to `$HEAD_DATE`
and `generated_at` to the current UTC time (`date -u +%Y-%m-%dT%H:%M:%SZ`).
Scratch notes stay in `news/drafts/` (gitignored); only `news.json` and
`provenance.json` are committed. An entry's `id` is immutable once merged.

### 3. Validate and preview

```bash
$PY $PP/news/build_news.py
```

It exits non-zero and lists every problem when an entry breaks the schema
(missing field, bad enum, over-length title or summary, date outside the
coverage window, malformed link) or when `provenance.json` lacks an entry's
source refs or holds refs for an id that does not exist. Fix and rerun until it prints the entry
count. Then:

- open `$PP/news/out/whats-new.html` in a browser and read the new entries;
- optionally `$PY $PP/site/publish.py --only whats-new` — a dry run that shows
  whether the artifact copy would publish.

### 4. Open the PR for the human editor

Branch `news/edition-$HEAD_DATE`, commit `app/agnes_features/news.json`,
`news/provenance.json` (and any page or screenshot changes made for this
edition) with a one-line `changelog.d/news-edition-$HEAD_DATE.md` fragment
(`### Changed`, "Agnes features timeline updated through <date>"): the content
ships in the image, so the repository's checks apply. Open it ready (not draft). The PR body is
written for the editor, who has not read the CHANGELOG:

- range: `$BASE..$HEAD` and the release sections / fragments it covered;
- the new entries as a table: date, pillar, kind, status, `title_en`, and
  whether `action_required`;
- re-dated or extended entries, with the reason;
- candidates deliberately left out, one line each with the EDITORIAL rule;
- open questions (unclear status, no page section to link to).

The editor is the product owner (GitHub `padak`): request his review on the PR.
Do not arm auto-merge on an edition PR — a clean Devin verdict approves an
organization member's PR automatically, and that is not editorial approval.
The editor approves or asks for changes; the PR is merged only after his
approval. The instance shows the new entries once the merged build is
deployed there.

### 5. Publish the artifact copies after merge (optional)

The standalone artifact copies are a convenience for sharing outside an
instance; the app pages are already current once the build is deployed. From
an up-to-date `main` checkout, logged in with `agnes` (devel) as an
account that is Editor on every artifact in `site/published.json`:

```bash
$PY $PP/site/publish.py                     # dry run: builds, shows what would publish
$PY $PP/site/publish.py --apply --note "What's new through $HEAD"
```

`publish.py` only ever updates the artifacts listed in `site/published.json`;
it never creates one. A slug without a URL is skipped (the What's new page is
published under key `whats-new` once its artifact exists — create it once by
hand, add the URL there and to `links.json`). For each slug it:

1. rebuilds pages and news (unless `--skip-build`);
2. reads `head_version` and `head_mode` with `agnes artifact show <url> --json`;
3. refuses a pinned link (readers would not see the new version) and prints
   the command to serve the latest again;
4. refuses when the head is not the version we last published (someone
   published in between) — review that version, fold its change into the
   sources, then rerun with `--accept-remote-head`;
5. skips the slug when the built HTML, the Markdown source and the
   title/summary/keywords all hash the same as the last publish recorded in
   `site/publish-state.json`; a change to any of them publishes a new version;
6. publishes with `agnes artifact update URL --base-version HEAD_VERSION
   --require-head`, so a publish that lands meanwhile is never overwritten;
7. confirms readers are served the new version, then records it and the
   hashes in `site/publish-state.json` (if not, it records no hashes and
   reports a failure, so the next run retries).

`--only <slug>` limits the run (repeatable); `--force` republishes unchanged
content; `--agnes <command>` runs a different Agnes CLI binary.
The run exits 1 when any slug failed; rerunning is safe, published slugs show
as unchanged.

Then commit `site/publish-state.json` in a small PR ("Record published
versions"), so the next person's run knows what is live.

## Refreshing a feature page

When a feature changes what a page says (the edition PR flags it, or a news
entry has no section to link to):

1. Edit `app/agnes_features/pages/<slug>.md`; keep the `{#id}` anchors and the
   order of the screenshot blocks. A card that a switch or helper governs
   carries its capability key after the badge, `**Title** · Admin turns on
   [artifacts] — text` (and `> **Status:** Admin turns on [chat]` for the page);
   the allowlist of keys is `RESOLVERS` in `app/agnes_features/availability.py`,
   and an unknown key fails the page load. Internal links are app paths:
   `/features/<slug>#<anchor>`. The pages are English only: no second language file,
   no language switch. `REVISION-1.md` is binding: canonical names and
   headings, status badges (`Available` / `Admin turns on` / `Experimental`),
   the one permission story, at most 950 words above the builder divider.
2. Facts only: a capability is backed by a user doc (`app/user_docs/`), code
   or a CHANGELOG entry; every REST path, CLI command and MCP tool in "Build
   on it" is checked against routes, `cli/commands/` and `app/api/mcp/`.
3. `$PY $PP/site/build.py` — read its warnings (missing `{#id}` anchors,
   unparsable diagrams) and open `site/out/<slug>.html`.
4. Bump `AS_OF` in `site/build.py` only after a full review of all pages: it
   is in every footer, so changing it republishes all thirteen.
5. Same PR → merge flow as above; republish the artifact copy with
   `publish.py --apply --only <old artifact key>` if you keep one.

## Screenshots

`site/out/shotlist.json` (written by `site/build.py`) lists every
```` ```screenshot ```` block: page, number, path, required state, crop,
caption. A block shows an image only when `app/agnes_features/media.json` has
an entry for its page and number `n` and the file exists in
`app/web/static/agnes-features/`; a block without one is left out of the page,
never rendered broken. Several entries may point at one file.

- Capture on devel at the path and state the block asks for; crop as stated.
- Save as JPEG, at most 1600 px wide, quality 82
  (`$PY -c "from PIL import Image; im=Image.open('in.png').convert('RGB'); im.thumbnail((1600, 10000)); im.save('app/web/static/agnes-features/<slug>-<n>.jpg', quality=82, optimize=True, progressive=True)"`).
  Never commit PNGs. Add the entry to `media.json` with the real `width` and
  `height` and an `alt` that describes what is visible.
- **Privacy, before every commit:** the directory is served to everyone who can
  reach the instance, switch on or off, so the image ships to every customer.
  Demo data only. No customer or project names, no real people's names, emails or
  avatars (including greetings like "Good afternoon, <name>"), no internal
  hostnames, tokens or share ids, no A/B banners or admin notices, no real
  balances or reconciliation warnings, no internal data-package or marketplace
  names. View every image before it goes in. When a shot fails, do not commit it
  and reshoot on neutral demo content.
- Numbering follows block order: inserting a screenshot block shifts every
  later number on that page, so renumber the files and the `media.json`
  entries in the same change.
