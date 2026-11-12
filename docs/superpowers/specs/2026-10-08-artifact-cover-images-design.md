# Artifact cover images, link previews and library tiles

Status: approved by product owner 2026-10-08.

## Problem

Sharing an artifact's public link on Facebook, LinkedIn, Slack or Teams shows a
grey card with the title only: the reader page emits no Open Graph tags. The
artifacts library has no tiles view, so nothing shows what an artifact
contains without opening it.

## Outcome

1. Every artifact has a **cover image** (glossary term). Resolution order:
   - **author** — uploaded by an editor (REST, CLI, MCP, at create or later);
   - **extracted** — taken from the head version's own HTML: a `data:` URI in
     `<meta property="og:image">`, else the first `<img>` with a `data:` URI
     at least 400x200 px;
   - **generated** — a 1200x630 card the server draws from the title, the
     head summary, the owner name and the instance name.
2. The public reader page (public link without password) carries `og:*` and
   `twitter:*` tags pointing at it. Protected links get no preview.
3. The `/artifacts` library gets a list/tiles toggle; tiles show the cover.
   The SPA grid at `/artifacts-filters` shows the cover instead of the live
   iframe thumbnail when the source is author or extracted.

## Decisions

Revised after a second opinion (OpenAI Codex, gpt-6-astra); the accepted and
rejected findings are listed at the end.

- **Two places, no race.** The *author* cover is an attribute of the artifact,
  like its title: setting or clearing it publishes no version. The *extracted*
  cover belongs to the version it was extracted from: `_write_version`
  extracts it before `finalize_version` and stores it beside the version's
  other blobs (`artifacts/{id}/v{n}/cover.jpg|png`), immutable like them, and
  deleted with the version through the existing blob-deletion queue. Resolution
  on every read: author cover, else the **head** version's extracted cover,
  else the generated card. Pinning the head or publishing therefore needs no
  cover bookkeeping, and a publish can never overwrite an author cover.
- **Storage.** Author cover blob key `artifacts/{id}/cover/{uuid}.{ext}` (a
  fresh key on every set, never content-addressed, so a queued deletion of an
  older blob can never hit a re-attached one); generated cards
  `artifacts/{id}/card/{sha256}.png`, hash over every input (title, summary,
  owner name, instance name, renderer version). Columns on `artifacts`:
  `cover_key`, `cover_sha256`, `cover_updated_at`; on `artifact_versions`:
  `cover_key`, `cover_sha256`. Alembic revision only (artifacts are PG-only).
  The replaced author blob and stale cards go through `artifact_blob_deletions`;
  artifact purge covers the `cover/` and `card/` prefixes.
- **One social rendition.** Every author and extracted image is normalised to
  exactly 1200x630 (scaled to fit, letterboxed on a background sampled from
  the image edge), re-encoded as JPEG (PNG only with alpha), metadata
  stripped, output capped at 1 MB. The same bytes serve unfurlers and library
  tiles; the original upload is not kept.
- **Decoding limits.** Base64 string length is capped before decoding (2.8 M
  characters, about 2 MB decoded); Pillow opens lazily and dimensions are
  checked before pixels load (<= 6000 px per side, <= 25 MP); a
  `DecompressionBombWarning` is an error; formats allowlisted to PNG, JPEG,
  WebP, GIF (first frame); SVG refused. Extraction scans at most 8 `data:`
  candidates per version and stops at the first acceptable one (og:image
  first, then `<img>` at least 400x200).
- **No outbound fetch.** Only `data:` URIs are extracted; an `http(s)`
  og:image in author HTML is ignored by Agnes. Agnes's own tags are injected
  first in `<head>`, so unfurlers that take the first tag use ours; author
  tags are not rewritten (the served document stays the author's bytes).
- **Who sees what.**
  - The reader document injects `og:*`/`twitter:*` tags only when an
    anonymous caller could read it: the existing `resolve_reader_context`
    with no identity succeeds and raises no password challenge. Every other
    response (sign-in, password, access request, 404) is unchanged and carries
    no preview tags: protected links simply get no preview, the same as Teams
    documents for authenticated URLs.
  - Tags: `og:title`, `og:description` (head summary, <= 200 chars),
    `og:url`, `og:image` (+ `:width` 1200, `:height` 630, `:type`), `og:type`
    article, `og:site_name` instance name, `twitter:card`
    summary_large_image, `twitter:image`. All absolute HTTPS, built from the
    configured reader origin (never the request Host), every value
    HTML-escaped.
  - Reader host `GET /p/{share_id}/cover.{jpg|png}`: authorised by the same
    `resolve_reader_context` path as the document (trash, external access,
    password epoch, readable head all apply); denied -> 404. Real
    `Content-Type`, `nosniff`, no redirect to storage. No user-agent
    special-casing anywhere.
  - Main host `GET /api/artifacts/{id}/cover` for library tiles (read access);
    `PUT` (JSON `{"image": "data:image/...;base64,..."}`) and `DELETE`
    (edit access), both audited through `log_safe`.
  - Caching: artifact covers `private, max-age=300` on the main host and
    `no-store` on the reader host; nothing artifact-specific is ever
    `public`. A preview already copied by Facebook, Slack or LinkedIn cannot
    be retracted by Agnes; the user documentation says so next to "make
    public".
- **List payload.** `ArtifactDetail` (and so `ArtifactListItem`) gain
  `cover_source` (`author` | `extracted` | `generated`) and `cover_url`
  (main-host path with `?h=` hash for cache busting).
- **Surfaces.** REST above plus optional `cover` on `POST /api/artifacts`;
  CLI `agnes artifact create --cover FILE`, `agnes artifact cover set ID
  FILE`, `agnes artifact cover clear ID`; MCP `artifact_set_cover` and
  `artifact_clear_cover`; `artifact_get` reports `cover_source`.
- **Library tiles.** `/artifacts` (Jinja) gets a list/tiles toggle remembered
  per browser; a tile shows the cover image, title, owner and summary. The
  SPA grid at `/artifacts-filters` shows the cover image instead of the live
  iframe when `cover_source` is author or extracted.

### Second-opinion findings

Accepted: no public caching of artifact covers (1); reuse the reader
authorisation (2); bounded decoding (3); publish/cover race, solved by the
version-scoped extracted cover (4); fresh blob keys (6); revocation note (7);
absolute URLs and real content types (8); one 1200x630 rendition (9); no
generic tags on protected pages (10); no user-agent logic (11); no
"expired" state (12). Rejected: stripping author OG tags from the served
document (5) — our tags come first, and rewriting author bytes is a larger
change than the risk; a resource-limited decoding worker (3, part) — the
input caps bound the work.

## Not now

Server-side screenshots of the rendered artifact (a headless browser in the
image, running author JavaScript on the server). Revisit only if author and
generated covers prove insufficient.
