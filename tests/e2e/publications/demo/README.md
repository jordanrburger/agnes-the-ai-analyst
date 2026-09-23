# Artifacts demo kit

Seeds the local Publications compose stack (`tests/e2e/publications/`) with demo
data, people, groups, a service account and one artifact per life situation, so
every Artifacts wave-2 behaviour (live data, row policies, public links, guests,
readership, webhooks, the audience rule) can be clicked through by hand.
The walkthrough itself is [`LIFE_SITUATIONS.md`](LIFE_SITUATIONS.md), a
step-by-step test script; the seed publishes it as the artifact **"Artifacts —
life situations"**, with the link table on top and every `{{A_PAGE}}`-style
placeholder replaced by this stack's real link (an unknown placeholder stops
the seed). A fresh stack gets the guide as a one-line v1 plus the full text as
v2, so its own "compare versions" step has something to compare.

Every demo page reads like a real document for its story (the board pack and
the Finance dashboard show live KPI numbers with "Data as of" and Refresh) and
opens with a light-blue **Demo note** box (`pages.demo_note`): what the
artifact demonstrates, who should open it, what to try. Keep new pages to that
shape: an explanation that looks like an error message confuses testers.

Nothing here ships: `tests/` is excluded from the Docker image.

## Seed (one command)

The stack must be up (`docker compose -f tests/e2e/publications/docker-compose.yml up -d`).
From the repository root, with the project venv:

```bash
.venv/bin/python tests/e2e/publications/demo/seed.py
```

Idempotent: re-run it any time. It reuses what exists, restores sharing and
settings the walkthrough changes, and pushes a new artifact version only when a
page's content changed (tracked in `demo/.state.json`, git-ignored). It prints a
table of situation, artifact page, reader link and who to sign in as.

What it creates:

| Thing | Detail |
|---|---|
| Data source `demo` | `/data/extracts/demo/extract.duckdb` (`_meta` + views) over `data/demo_sales.parquet` and `data/demo_kpis.parquet`, inside the app container |
| Tables | `demo_kpis` (local), `demo_sales` (local, `server_only`) registered via `POST /api/admin/register-table`; sync triggered with `POST /api/sync/trigger?source=local` |
| Row policy | on `demo_sales`: `rep_email = $user_email`, or everything for Finance/Leadership. `access_policies.enabled` is switched on through `/api/admin/server-config` (a live flag, no restart, no `instance.yaml` change) |
| Data package | `Demo sales` (both tables) granted to Finance, Sales, Leadership |
| Groups | Finance, Sales, Leadership |
| Users | alice@example.com (Finance), bob@example.com and carol@example.com (Sales) |
| Service account | `artifacts-demo` (member of Finance), artifact audience Finance + Leadership |
| Artifacts | A. Finance dashboard, B. Sales rep view, C. Public report, D. Guest review, E. Access analytics + webhook, F. Over-sharing guard (a board pack with live numbers under the service account; the seed runs its first refresh, then tries the two changes the audience rule must refuse), plus the life-situations guide |

The app container keeps `/data` in its own layer, not a volume: if the
container is recreated, the extract disappears while Postgres keeps the
registry. Just re-run `seed.py`; it rewrites the files.

## Simulate data changes

```bash
.venv/bin/python tests/e2e/publications/demo/simulate.py bump --region EU --pct 15
.venv/bin/python tests/e2e/publications/demo/simulate.py new-day
.venv/bin/python tests/e2e/publications/demo/simulate.py reset
.venv/bin/python tests/e2e/publications/demo/simulate.py show
.venv/bin/python tests/e2e/publications/demo/simulate.py requery   # stale-token test
```

`bump`, `new-day` and `reset` rewrite the parquet files in the container and
trigger the sync. They do not touch the artifacts: press **Refresh** in the
Finance dashboard to see the new numbers (add `--refresh` to do that from the
command line; it prints the new revenue by region). The dashboard refreshes at
most once a minute.

## Signing in as a demo user

In `LOCAL_DEV_MODE` the main origin (`http://localhost:8010`) always
authenticates as the seeded admin `dev@localhost`: no login page, and a bearer
token on the main origin is ignored. There is no dev login switch or
`X-Dev-User` header. Two ways to be someone else:

**In a browser: admin view-as, then the reader handoff.** Open a private
window per person:

1. `http://localhost:8010/admin/access?lens=simulate`, pick the person, press
   **View a page as them**. The main origin is now read-only as that person
   (banner on top).
2. In the same window, open the artifact's reader link
   (`https://hub.localhost/p/...`). The reader host sends you through the
   sign-in handoff on the main origin, which answers as the viewed-as person,
   so the reader host signs you in as them, read-only, until view-as ends.
3. To switch person, close the private window and start a new one.

The reader-host session view-as produces is read-only, like view-as itself:
reads, live data and a viewer-mode refresh work, while comments, proposals and
a refresh of a shared dashboard answer `403 view_as_read_only`. It expires
with the view-as ticket (30 minutes). Make those writes as yourself (the admin)
or as a guest.

**Anonymous:** a fresh private window opening the reader link directly (no
view-as). A public artifact reads; an instance-only one sends you to sign in,
which in dev mode lands as the admin.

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
the same SSRF guard as agent webhooks). There is no dev bypass, and this kit
does not add one. So `http://host.docker.internal:8765` is refused; the seed
shows that refusal when `DEMO_WEBHOOK_URL` is not set.

To receive real deliveries, put any HTTPS tunnel (for example `cloudflared
tunnel --url http://localhost:8765` or `ngrok http 8765`) in front of the
receiver:

```bash
# terminal 1: the tunnel, note its https URL
# terminal 2: register the webhook (the seed prints the signing secret once)
DEMO_WEBHOOK_URL=https://<your-tunnel-host>/hook .venv/bin/python tests/e2e/publications/demo/seed.py
# terminal 3: the receiver, verifying signatures with that secret
DEMO_WEBHOOK_SECRET='<secret from the seed output>' \
  .venv/bin/python tests/e2e/publications/demo/webhook_receiver.py --port 8765
```

Then read the "Access analytics + webhook" artifact, add a comment, or push a
version: the receiver prints `artifact.changed` with the event kinds and
`signature: valid`. Deliveries run as `artifact-webhook-deliver` worker jobs,
so allow a few seconds.

## Files

| File | Purpose |
|---|---|
| `seed.py` | creates everything above; prints the summary table |
| `simulate.py` | changes the demo data; `requery` publishes a changed query set |
| `webhook_receiver.py` | prints and verifies webhook deliveries |
| `demo_common.py` | HTTP + `docker compose exec` helpers, the in-container data writer |
| `pages.py` | the artifact pages (demo-note box, inline SVG charts, `Agnes.data` / `Agnes.refresh`) |
| `LIFE_SITUATIONS.md` | the walkthrough, also published as an artifact |
