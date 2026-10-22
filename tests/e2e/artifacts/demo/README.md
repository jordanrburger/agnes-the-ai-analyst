# Artifacts demo kit

Seeds the local Artifacts compose stack (`tests/e2e/artifacts/`) with the
Artifacts **user-test set**: demo data, people, groups, two service accounts and
fifteen test artifacts ("Test 01 — …" to "Test 16 — …", with "Test 14" left in
the trash), so every Artifacts behaviour (live data, row policies, public links
and passwords, roles and comments, watches, webhooks, readership, the audience
rule, lifecycle, version history) can be clicked through by hand.
The walkthrough is [`LIFE_SITUATIONS.md`](LIFE_SITUATIONS.md); the seed
publishes it as the artifact **"Artifacts — user test guide"**, with the link
table on top and every `{{P01_PAGE}}`-style placeholder replaced by this
stack's real link (an unknown placeholder stops the seed).

Every test page reads like a real document for its story and opens with a
light-blue **Test note** box (`pages.note_box`): one short statement of what
the artifact shows and who should open it. The steps live in the guide, not in
the documents.

Nothing here ships: `tests/` is excluded from the Docker image.

## Seed (one command)

The stack must be up (`docker compose -f tests/e2e/artifacts/docker-compose.yml up -d`).
From the repository root, with the project venv:

```bash
.venv/bin/python tests/e2e/artifacts/demo/seed.py
```

**It deletes every artifact on the instance that is not in the test set** (any
owner; trashed, then purged; each removal is printed). Idempotent otherwise:
re-run it any time. It reuses what exists, restores sharing and settings,
pushes a new version only when a page's content changed (tracked in
`demo/.state.json`, git-ignored), and rebuilds an artifact with a scripted
history (Tests 05, 06, 11, 12) only when that history is incomplete. It also
resets the tester's watches, watch channels and throwaway watcher agents, and
deactivates the `e2e-artifact-data-*` service accounts the e2e suite leaves
behind. It prints a table of every artifact with its page and reader link.

What it creates:

| Thing | Detail |
|---|---|
| Data source `demo` | `/data/extracts/demo/extract.duckdb` (`_meta` + views) over `data/demo_sales.parquet` and `data/demo_kpis.parquet`, inside the app container |
| Tables | `demo_kpis` (local), `demo_sales` (local, `server_only`) registered via `POST /api/admin/register-table`; sync triggered with `POST /api/sync/trigger?source=local` |
| Row policy | on `demo_sales`: `rep_email = $user_email`, or everything for Finance/Leadership. `access_policies.enabled` is switched on through `/api/admin/server-config` (a live flag, no restart, no `instance.yaml` change) |
| Data package | `Demo sales` (both tables) granted to Finance, Sales, Leadership |
| Groups | Finance, Sales, Leadership, AI assistants |
| People | alice@example.com (Finance), bob@example.com and carol@example.com (Sales), dan@example.com (Leadership); the tester is dev@localhost (Admin) |
| Service accounts | `artifacts-demo` (member of Finance, artifact audience Finance + Leadership) runs shared live data; `review-assistant` (member of AI assistants) is the identity the seeded assistant comments are written under |
| Artifacts | 01 Finance dashboard (shared live data), 02 Sales rep view (each reader's own data), 03 Public report, 04 Password-protected public link, 05 Review with comments, 06 Editors-only comments, 07 Shared with me (owned by Alice, for watching), 08 Webhook and access analytics, 09 Over-sharing guard, 10 Company knowledge (Final), 11 Long history (7 versions), 12 Agent exchange, 13 Draft in progress (private), 14 In the trash, 15 Held by the security check (viewer data flagged by the scan), 16 Author not approved (Alice's version, Alice outside "Artifact live-data authors"), plus the guide |

Who does what: the admin's calls go to the main origin (dev mode signs them in
as `dev@localhost`); everything a non-admin does (passage and document
comments, a comment status change by an Editor, reads) goes to the reader host
with that person's PAT. Test 07 is created by the admin and handed to Alice
with the admin ownership transfer, because dev mode cannot sign the main origin
in as anyone else.

The app container keeps `/data` in its own layer, not a volume: if the
container is recreated, the extract disappears while Postgres keeps the
registry. Just re-run `seed.py`; it rewrites the files.

## Simulate data changes

```bash
.venv/bin/python tests/e2e/artifacts/demo/simulate.py bump --region EU --pct 15
.venv/bin/python tests/e2e/artifacts/demo/simulate.py new-day
.venv/bin/python tests/e2e/artifacts/demo/simulate.py reset
.venv/bin/python tests/e2e/artifacts/demo/simulate.py show
.venv/bin/python tests/e2e/artifacts/demo/simulate.py requery      # stale-token test (Test 02)
.venv/bin/python tests/e2e/artifacts/demo/simulate.py new-version  # next travel-policy version (Test 07 watch)
```

`bump`, `new-day` and `reset` rewrite the parquet files in the container and
trigger the sync. They do not touch the artifacts: press **Refresh** in the
Finance dashboard (Test 01) to see the new numbers (add `--refresh` to do that from the
command line; it prints the new revenue by region). The dashboard refreshes at
most once a minute.

## Signing in as a demo user

In `LOCAL_DEV_MODE` the main origin (`http://localhost:8010`) always
authenticates as the seeded admin `dev@localhost`: no login page, and a bearer
token on the main origin is ignored. There is no dev login switch or
`X-Dev-User` header. Two ways to be someone else:

**In a browser: admin view-as, then the reader handoff.** Open a private
window per person:

1. `http://localhost:8010/_legacy/admin/access?lens=simulate`, pick the person, press
   **View a page as them**. The main origin is now read-only as that person
   (banner on top).
2. In the same window, open the artifact's reader link
   (`http://hub.localhost:8010/p/...`). The reader host sends you through the
   sign-in handoff on the main origin, which answers as the viewed-as person,
   so the reader host signs you in as them, read-only, until view-as ends.
3. To switch person, exit view-as (banner) and view as the next person; the
   next reader link signs in again as them. Starting, switching or ending
   view-as makes every reader-host session of that admin stale, so the reader
   host never keeps answering as the previous person.

The reader-host session view-as produces is read-only, like view-as itself:
reads, live data and a viewer-mode refresh work, while comments and
a refresh of a shared dashboard answer `403 view_as_read_only`. It expires
with the view-as ticket (30 minutes). Make those writes as yourself (the admin).

**Anonymous:** open the reader link with no reader-host session. Private
windows of one browser share their cookies until the LAST one is closed, so a
session from an earlier test may still be there: go directly to
`http://hub.localhost:8010/_signout` and confirm. (The reader menu no longer
carries a sign-out row — spec §8.5 v2 redesign, product decision — so
`/_signout` is reached directly rather than through the menu's hamburger
button.) A public artifact then reads as an anonymous visitor; an
instance-only one sends you to sign in, which in dev mode lands as the admin.

**From a script:** `demo_common.mint_user_pat("bob@example.com")` mints a
7-day PAT for a demo user through the app's own PAT code, via `docker compose
exec`. The reader host accepts it as `Authorization: Bearer <PAT>`; the page's
HTML then carries the live-data token (`data-token="..."`) for the `/p/<share>/data*`
calls. Never commit a minted token.

Other options, not recommended here: setting `LOCAL_DEV_USER_EMAIL` on the app
service changes the one dev user but needs a container recreate (which also
wipes `/data`); magic-link sign-in needs an email provider this stack does not
configure.

## Webhooks

Agnes delivers artifact webhooks only to a **public `https`** URL: every
resolved address must be public (`app/chat/webhook_delivery.py::validate_and_resolve`,
the same SSRF guard as agent webhooks). There is no dev bypass in Agnes.
So `http://host.docker.internal:8765` is refused; the seed shows that refusal
when `DEMO_WEBHOOK_URL` is not set. The one exception is the stack's own
`otlp-sink` service: the E2E harness lets `https://otlp-sink:4318/<path>`
through (see `../README.md` → "The OTLP sink"), so a webhook pointed there is
received and shown at `http://localhost:4318/received` with no tunnel.

To receive real deliveries, put any HTTPS tunnel (for example `cloudflared
tunnel --url http://localhost:8765` or `ngrok http 8765`) in front of the
receiver:

```bash
# terminal 1: the tunnel, note its https URL
# terminal 2: register the webhook (the seed prints the signing secret once)
DEMO_WEBHOOK_URL=https://<your-tunnel-host>/hook .venv/bin/python tests/e2e/artifacts/demo/seed.py
# terminal 3: the receiver, verifying signatures with that secret
DEMO_WEBHOOK_SECRET='<secret from the seed output>' \
  .venv/bin/python tests/e2e/artifacts/demo/webhook_receiver.py --port 8765
```

Then read "Test 08 — Webhook and access analytics", add a comment, or push a
version: the receiver prints `artifact.changed` with the event kinds and
`signature: valid`. Deliveries run as `artifact-webhook-deliver` worker jobs,
so allow a few seconds.

## Files

| File | Purpose |
|---|---|
| `seed.py` | sweeps the instance, creates everything above, prints the summary table |
| `simulate.py` | changes the demo data; `requery` publishes a changed query set; `new-version` a new travel-policy version |
| `user_test.py` | runs the product owner's user test (every check id of the plan) with Playwright and writes `results.json` in the checklist's export format plus `summary.txt`: `AGNES_DEMO_PLAN=<checklist.html> .venv/bin/python tests/e2e/artifacts/demo/user_test.py` (seeds first; `--no-seed`, `--only 1,5.4,X`) |
| `webhook_receiver.py` | prints and verifies webhook deliveries |
| `demo_common.py` | HTTP + `docker compose exec` helpers, PAT minting, the reader-host client, the in-container data writer |
| `pages.py` | the artifact pages (test-note box, inline SVG charts, `Agnes.data` / `Agnes.refresh`) |
| `LIFE_SITUATIONS.md` | the user test guide, also published as an artifact |
