# Publications E2E harness

Browser + API end-to-end tests for the [Publications](../../../docs/publications.md)
feature, driving a real, self-contained stack: Postgres app-state (this
feature is PG-only), a [SeaweedFS](https://github.com/seaweedfs/seaweedfs)
S3 gateway standing in for the production GCS/AWS bucket (MinIO is excluded
for licence reasons — see `docs/publications.md` → *Enabling*), and the
Agnes app itself with `publications.enabled=true` and
`publications.host=hub.localhost`.

## Why a dedicated compose file

Every other E2E suite under `tests/e2e/` reuses `docker-compose.e2e.yml`,
which boots on the DuckDB app-state backend. Publications is Postgres-only
(A3 ratchet) and needs a second, dedicated hostname reachable from the same
process as the main origin — different enough infrastructure that sharing
the chat stack would mean threading Postgres and a bucket through a compose
file built for neither, so this directory gets its own:

- `docker-compose.yml` — Postgres, SeaweedFS (+ a one-shot bucket-creation
  init step), an `alembic upgrade head` migration step, the app, and a
  `caddy` TLS terminator.
- `instance.yaml` — the handful of top-level fields `config/loader.py`
  expects; every Publications-specific setting rides environment variables
  instead (`AGNES_PUBLICATIONS_*` in the compose file), matching how a real
  deployment configures the feature.
- `seaweedfs-s3-config.json` — one fixed access/secret key pair for the S3
  gateway, so the app's HMAC-shaped credentials resolve exactly the way a
  GCS S3-interop key pair would in production.
- `Caddyfile` — `tls internal` (Caddy-managed, self-signed) termination for
  `hub.localhost` on port 443 ONLY. The instance handoff redirects the
  browser to a hardcoded `https://<host>/_handoff` with no port (the same
  shape `reader_urls()` builds for production, where the reader host really
  is served on 443 behind TLS) — without a real listener there,
  `test_instance_handoff_round_trip` cannot follow that redirect. Every
  other test in the suite talks to the app directly over plain HTTP and
  does not need this. Requires port 443 free on the host; comment the
  `caddy` service out (and accept that one test skipping/failing) if it
  isn't.

## `hub.localhost`

`*.localhost` resolves to the loopback address by OS/browser convention
(RFC 6761 §6.3), so `http://localhost:<port>` (main origin) and
`http://hub.localhost:<port>` (reader host) reach the **same** container on
the **same** port, distinguished only by the `Host` header — the exact
two-hosts-one-process shape production runs. This works out of the box on a
modern macOS or Linux resolver and in Chromium. If your host's resolver
doesn't do this (some corporate DNS setups override it), add:

```
127.0.0.1 hub.localhost
```

to `/etc/hosts`. The suite checks resolution up front and skips with that
exact instruction if it fails, rather than hanging on an unreachable host.

## Running it

```bash
export AGNES_E2E_PUBLICATIONS=1

# 1. bring up the stack (builds the app image — first run is slow, later
#    runs reuse the layer cache)
docker compose -f tests/e2e/publications/docker-compose.yml up -d --build

# 2. run the suite
.venv/bin/python -m pytest tests/e2e/publications -q

# 3. tear down (also drops the Postgres + SeaweedFS volumes)
docker compose -f tests/e2e/publications/docker-compose.yml down -v
```

The test module's `publications_e2e` fixture does steps 1 and 3 itself
(session-scoped) when you just run pytest directly with
`AGNES_E2E_PUBLICATIONS=1` set — the manual `up`/`down` above is for
debugging a stack interactively between runs.

Needs, on top of `AGNES_E2E_PUBLICATIONS=1`:

- Docker with Compose v2 (`docker compose version` must succeed).
- Playwright + a Chromium binary for the browser-driven tests:
  `pip install -e ".[dev]"` then `playwright install chromium --with-deps`.
  Missing either skips only the browser tests, not the fixture.
- `httpx` (already a project dependency) for the API-only steps.
- Port 443 free on the host, for the `caddy` service (see above).

Override the published port with `AGNES_E2E_PUBLICATIONS_PORT` (default
`8010`) if it collides with something else already bound on your host.

## What the suite covers

Per spec §20/§21 (`docs/superpowers/specs/2026-09-15-publications-design.md`):

1. **Publish Markdown via the API, open on the host** — `POST
   /api/publications` with `markdown`, then load the reader URL in a real
   browser and assert the §8.1 response header set (`Content-Security-
   Policy: sandbox …`, `X-Robots-Tag: noindex, nofollow`, `Cache-Control:
   private, no-store`).
2. **Cross-publication isolation** — two publications on the same host;
   `window.origin` reports the opaque `"null"` for both, and `localStorage`
   is denied outright (`SecurityError`) rather than merely partitioned per
   origin — proof the `sandbox` CSP directive (without `allow-same-origin`)
   is doing its job even though both documents share a `Host` header and a
   cookie jar.
3. **Service worker registration fails** — `worker-src 'none'` rejects
   `navigator.serviceWorker.register(...)`.
4. **Comments, and a forged selection rejected** — a passage comment on a
   real quote from the version (`201`), then a quote that does not occur in
   the document at all (`422 anchor_not_found`) — the server-side anchor
   re-verification spec §8.4 describes as the defence against a malicious
   author script — then a document comment marked addressed in the next
   version. A companion test proves the retired proposal, invitation and
   guest routes answer 404/405 and that an anonymous public-link reader
   cannot comment.
5. **Instance handoff round trip** — an `instance`-visibility publication
   loaded on the reader host with no prior session anywhere: the redirect
   chain through `/publications/handoff` on the main origin and back to
   `/_handoff` on the reader host lands on the clean URL with a host-only
   `pub_session` cookie minted and the one-time `pub_hs` nonce cookie
   cleared.

## Known limitations

- Runs Chromium only, matching the rest of the `tests/e2e/` suites.
- The stack always starts from an empty Postgres + bucket; tests create
  their own publications rather than relying on shared fixtures, so they
  can run in any order and in parallel workers that each get their own
  compose project (set `COMPOSE_PROJECT_NAME` per worker if you do this).
