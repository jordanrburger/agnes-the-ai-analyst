# Embedded pages: older pages Agnes frames inside itself

Agnes refuses to be framed. Every response carries `X-Frame-Options: DENY` and
`Content-Security-Policy: frame-ancestors 'none'`
(`app/middleware/security_headers.py`), because the admin and owner pages are
the most valuable clickjacking target in the product.

The Inbox pane is the one place Agnes frames its own pages. A React page
renders natively in the pane and needs nothing from this document. An older
Jinja page cannot, so it is framed, and each framed page is a reviewed
exception listed in one place: `EMBEDDABLE_PAGES` in
`app/middleware/frame_embedding.py`.

## The rule

A response is frameable only when **all** of these hold:

1. The request is a `GET` or `HEAD`.
2. The route that served it is one of `EMBEDDABLE_PAGES`. The middleware
   compares the matched route template (`scope["route"].path`), not a URL
   prefix, so `/artifacts/handoff` is never mistaken for `/artifacts/{artifact_id}`
   and no `/admin` prefix is ever opened wholesale.
3. The query string carries `embedded=1`.

Then, and only then, the response gets `frame-ancestors 'self'` instead of
`'none'` and no `X-Frame-Options`. `'self'` admits only a page on the same
origin as Agnes. A sibling data-app sub-domain is a different origin and is
refused. The same page without `embedded=1`, any other page, and any other
origin are refused exactly as before.

Behind the bundled Caddy, the edge still adds `X-Frame-Options: DENY` to every
response. Browsers ignore `X-Frame-Options` when the response carries a CSP
`frame-ancestors` directive, so the app's `'self'` wins. The collections PDF
viewer (`app/api/collections.py`) relies on the same precedence today. A
customer's own proxy that adds its own `Content-Security-Policy` with
`frame-ancestors 'none'` is combined with the app's and wins, which breaks the
pane without weakening anything: the Inbox then shows the item's summary.

## What embedded mode changes on the page

`base_ds.html` reads `embedded_view(request)`, which applies the same check as
the middleware, so a page is never chrome-less unless it is also frameable.
In embedded mode the page drops the rail and phone top bar, the skip link, the
admin section nav, the footer, the "Report a problem" dialog, the tour boot and
the local-dev audience switch. It keeps the view-as banner, because a read-only
session must stay visible wherever it renders, and it still loads `app.js`,
which the rail normally brings, because the pages confirm their actions with
its toasts.

`_embedded_pane.html` adds pane-width layout fixes, scoped to
`html[data-embedded]` so the full page never changes, and a small script:

- A link to the same page, or to a page in the same `section`, stays in the
  pane and keeps `embedded=1`. The store submissions list, a submission's
  detail and a store entry form one section, so a moderator moves between them
  without leaving the pane. A link back to the page the frame came from keeps
  that page's filters. Every other link, and every link that is not `http(s)`
  after parsing, is left to the browser or opens in the main window
  (`target="_top"`), so the pane never becomes a second browser.
- A `GET` form that stays in the pane keeps `embedded=1`. A form that leaves it
  targets the main window.
- Script navigation goes through `window.AgnesNav.go(url)`, which applies the
  same rule. Pages call it when it exists and fall back to `location` when
  they are not embedded.
- Esc posts `{type: "agnes:embedded-escape"}` to the parent on the Agnes
  origin, so the Inbox can close the pane, unless the page owns that key press:
  focus is in a field, a dialog, menu or popup is open, or a page handler
  called `preventDefault()`.
- Every load posts `{type: "agnes:embedded-location", url}` with the plain URL,
  so "Open full page" follows the person from a list to an item.
- A successful same-origin `fetch` that is not a `GET` or `HEAD` posts
  `{type: "agnes:embedded-changed"}`, and so does the first load after a
  non-`GET` form submitted inside the pane, so the Inbox refreshes the list as
  soon as the person acts instead of on its next check.
- An error page carries `<meta name="agnes-page-error" content="<status>">`.
- A page opened with `embedded=1` outside a frame reloads itself without it,
  with the full chrome.

## Hand-off to the Inbox

`frame_url_for(url)` turns a notification link into the URL to frame, or
`None` when the link is not an embeddable page. The Inbox decides per item:
a React route renders natively, an item with a frame URL is framed, anything
else shows the summary. "Open full page" uses the plain link, or the latest
`agnes:embedded-location`. The Inbox remounts the frame per item (two items can
differ only by `#fragment`), falls back to the summary when the frame did not
load an embedded Agnes page, and tells by reading `data-embedded="pane"` on
the frame's `<html>`, not by the URL: an expired session redirects to `/login`,
which stays unframeable. A caller without access, or a page that no longer
exists, gets an error page whose URL still carries `embedded=1`; the
`agnes-page-error` marker is how the Inbox tells it apart and shows the summary
saying the page can no longer be opened. It accepts a message only when `event.origin`
is the Agnes origin and `event.source` is its own frame.

## Why same-origin framing adds no new attack

Clickjacking needs a hostile page to frame the target. With `'self'` the framer
must be served by Agnes itself. Most author-controlled markup is on another
origin (the artifacts reader host, data-app sub-domains) or sandboxed into an
opaque origin (the chat artifact dock, artifact previews), which `'self'` does
not match. Uploads, chat and collection files are served from closed media-type
lists with `nosniff`.

Two cases do run author script on the main origin: a data app served there by
operator choice (`data_apps.allow_same_origin`), and any data app opened
through its preview link (`data_apps_proxy.py`, the `via_preview` branch),
which the chat's App preview frames without a sandbox. Such a page can now
frame these five pages. It gains nothing by it: it already runs script with the
viewer's session and can call the same APIs directly, which is strictly more
than a click it tricks the viewer into. If that preview path is ever isolated
from the session, revisit this section.

State-changing calls from these pages are `fetch` requests to `/api/**` with
the session cookie. `CsrfOriginMiddleware` refuses them on a cross-origin
`Sec-Fetch-Site`, and a framed same-origin page reports `same-origin`, so the
pages work in the pane and stay protected outside it.

## Adding a page

Add a page only after reviewing it, and only while it is still a Jinja page.
`tests/test_frame_embedding.py` fails when:

- an entry has no section below whose heading names its `review` key in
  backticks, or the section is missing one of the five fields;
- the section's **Route** differs from the entry's route;
- the route is not a `GET` HTML route of the app;
- the page is `spa: true` in its `web/pages/<page>.json` route record. A page that moves to React
  renders natively in the pane, so its entry is removed in the same PR.

## Reviewed pages

### Artifact page (`artifact-page`)

- **Route:** `/artifacts/{artifact_id}`
- **Who can open it:** anyone with at least Reader access to the artifact. A
  caller without access gets the same 404 as on the full page; framing does not
  change who can load it.
- **Actions:** sharing, people and groups, access-request approve/decline,
  lifecycle and expiry, live-data review, summary, versions, links, watches,
  webhooks, trash and ownership transfer. All are `fetch` calls to
  `/api/artifacts*`, gated per level server-side and by `CsrfOriginMiddleware`.
  No HTML form posts.
- **Links out:** the reader-host links (`Open ↗`, versions, compare) already
  open in a new tab. The back crumb is hidden in the pane. Opening another
  artifact from the context graph goes to the main window.
- **Reviewed:** 2026-10-07. The compare modal frames the reader host's
  `/v/<n>/embed`, whose `frame-ancestors` names the main origin; a further
  ancestor on the same origin still satisfies it. Its `message` listeners check
  `event.source` against its own frames, so the Inbox cannot spoof them.

### Store submissions (`store-submissions`)

- **Route:** `/admin/store/submissions`
- **Who can open it:** admins (`require_admin`).
- **Actions:** none on the list itself. Filters are a `GET` form and links.
- **Links out:** a row and its name open the submission detail in the pane.
  "Store lint" and every other page open in the main window.
- **Reviewed:** 2026-10-07. Hash, size, findings and model are hidden in the
  pane so name, version and status stay visible; the detail page shows the
  findings. A test pins which columns those are.

### Store submission detail (`store-submission-detail`)

- **Route:** `/admin/store/submissions/{submission_id}`
- **Who can open it:** admins (`require_admin`).
- **Actions:** override and publish, rescan, retry and delete are `fetch`
  calls to `/api/admin/store/*` behind `require_admin` and
  `CsrfOriginMiddleware`; confirmations use the page's own modal. "Download
  bundle" is a link, so it downloads from the main window.
- **Links out:** the "Back to all submissions" link is hidden in the pane,
  since each submission now has its own Inbox notification; links to sibling
  submissions and "Manage this skill" stay in the pane. The page's section
  cards lose their frame in the pane. After a delete the pane returns to the
  list.
- **Reviewed:** 2026-10-07.

### Corporate memory (`corporate-memory`)

- **Route:** `/admin/corporate-memory`
- **Who can open it:** admins (`require_admin`).
- **Actions:** approve, mark as required, reject, edit, bulk actions, domains,
  contradictions and duplicates. All are `fetch` calls to `/api/memory*` and
  `/api/admin/*` behind admin gates and `CsrfOriginMiddleware`.
- **Links out:** published memory pages already open in a new tab; every other
  link opens in the main window. Tab switching is in-page.
- **Reviewed:** 2026-10-07.

### Store entry (`store-entry`)

- **Route:** `/marketplace/flea/{entity_id}`
- **Who can open it:** any signed-in user for an approved entry; the owner and
  admins for a quarantined one, as on the full page.
- **Actions:** add to my agents, restore a version, delete (owner), and the
  quarantine banner's details. All are `fetch` calls to `/api/store/*` and
  `/api/marketplace/*` behind owner or admin checks and `CsrfOriginMiddleware`.
- **Links out:** "Open submission detail" (admins only) stays in the pane. The
  marketplace and an entry's inner skill and agent pages open in the main
  window. After a delete the main window goes to the marketplace.
- **Reviewed:** 2026-10-07.

## Not framed

- The reader host (`artifacts.host`) pages that mention and share notifications
  link to, such as `/p/{share_id}/review`. They are another origin with their
  own header posture (`app/artifacts/headers.py`), and opening them to the
  main origin is a separate review.
- Pages that have moved to React: Store moderation, Issue reports, Studio
  suggestions and Schedules render natively in the pane.
