# Vendored third-party assets

These files are committed verbatim — no build step — so the cloud-chat
web UI works on a fresh deployment without an offline asset pipeline.

## marked.min.js

- **Project:** [marked](https://github.com/markedjs/marked) — Markdown parser
- **Version:** 12.0.2
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js
- **Used in:** `app/web/templates/chat.html` (rendering assistant Markdown
  replies in the `/chat` web UI).

## highlight.min.js

- **Project:** [highlight.js](https://github.com/highlightjs/highlight.js) — syntax highlighter
- **Version:** 11.10.0 (CDN "common" build — ~30 languages incl. bash, sql,
  python, json, yaml, javascript)
- **License:** BSD-3-Clause
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.10.0/highlight.min.js
- **Used in:** `app/web/templates/chat.html` (code-block highlighting inside
  the `/chat` web UI) and `admin_chat.html`.

## highlight.min.css

- **Project:** highlight.js — `styles/github.min.css` theme
- **Version:** 11.10.0
- **License:** BSD-3-Clause
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.10.0/styles/github.min.css

## mermaid.min.js

- **Project:** [mermaid](https://github.com/mermaid-js/mermaid) — diagrams from text
- **Version:** 11.16.1
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js
- **Used in:** `app/web/static/js/chat.js` (` ```mermaid ` fences in assistant
  replies).
- **Size:** 3.5 MB — by far the largest asset here, so it is **not** loaded
  with the page. `renderMermaidBlocks()` injects the script only when a
  message actually contains a diagram, and caches the promise for the session;
  a user who never sees one never downloads it. Do not move it into a
  `<script>` tag in the template.
- **Why the single-file build and not the ESM one:** `mermaid.esm.min.mjs`
  code-splits and fetches its own chunks at runtime, which a verbatim
  single-file vendoring cannot serve. This build ends with
  `globalThis["mermaid"] = …`, so a plain script tag is enough.

## html-to-image.min.js

- **Project:** [html-to-image](https://github.com/bubkoo/html-to-image) — DOM-to-image renderer (SVG `<foreignObject>`, so the browser itself paints modern CSS)
- **Version:** 1.11.11
- **License:** MIT
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/html-to-image/1.11.11/html-to-image.min.js
- **Used in:** `app/web/static/js/issue_report.js` (the "Report a problem"
  dialog's optional screenshot). Lazy-loaded — only fetched the first time a
  report is filed with the screenshot checkbox on, via
  `window._agHtmlToImageUrl` (stamped in `_app_scripts.html`, same
  cache-buster pattern as `_agMermaidUrl`), same reasoning as mermaid.min.js
  below: a caller who never attaches a screenshot never downloads it.
  Chosen over html2canvas: the paper skin's `color-mix()` colors come back
  from `getComputedStyle` as `color(srgb …)`, which html2canvas 1.4.1 cannot
  parse ("unsupported color function"), so it failed on every page.

## lucide-sprite.svg

- **Project:** [Lucide](https://lucide.dev) — icon set
- **Version:** icon bodies from `@iconify-json/lucide` 1.2.118
- **License:** ISC (https://github.com/lucide-icons/lucide/blob/main/LICENSE)
- **Source:** generated — a curated subset of Lucide as one SVG sprite
  (`<symbol id="<lucide-name>">` per icon). The canonical name list lives in
  `src/chat_icons.py`; `tests/test_chat_icons.py` fails if the sprite and the
  list drift.
- **Used in:** injected inline into every page by
  `app/web/static/js/icon_sprite.js` (external-document `<use>` only works in
  Safari 17.1+), then referenced same-document by
  `app/web/static/js/chat_icons.js` (chat tool-card status icons and the
  model-facing `icon:<name>` inline vocabulary, #1503) and the
  `ds.icon(name)` macro in `app/web/templates/_components.html`.
- **Regenerating** (after editing `src/chat_icons.py`): download
  `https://cdn.jsdelivr.net/npm/@iconify-json/lucide@<VER>/icons.json`, then
  for every name in `ALL_ICON_NAMES` emit
  `<symbol id="<name>" viewBox="0 0 24 24"><body></symbol>` into the sprite
  (resolve iconify aliases via `aliases[name].parent`).

## Updating

To refresh a vendored asset:

```bash
cd app/web/static/vendor
curl -sSL -o marked.min.js  https://cdn.jsdelivr.net/npm/marked@<VER>/marked.min.js
curl -sSL -o highlight.min.js  https://cdnjs.cloudflare.com/ajax/libs/highlight.js/<VER>/highlight.min.js
curl -sSL -o highlight.min.css https://cdnjs.cloudflare.com/ajax/libs/highlight.js/<VER>/styles/github.min.css
curl -sSL -o mermaid.min.js https://cdn.jsdelivr.net/npm/mermaid@<VER>/dist/mermaid.min.js
curl -sSL -o html-to-image.min.js https://cdnjs.cloudflare.com/ajax/libs/html-to-image/<VER>/html-to-image.min.js
```

Then update the version numbers above in the same commit.

## codemirror.min.js

- **Project:** [CodeMirror 6](https://codemirror.net/) — code editor component
- **Version:** pinned exactly, all 21 packages in the closure — the six the
  bundle entry imports (`@codemirror/state` 6.7.5, `@codemirror/view`
  6.43.12, `@codemirror/commands` 6.11.1, `@codemirror/language` 6.12.4,
  `@codemirror/lang-markdown` 6.5.2, `@lezer/highlight` 1.2.3) **and every
  transitive one** (`@codemirror/autocomplete`, `lang-css`, `lang-html`,
  `lang-javascript`, `lint`; `@lezer/common`, `css`, `html`, `javascript`,
  `lr`, `markdown`; `@marijn/find-cluster-break`, `crelt`, `style-mod`,
  `w3c-keyname`). The transitive ones are pinned because `npm install` with
  no lockfile resolves anything it is not given exactly through a `^` range,
  which would leave the bundle free to change under a recipe that claims to
  reproduce it. `build.sh` fails if npm installs a package the list does not
  name.
- **License:** MIT (every package above)
- **Source:** **built, not downloaded** — `scripts/vendor/codemirror/build.sh`,
  which pins every version exactly, bundles
  `scripts/vendor/codemirror/entry.mjs` with esbuild 0.28.2 and writes this
  file. That script is the provenance the other entries here keep a CDN URL
  for, and it is the only one: a page fetching CodeMirror at runtime would
  break the egress-restricted hosts `docs/on-prem-deployment.md` supports.
  `tests/test_issue_comment_editor.py` pins this file's SHA-256 always, and
  re-runs the script and compares byte for byte when
  `AGNES_VERIFY_VENDOR_BUNDLE=1` — opt-in, because a committed bundle exists
  precisely so that no build step sits on anyone's CI or deploy path.
- **Used in:** `app/web/static/js/issue_editor.js` (the reply box on
  `/me/issues` and `/admin/issues`). Lazy-loaded — only fetched the first
  time a report drawer is opened, via `window._agCodeMirrorUrl` (stamped in
  `_app_scripts.html`, same cache-buster pattern as `_agMermaidUrl`), same
  reasoning as mermaid.min.js: a reader who only looks at the list never
  downloads it.
- **To upgrade:** bump the pins in `build.sh`, run it, and update
  `scripts/vendor/codemirror/bundle.sha256` with the new digest. Nothing else
  changes, and nothing is installed anywhere else.
