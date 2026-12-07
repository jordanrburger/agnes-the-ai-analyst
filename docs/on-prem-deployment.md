# On-premise deployment runbook

Bringing up an Agnes instance on infrastructure you own — your own VM, your own
hypervisor, or a VM in a cloud Agnes has no Terraform module for — with **no
dependency on any Agnes-operator cloud account**.

This runbook is the ordered, opinionated path. [`DEPLOYMENT.md`](DEPLOYMENT.md)
§2 is the reference for the same compose stack; where the two overlap, that
document is authoritative on syntax and this one on sequence and on the traps
that only show up off the managed path. [`ONBOARDING.md`](ONBOARDING.md) is
**not** applicable — it is a GCP-project bootstrap end to end.

**Verification status.** Phases 1 through 3 and checks 1, 3, 4, 5, 7, 8 and 11
of [Phase 8](#phase-8--verify-before-you-hand-it-over) were run end to end
against a live stack on this document's revision: the six-file chain validates,
the stack reaches healthy, Postgres is bind-mounted to the persistent path, both
marketplace channels serve, and the permission and provider behaviours quoted
below are measured rather than inferred.

**Phase 4 was not exercised**, and it describes the rotation script's behaviour
*after* the fix that makes it derive its compose chain from the shared resolver
instead of a hardcoded list. On an instance whose `agnes-tls-rotate.sh` predates
that fix, do **not** run the rotator before Caddy is up: it would recreate `app`
from a chain with both Postgres overlays missing and continue app-state in
DuckDB. Check the script for a `RESOLVER=` assignment before following Phase 4
as written; if it is absent, bring Caddy up against hand-seeded certificates
first. Phase 9 (chat, data sources) was not exercised either. The Artifacts section of Phase 9 was written against the code and the
design records, not run end to end on a live stack, and its SeaweedFS overlay
is adapted from the project's end-to-end test stack.

**Target posture.** One host, app-state on the bundled Postgres side-car,
analytics on DuckDB, TLS from your own CA, sign-in against your own Microsoft
Entra tenant (or local passwords), skills from your own git. Note there is no
LDAP or SAML provider — the directory options are Entra, Okta or another OpenID
Connect issuer (the runtime-configured `sso` provider, [`auth-sso-okta.md`](auth-sso-okta.md)),
a Keboola stack, Google Workspace, local passwords and SMTP magic links; plan
your firewall rules against that list, not against "SSO" in the abstract. Chat and data sources are
deliberately deferred to [Phase 9](#phase-9--what-to-add-later) — each carries
its own external dependency and neither is needed to serve skills.

---

## Phase 0 — Decide five things first

Each of these changes what you do later; none is comfortable to revisit. If you will turn on Artifacts later, also settle its **reader hostname** now (see the note under the table).

| Decision | Options | Notes |
|---|---|---|
| **Hostname** | a name your users' browsers resolve | Needed before TLS. Changing it later needs `DOMAIN_ALIAS` and a migration window (`Caddyfile`, the legacy-domain site block). |
| **TLS terminator** | bundled Caddy, or your own (nginx / load balancer / ingress) | The app speaks plain HTTP on `:8000` and is indifferent — `config/.env.template:222-225` names "Caddy, Cloudflare Tunnel, nginx, GCP LB, etc." Caddy is one container and gets you the internal-CA rotation script; your own terminator means you own cert rotation. |
| **Certificate source** | internal CA (recommended), public ACME, self-signed | Internal CA is the **default** regime — leave `CADDY_TLS` unset. ACME needs public DNS plus ports 80 and 443 reachable from the internet. |
| **Identity** | `microsoft` (your own Entra tenant), `sso` (Entra, Okta or another OIDC issuer, configured at runtime), `password`, `email` | For a self-hosted instance on Entra **you are the operator**, so the env-configured `microsoft` provider is the right one; the runtime-configured `sso` provider exists for the inverse case, where someone else hosts the instance and your tenant is external ([`auth-microsoft-oauth.md`](auth-microsoft-oauth.md):19-23) — and it is the only door for Okta ([`auth-sso-okta.md`](auth-sso-okta.md)), needing no environment variable and no restart. `password` needs no configuration at all and is the safe rescue door. |
| **Container registry** | pull upstream, or mirror into your own | `AGNES_IMAGE_REPO`, `AGNES_CADDY_IMAGE` and `AGNES_POSTGRES_IMAGE` all take overrides. Mirror if your hosts have no egress, or if you want a pin nobody upstream can move. The upstream image at `ghcr.io/keboola/agnes-the-ai-analyst` is being made private: pulling it will need `docker login ghcr.io` with a GitHub account that can read the package (a token with `read:packages`), or your own mirror named in `AGNES_IMAGE_REPO`. |

**Artifacts reader hostname, if you will ever use Artifacts.** Artifacts are
served on a second hostname of their own (for example
`hub.agnes.example.internal`). Decide it now and put `AGNES_ARTIFACTS_HOST=<that
name>` in `.env` in Phase 2, before the first certificate is requested in
Phase 4: the rotator then puts both names in the first CSR. Decide it later and
the certificate you already hold lacks the reader host, so you make a second
round trip to your CA (see [Artifacts](#artifacts), *DNS and TLS for the reader
host*). Setting the variable early is safe: see the same section for what
Caddy does until a certificate covering the name is loaded.

**Two things to settle outside this runbook, before you start:** licence terms
for your organisation, and how you obtain the source and the image. Neither is
a technical step and both gate everything below.

---

## Phase 1 — Host preparation

Sizing floor is 2 vCPU / 2 GB RAM / 30 GB SSD for the app alone
([`DEPLOYMENT.md`](DEPLOYMENT.md):260-266). Add headroom for Postgres, and see
[Phase 9](#phase-9--what-to-add-later) before sizing for chat — chat sandboxes
run on this same host and compete with the gateway for its resources.

1. Ubuntu 24.04, or any Linux with Docker Engine plus the Compose plugin.
2. Mount the persistent volume at `/data`. Everything that must survive a host
   rebuild lives under it.
3. **Create the data directories with the right owners — two different uids,
   and the difference matters.** The app image runs as uid:gid `999:999`
   (`Dockerfile`); the Postgres image runs as uid 70. A freshly attached volume
   is root-owned, so without this the app cannot write `system.duckdb` and every
   authenticated request 500s, or the container crashloops on the `uploads`
   mkdir.

   ```bash
   mkdir -p /data/state /data/analytics /data/extracts /data/uploads /data/postgres

   # App-owned: everything EXCEPT the postgres data dirs.
   find /data -mindepth 1 -maxdepth 1 \
       ! -name postgres ! -name dispatcher-postgres \
       -exec chown -R 999:999 {} +
   chown 999:999 /data

   # Postgres-owned, kept separate.
   chown -R 70:70 /data/postgres
   ```

   > **Verified on a live stack.** Skipping this step and starting the stack
   > against a root-owned `/data` fails exactly here:
   > `PermissionError: [Errno 13] Permission denied: '/data/uploads'` from
   > `uploads_dir.mkdir()` in `app/main.py`, at import time — so `app` never
   > becomes healthy, and `scheduler` never starts at all because it waits on
   > `app`. `postgres`, `migrate` and `data-migrate` all come up fine, which is
   > what makes this confusing: the database is healthy and the schema is
   > migrated, and only the application is dead. Applying the block above and
   > re-running `docker compose up -d` brought the stack to healthy in 4
   > seconds.

   > **Never `chown -R 999:999 /data` as one blanket command.** A blanket
   > recursive chown over a host-mounted `/data/postgres` bricked a live
   > side-car database in production — Postgres then fails with
   > `could not open file global/pg_filenode.map: Permission denied`. The
   > `find … ! -name postgres` form above is what the reference provisioning
   > uses, and it is idempotent, so it is also the repair for a disk already
   > damaged by a blanket chown
   > ([`startup-script.sh.tpl`](../infra/modules/customer-instance/startup-script.sh.tpl):337-363).
4. **Close `:8000` at the firewall before you bring anything up.** The base
   compose publishes `app` on `8000` on all interfaces, and TLS only arrives in
   [Phase 4](#phase-4--tls-from-your-own-ca) — so between Phase 3 and Phase 4
   the app is reachable in the clear unless your firewall says otherwise. The
   `docker-compose.tls.yml` overlay resets that published port, but that is a
   Phase 4 change; the firewall is what protects you in the meantime. Note also
   that the `caddy` service publishes **both `80` and `443`**, not just `443`.

   If you terminate TLS yourself instead of using Caddy, two things are on you:
   your proxy must **overwrite** `X-Forwarded-For` with the real peer rather than
   appending to a client-supplied value — otherwise a caller can rotate the
   per-IP buckets the auth rate limiter uses — and `AGNES_TRUSTED_PROXY_HOPS`
   must equal the number of proxies you actually run. The bundled `Caddyfile`
   overwrites XFF for exactly this reason.

### Getting the host files onto the box

The stack needs a handful of files next to your `.env`: the compose overlays,
`Caddyfile`, and `static/maintenance.html` (Caddy bind-mounts the last two).
Two ways to get them, and the second is the better one.

**Recommended — extract them from the image.** Every release image carries them
at `/opt/agnes-host/`, which means you need registry access and nothing else —
no source tree on the host, and the host files are pinned to the same tag as
the application:

Once the upstream image is private, run `docker login ghcr.io` first (a
GitHub username and a token with `read:packages`), or pull from your own
mirror instead.

```bash
mkdir -p /opt/agnes && cd /opt/agnes
docker pull ghcr.io/keboola/agnes-the-ai-analyst:stable       # or your mirror
CID=$(docker create ghcr.io/keboola/agnes-the-ai-analyst:stable)
docker cp "$CID:/opt/agnes-host/." /opt/agnes/
docker rm "$CID"
ls docker-compose.postgres.yml Caddyfile static/maintenance.html
```

That directory carries all six compose files this runbook uses, the `Caddyfile`,
the maintenance page, `scripts/ops/agnes-compose-file.sh`, and the TLS-rotation
and auto-upgrade scripts from [Phase 4](#phase-4--tls-from-your-own-ca) and
[Phase 9](#upgrades). This is the same mechanism the managed path uses, and for
the same reason: it keeps a running instance's only external dependency the
container registry, and it stops host config drifting away from the image it is
meant to run against.

**Alternative — clone the source.** `git clone <repo> /opt/agnes` also works and
is what [`DEPLOYMENT.md`](DEPLOYMENT.md):270-274 shows. It needs repository
access on the host and leaves you to keep the checkout in step with the image
tag yourself.

Either way, the one-shot `migrate` and `data-migrate` services and the
source-less services all resolve to a pulled image rather than a local build —
`docker-compose.prod.yml` exists precisely so a host with no `Dockerfile`
doesn't try to build one and abort the whole stack.

**Two things the host bundle does not contain**, so plan for them if you take the
extract route:

- **`config/instance.yaml`.** The bundle has no `config/` tree. Create
  `/opt/agnes/config/instance.yaml` yourself for the static sections this runbook
  edits (`auth`, `security`). Copying `config/instance.yaml.example` from the
  matching release is the cleanest start; if you have no checkout, read it out of
  the image the same way you extracted the bundle. A missing file is not fatal —
  the app logs an error and boots on built-in defaults — but then your `auth`
  narrowing does not exist.
- **The chat sandbox build context** ([Phase 9](#chat)). Do not expect
  `app/initial_workspace_default/docker-sandbox` on a source-less host; use
  `scripts/ops/agnes-chat-sandbox-image.sh`, which extracts the context from the
  image and builds it for ordinary releases, or verifies and loads the archived
  sandbox for an opt-in [bundled release](cloud-chat.md#bundled-native-runtime-releases).

---

## Phase 2 — Secrets and `.env`

Everything the stack needs converges on one file, `/opt/agnes/.env`, mode
`0600`. That is also the seam the managed path uses: its startup script fetches
from a secret manager and writes this same file, so anything you can put in a
secret store you can equally put here.

Generate the secrets **in the heredoc**, not as comments beside empty keys — an
empty `JWT_SECRET_KEY` is a hard production boot refusal, an empty
`POSTGRES_PASSWORD` makes compose fail outright, and an empty
`SCHEDULER_API_TOKEN` fails silently much later (the sidecar calls the API
unauthenticated and its jobs stop working). `umask 077` first so the file is
never briefly world-readable between creation and `chmod`.

```bash
umask 077
cat > /opt/agnes/.env <<EOF
# ── Required ─────────────────────────────────────────────────────────
JWT_SECRET_KEY=$(openssl rand -hex 32)
SESSION_SECRET=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -hex 16)
DATA_DIR=/data

# ── Compose chain — the FULL production chain, see the warning below ──
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml:docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml

# ── Image pins — set all three if you mirror ─────────────────────────
AGNES_IMAGE_REPO=ghcr.io/keboola/agnes-the-ai-analyst
AGNES_TAG=stable
# AGNES_CADDY_IMAGE=caddy:2-alpine@sha256:...
# AGNES_POSTGRES_IMAGE=postgres:16-alpine@sha256:...

# ── Identity of this instance on the network ─────────────────────────
DOMAIN=agnes.example.internal
SERVER_URL=https://agnes.example.internal
AGNES_TRUSTED_PROXY_HOPS=1

# ── First admin — email and password are one atomic pair ─────────────
SEED_ADMIN_EMAIL=REPLACE_ME@example.com
SEED_ADMIN_PASSWORD=$(openssl rand -base64 18)

# ── Secrets at rest ──────────────────────────────────────────────────
AGNES_VAULT_KEY=$(openssl rand -base64 32 | tr '+/' '-_')

# ── Scheduler sidecar ────────────────────────────────────────────────
SCHEDULER_API_TOKEN=$(openssl rand -hex 32)

# ── No external data source ──────────────────────────────────────────
DATA_SOURCE=local

LOG_LEVEL=info
EOF
chmod 600 /opt/agnes/.env

# Replace the seed admin address, then prove nothing required is empty.
grep -E '^(JWT_SECRET_KEY|SESSION_SECRET|POSTGRES_PASSWORD|AGNES_VAULT_KEY|SCHEDULER_API_TOKEN|SEED_ADMIN_EMAIL|SEED_ADMIN_PASSWORD)=.+' \
    /opt/agnes/.env | wc -l    # must print 7
```

> ### No inline comments in `.env` — the two parsers disagree
>
> Docker Compose strips a trailing `# …` from a value; the host ops scripts read
> the same file with a much simpler `grep | sed` that strips only the `KEY=`
> prefix and surrounding quotes
> ([`scripts/ops/agnes-tls-rotate.sh`](../scripts/ops/agnes-tls-rotate.sh):46-49).
> Both were verified: compose resolves `AGNES_TAG=stable   # note` to `stable`,
> while the script's parser returns `   # note` verbatim.
>
> So a line like `TLS_PRIVKEY_URL=    # empty means generate locally` reads as
> *empty* to the application and as *a URL whose value is that comment* to the
> rotation script — which then tries to fetch a key from it on every timer tick
> and reports a misleading cached-key fallback. The snippets in this runbook
> therefore carry no inline comments; keep it that way, and put explanations on
> their own `#` line or leave them out of the file entirely.

**Set `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD` together or not at all.**
Seeding the email alone creates a human Admin with no password — and that
account's existence simultaneously closes the unauthenticated
`POST /auth/bootstrap` window, so you end up with an admin nobody can log in as
and no unauthenticated way back in. Your recovery is then
`AGNES_BOOTSTRAP_TOKEN` or break-glass.

### Seed the writable state overlay — the resolver reads it, not your `.env`

One file, and leaving it out costs you the Postgres backend the moment anything
consults the shared resolver:

```bash
install -d -o 999 -g 999 /data/state
cat > /data/state/instance.yaml <<'EOF'
database:
  backend: side_car
EOF
chown 999:999 /data/state/instance.yaml
```

> **Why this is not optional, and why `COMPOSE_FILE` alone does not cover it.**
> `docker compose` reads your `.env`, so Phase 3 works from `COMPOSE_FILE` and
> nothing else. But `scripts/ops/agnes-compose-file.sh` — which the TLS rotation
> script and every module-managed lifecycle job use — decides the app-state
> backend by reading `backend:` out of `${STATE_DIR}/instance.yaml`, *not* out of
> your static `config/instance.yaml` and not out of `COMPOSE_FILE`
> ([`agnes-compose-file.sh`](../scripts/ops/agnes-compose-file.sh):253-279).
>
> With that file absent it resolves a DuckDB chain, and its reconciliation then
> **discards** the Postgres overlays your `.env` carries, because they are
> resolver-managed overlays the authoritative state no longer wants (:328-344,
> `AGNES_MANAGED_OVERLAYS` at :295-298). Measured with an absent overlay and this
> runbook's own five-file candidate:
>
> ```
> resolved   : docker-compose.yml:docker-compose.prod.yml:docker-compose.host-mount.yml
> candidate  : …:docker-compose.postgres.yml:…:docker-compose.postgres-host-mount.yml:…
> reconciled : docker-compose.yml:docker-compose.prod.yml:docker-compose.host-mount.yml
> ```
>
> So the first rotator run in [Phase 4](#phase-4--tls-from-your-own-ca) would
> recreate `app` with no `DATABASE_URL` and no `postgres` service, continuing
> app-state in DuckDB while your existing rows stay in Postgres. The Terraform
> module seeds exactly this file for exactly this reason
> ([`startup-script.sh.tpl`](../infra/modules/customer-instance/startup-script.sh.tpl):390-392);
> on this path you seed it.
>
> The value is `side_car` and nothing else: the transient
> `side_car_in_progress` is deliberately excluded, so do not invent it here.

> ### The `COMPOSE_FILE` chain must be the full production chain
>
> This is the single most consequential line in the file. Every later
> `docker compose` invocation — restart, upgrade, `exec` — resolves its overlays
> from `COMPOSE_FILE` when you do not pass `-f` flags. Set it to only
> `docker-compose.yml:docker-compose.postgres.yml` (what
> `config/.env.template` ships, because that template targets local development)
> and your next bare `docker compose up -d` silently reconfigures the stack.
>
> **Measured on a live instance, not inferred.** Under that two-file chain the
> `app` service resolves to `image=<none>, build=YES` — there is no image key at
> all, so compose *must* build, which on a source-less host aborts the stack
> outright. And both data paths become Docker-managed named volumes on the boot
> disk instead of your persistent disk: `data -> /data` and
> `postgres_data -> /var/lib/postgresql/data`, in place of the `/data` and
> `/data/postgres` binds. Nothing warns you.
>
> The chain above matches the order the reference resolver builds
> (`base:prod:postgres:host-mount:postgres-host-mount`, then `tls` —
> [`scripts/ops/agnes-compose-file.sh`](../scripts/ops/agnes-compose-file.sh)).
> Order is significant: `postgres-host-mount` must load after **both**
> `postgres` and `host-mount`, so it is always last. After
> [Phase 4](#phase-4--tls-from-your-own-ca) append `:docker-compose.tls.yml`
> and set `COMPOSE_PROFILES=tls`.

**`AGNES_VAULT_KEY` deserves a line of its own.** It encrypts every
admin-stored secret — data-source credentials, MCP source secrets, Slack tokens,
**and marketplace git PATs** — at rest. Without it those admin endpoints refuse
writes with `409 vault_key_not_configured`. It is **not** a boot gate, so an
instance without it comes up healthy and then cannot connect anything. Generate
it now, keep it stable, and put it in your escrow: losing it makes every
previously stored secret permanently undecryptable.

With a valid key, overlay-style tokens (marketplace PATs, the
initial-workspace PAT, the chat model key) are Fernet-encrypted into the
`system_secrets` table. `${DATA_DIR}/state/.env_overlay` is the **keyless
legacy fallback** used only when the key is deliberately unset — not the normal
storage path, and note that a key which is *set but malformed* refuses the write
rather than silently downgrading to that plaintext file
([`app/secrets.py`](../app/secrets.py):61-133).

`SESSION_SECRET` is worth pinning explicitly, as above, but it is not a hard
boot gate in this single-process posture: if unset it is generated into the
state directory. Pin it so it survives a state-dir reset and so a future
multi-process split does not surprise you.

**On sizing Postgres.** On a Terraform-built VM the startup script derives
Postgres tuning and container memory ceilings from `/proc/meminfo` and `nproc`.
On a self-provisioned host it does not: the `AGNES_PG_*` variables fall back to
laptop-sized literals ([`DEPLOYMENT.md`](DEPLOYMENT.md):344-352). Set them
explicitly for your hardware, or you are running a production database tuned
for a laptop. One setting is raised for you: in the `document` SharePoint read
model, knowledge search raises `work_mem` to 16 MB for its own statements
(`SET LOCAL`) when the server's value is lower, because the per-document
permission check needs it to stay fast; nothing else is affected, and the
`collection` read model sends no such statement.

---

## Phase 3 — Bring the stack up

`COMPOSE_FILE` from Phase 2 already names the full chain, so every command in
this runbook is a bare `docker compose` — which is the point: there is exactly
one stack definition and no way for a later command to use a narrower one.

```bash
cd /opt/agnes
docker compose up -d
```

> **`docker-compose.postgres-host-mount.yml` is not optional, and omitting it
> fails silently.**
> `docker-compose.postgres-host-mount.yml` is what rebinds `postgres`'s data
> directory and `data-migrate`'s source mount to the host `/data`. Leave it out
> and Postgres persistence reverts to a Docker-managed volume tied to the boot
> disk — the stack comes up, serves traffic, and looks correct right up until
> someone recycles the VM. There is no warning.

What you should now have running:

| Service | Role |
|---|---|
| `app` | FastAPI, plus DuckDB **in-process** for analytics |
| `postgres` | `postgres:16-alpine`, app-state |
| `scheduler` | periodic HTTP calls into the app — data-sync triggers, health polls, due-script runs, and the nightly marketplace sync. The marketplace job is the one this posture depends on; the others are harmless no-ops with no data source and no scripts registered. |

Plus two one-shots that run and exit: `migrate` (`python -m app.db_migrate`) and
`data-migrate` (DuckDB→Postgres, a no-op on a fresh install).

**DuckDB is not a container.** It is a library inside the `app` process —
`{DATA_DIR}/analytics/server.duckdb` plus the `extracts/*/extract.duckdb` files
the orchestrator attaches into it. Postgres holds app-state; DuckDB holds
analytics; the two coexist by design, on every install. `config/.env.template`
puts it plainly: *"Analytics is always DuckDB either way."*

**If `app` refuses to start with a schema error**, read the message first: the
image never serves on a schema it cannot trust. `AGNES_PG_AUTO_MIGRATE=0` stops the
app migrating at boot, for a pipeline that runs `python -m app.db_migrate` itself; it
then refuses a database behind or ahead of the image, and a database whose
renumbered-revision repair has not passed its schema check. Steps for each message
are in [`docs/migrations.md`](migrations.md), under *When the boot refuses after a
repair*. `AGNES_SKIP_PG_REVISION_CHECK=1` boots past every one of these checks, for
an emergency only: the schema may be missing what the message named, so remove it
as soon as the database is fixed.

Confirm before continuing:

```bash
docker compose ps -a        # -a, or the exited one-shots are invisible:
                            # app/postgres/scheduler running, migrate + data-migrate exited 0
curl -sf http://localhost:8000/api/health
docker compose logs app | grep -iE "refus|error|WARN"
```

---

## Phase 4 — TLS from your own CA

Leave `CADDY_TLS` **unset**. That is the default regime and it means "serve the
cert files at `/data/state/certs/`", which is exactly the internal-CA case.

The rotation script does the whole bring-up: it creates the key and CSR, writes
a 30-day self-signed certificate so there is something to serve, and then brings
the `tls` profile up itself — using the compose chain from the shared resolver,
so your Postgres overlays come along. You do not pre-start Caddy; Caddy would
crash against an empty certificate directory anyway.

```bash
cat >> /opt/agnes/.env <<'EOF'
TLS_FULLCHAIN_URL=https://pki.example.internal/agnes/fullchain.pem
TLS_PRIVKEY_URL=
TLS_CSR_SUBJECT=/C=../O=Example/CN=agnes.example.internal
EOF

# Append :docker-compose.tls.yml to the COMPOSE_FILE line in .env and add
# COMPOSE_PROFILES=tls. The rotator reads COMPOSE_FILE as its reconcile
# candidate, so this is not optional bookkeeping.
# Profiles live in COMPOSE_PROFILES here because every command below is
# bare. A --profile flag REPLACES the variable instead of adding to it,
# so never mix the two — see the table in Phase 9.

# If you chose an Artifacts reader host in Phase 0, add
# AGNES_ARTIFACTS_HOST=<that name> to .env now, so the first CSR carries it.

# Install the rotator and its fetcher from the host bundle. Re-run this same
# line after every upgrade — nothing refreshes /usr/local/bin on its own.
install -m 0755 /opt/agnes/agnes-tls-rotate.sh /opt/agnes/tls-fetch.sh /usr/local/bin/

# Run it once — but ONLY if the resolver agrees this instance is
# Postgres-backed. Both overlays must be present, or the recreate inside the
# rotator drops app-state to DuckDB (see the Phase 2 seed). The rotator is
# invoked from the else branch on purpose: a bare check above a bare command
# would print a warning and then run it anyway when you paste the block.
PG=$( ( . /opt/agnes/scripts/ops/agnes-compose-file.sh
        agnes_resolve_compose_file /opt/agnes /data/state ) \
      | tr ':' '\n' | grep -cE '^docker-compose\.postgres(-host-mount)?\.yml$' || true )
if [ "$PG" -ne 2 ]; then
  echo "STOP: resolver emitted $PG/2 postgres overlays — /data/state/instance.yaml" >&2
  echo "      is missing, or does not say exactly 'backend: side_car'." >&2
else
  /usr/local/bin/agnes-tls-rotate.sh   # no environment needs preparing
fi

# Confirm: both PEMs exist, Caddy is serving, and app-state is still Postgres.
ls -l /data/state/certs/fullchain.pem /data/state/certs/privkey.pem
docker compose ps -a
```

Leaving `TLS_PRIVKEY_URL` empty is what selects on-host key generation; set it to
a supported scheme only if you pre-provision the key out of band for
VM-replace resilience.

> **The resolver has to be on disk for that recreate to happen.**
> `/opt/agnes/scripts/ops/agnes-compose-file.sh` is what tells the rotator
> whether this instance runs the Postgres side-car. Both install routes in
> [Phase 1](#phase-1--host-preparation) put it there. If it is missing, the
> rotator **refuses to recreate** and exits non-zero rather than guessing a
> chain — certificates are still rotated, and an already-running Caddy is still
> reloaded, but the stack is left untouched. That refusal is the fix for an
> earlier defect where it guessed a hardcoded chain with both Postgres overlays
> missing and recreated `app` without `DATABASE_URL`
> ([`scripts/ops/agnes-tls-rotate.sh`](../scripts/ops/agnes-tls-rotate.sh):227-233).
>
> On a role-split (`docker-compose.mtier.yml`) chain the rotator stands down
> entirely and exits 0: TLS is terminated upstream of the base `caddy` service
> there, so there is nothing for it to reload.

**The key never leaves the host.** Submit the CSR to your PKI:

```bash
cat /data/state/certs/cert.csr
```

While you wait, Caddy serves `:443` on the self-signed fallback, so the instance
is usable during the signing round-trip. Once your CA publishes the chain at
`TLS_FULLCHAIN_URL`, the rotate tick swaps it atomically and reloads Caddy with
`SIGUSR1` — no key churn, no downtime, and no reload when the URL content has
not moved.

After the first real certificate lands, re-run check 4 in
[Phase 8](#phase-8--verify-before-you-hand-it-over) — it is the cheapest
confirmation that the recreate used the right compose chain and app-state is
still Postgres.

`TLS_FULLCHAIN_URL` accepts `https://` and `file://` as well as secret-manager
and object-store schemes, so a host with no egress at all can still be fed from
a local path.

**Wire the rotation timer yourself.** On a managed VM the startup script
installs `agnes-tls-rotate.sh` and `scripts/tls-fetch.sh` under
`/usr/local/bin/` and fires them from a systemd timer. On a self-provisioned
host you copy both (step 4 above) and create the timer:
`OnBootSec=10min`, `OnUnitActiveSec=24h`, `Persistent=true`.

> **Do not `source` the `.env` file to give the rotator its variables**, and do
> not put `set -a; . /opt/agnes/.env` in your unit. The rotator reads the
> keys it needs out of that file with its own parser precisely to avoid this: a
> compose `.env` is not a shell script, its free-text values legitimately contain
> backticks, `$`, `>` and quotes, and sourcing it executes them with the
> privileges of whoever ran it — then aborts under `set -e`, silently killing
> daily rotation. The script's own header says exactly this
> ([`scripts/ops/agnes-tls-rotate.sh`](../scripts/ops/agnes-tls-rotate.sh):32-45).
> Run it with no environment prepared; it finds what it needs.

### What your analysts will see

The install prompt on `/home` and `/setup` detects a chain that cannot be
proven publicly trusted and prepends a **"0) Trust the Agnes TLS certificate"**
step with the PEM inlined — no switch to flip. It reads the fullchain at
`AGNES_TLS_FULLCHAIN_PATH` (default `/data/state/certs/fullchain.pem`).

One consequence to plan for: Claude Code's bundled runtime ignores the OS trust
store on the marketplace HTTPS path, so `/plugin marketplace add` against a
private-CA instance can fail with a TLS error even when `git` and `curl` on the
same machine are fine. The documented path is to clone with system `git` and
register the local clone — which is what `agnes onboard` does anyway, so
analysts following the prompt never hit it by hand
([`marketplace.md`](marketplace.md):274-291).

---

## Phase 5 — First admin, then narrow the doors

`SEED_ADMIN_EMAIL` from Phase 2 creates the first admin on every boot,
idempotently, and puts them in the `Admin` and `Everyone` groups. Sign in and
change the seeded password.

**Then remove `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD` from `.env` and
recreate `app`.** The seeding is not a one-time bootstrap — it runs on *every*
boot, so as long as those variables are present, a restart re-promotes that
account into the `Admin` group even if you deliberately demoted it. Keep them
only if you have decided that account is a permanent break-glass principal, and
say so in your own documentation. Verify after removal that the account's roles
are what you expect.

> **On the `agnes admin …` commands in this phase and the next.** They are CLI
> calls against this server's admin API, so they need the CLI installed and
> authenticated — which is [Phase 7](#phase-7--analyst-workstations), later than
> here. Every one of them has a web-UI equivalent that the freshly signed-in
> seed admin can use immediately (`/admin/access`, `/admin/marketplaces`), and
> that is the intended route on a first bring-up. The commands are given because
> they are what you will want once you are automating a second instance. If you
> prefer the CLI now, install it on your own workstation first — nothing later in
> this phase depends on the ordering.

**Then close the bootstrap window.** `POST /auth/bootstrap` is unauthenticated
until a human admin or any password-holding user exists; after that it needs
`X-Bootstrap-Token` to match `AGNES_BOOTSTRAP_TOKEN`. Boot logs a loud warning
for as long as the window is open. Provision the seed admin **before** the URL
is reachable from anywhere you do not control, and check that warning is gone.

### Adding your directory

Three keys, and none of them takes an inline comment (see Phase 2):
`MICROSOFT_TENANT_ID` is the Directory (tenant) ID GUID, or one of the tenant's
verified domains; `MICROSOFT_CLIENT_ID` is the Application (client) ID; and
`MICROSOFT_CLIENT_SECRET` is the secret **value**, not its ID.

```bash
cat >> /opt/agnes/.env <<'EOF'
MICROSOFT_TENANT_ID=
MICROSOFT_CLIENT_ID=
MICROSOFT_CLIENT_SECRET=
EOF
```

Redirect URI to register with your directory:
`https://<your-host>/auth/microsoft/callback`, scopes `openid email profile`.

Single-tenant is **enforced** — the reserved `common` / `organizations` /
`consumers` endpoints are refused and leave the provider unavailable. A tenant
is not an identity boundary on its own, so also pin `auth.allowed_domain`.
Entra group sync is available but off by default. Put the client secret's
expiry in a calendar: an expired secret surfaces only as
`/login?error=microsoft_oauth_failed`.

In `config/instance.yaml`:

```yaml
auth:
  allowed_domain: "example.com"
  providers: [microsoft, password]
```

**Auth configuration does not take effect live — recreate `app` after it.** The
Microsoft provider reads its three variables at import time and registers its
OAuth client once, and the static `config/instance.yaml` is not re-read the way
the writable overlay is. So configure auth **before** your first `up -d`, or
`docker compose up -d --force-recreate app` afterwards and then confirm the
"Continue with Microsoft" button actually renders and the boot log carries no
`microsoft_not_configured`. (If you later want Entra group sync, that needs
`GroupMember.Read.All` with admin consent plus another restart.)

Keep `password` in that list. It is the one provider that needs no
configuration and is always usable, and it is what gets you back in when the
directory integration breaks.

> **Never write `auth.providers: []` into this file expecting it to lock things
> down — it does the opposite.** The admin *API* rejects an explicitly empty
> list, but the runtime parser treats an empty or all-unknown raw YAML/env value
> as **unset**, which means *every configured provider is offered*
> ([`app/auth/provider_registry.py`](../app/auth/provider_registry.py):215-245).
> That is a deliberate fail-open so a bad config cannot lock out all users, and
> it is the right trade — but it means an operator who empties the list to
> disable a provider silently re-enables OAuth self-provisioning for whatever
> credentials are present in the environment. To narrow the offering, list the
> providers you want. To disable one, remove its credentials.

To get back in when sign-in is broken entirely, run break-glass **inside the app
container**, so it targets the same app-state backend the server uses rather
than a stray local DuckDB file:

```bash
docker compose exec app agnes admin break-glass grant-admin someone@example.com --yes
```

`email` magic-link is excluded from the default set. If you want it, list it explicitly and point `SMTP_HOST` at your own relay;
SMTP is the only transport, so an internal Exchange or Postfix works and no
external mail API is involved.

### Provisioning analysts

```bash
agnes admin add-user someone@example.com --name "Someone" --invite
```

With `auth.allowed_domain` set, an address outside it is refused here and an
admin confirms that account on the People page of the web UI.

The invite link is printed either way, so **SMTP is genuinely optional** — you
can hand the link over by whatever channel you already trust. Setup tokens last
7 days.

One constraint that shapes bulk provisioning: `POST /auth/tokens` requires an
interactive session and rejects PATs outright, deliberately, so that a token
cannot mint further tokens. You cannot script analyst PAT creation from a
service credential. The flow is: admin creates users and distributes setup
links, then each analyst runs `agnes auth login` (or
`agnes auth login --password`, which needs no browser at all).

---

## Phase 6 — The skill repository

A fresh instance already serves skills. `seed_builtin_marketplace()` runs on
every boot and seeds a built-in marketplace whose content ships **inside the
wheel** — not a git clone — and grants `agnes-analyst` to `Everyone` and
`agnes-operator` to `Admin`. So you can verify the whole serving path before
introducing any git at all.

### Registering your own git host

Any git host works. The token reaches git through a per-invocation credential
helper reading it from the subprocess environment — never argv, never
`.git/config`. Where it is *stored* depends on your vault key, exactly as in
[Phase 2](#phase-2--secrets-and-env): with a valid `AGNES_VAULT_KEY` it is
Fernet-encrypted into the `system_secrets` table, and the plaintext
`${DATA_DIR}/state/.env_overlay` (mode `0600`, as
`AGNES_MARKETPLACE_<SLUG>_TOKEN`) is only the keyless fallback. Either way the
registry row itself holds no secret — just the variable name.

Two constraints to know before you try:

1. **`https://` only.** The admin API refuses anything else with a 400 on both
   `POST` and `PATCH`. A repository reachable only over ssh needs an https
   endpoint or a local mirror.
2. **The SSRF guard blocks private-network hosts by default**, fail-closed. An
   internal git server on RFC-1918 is refused until you allowlist it:

   ```yaml
   security:
     ssrf_allowed_hosts: ["git.example.internal"]
   ```

   Scope this carefully. It is the *shared* URL validator, so allowlisting a
   host exempts it on **every** SSRF-guarded admin URL field, not just clone
   URLs.

Put the Basic-auth username your host expects in the URL's userinfo — Agnes
strips it before git sees the URL. A *password* in the URL is refused with a
400, because the URL is persisted verbatim into the registry, the audit log and
the admin table.

**Registration is web-UI only, by design** — `/admin/marketplaces`. Because a
registration carries a git token, the CLI deliberately does not expose
register or delete; `agnes admin marketplace` covers `list`, `sync`,
`disable-plugin` and `enable-plugin` against an *already registered* slug. So:
register in the UI, then re-sync from either place.

```bash
agnes admin marketplace sync <slug>
```

Pin to a tag or a full 40-character SHA with `ref` (mutually exclusive with
`branch`) if you want the served content to be reproducible.

### If your git host uses your internal CA

This needs real work, not just a note. The image pins `CURL_CA_BUNDLE` and
`SSL_CERT_FILE` to `/etc/ssl/certs/ca-certificates.crt`, and **no shipped compose
overlay mounts an operator CA into the container** — so an internal HTTPS git
server with a private CA will fail to clone out of the box. Two workable routes:

- **Derived image (cleanest):** `FROM` the release image, `COPY` your CA into
  `/usr/local/share/ca-certificates/`, run `update-ca-certificates`, and point
  `AGNES_IMAGE_REPO`/`AGNES_TAG` at the result.
- **Bind-mount a combined bundle** (public roots plus your CA) read-only over the
  pinned path, and keep it in step with base-image updates.

Either way, verify from inside the container rather than from the host — the host
trusting your CA proves nothing about the app:

```bash
docker compose exec app python -c \
  "import httpx; print(httpx.get('https://git.example.internal/').status_code)"
```

The same applies to `TLS_FULLCHAIN_URL` if it is an `https://` endpoint behind
your own CA: there it is the *host* that must trust it, since the rotation script
runs on the host.

### Who sees what

The served set is `granted ∩ (subscribed ∪ required)`. Grants join
`resource_grants` against `marketplace_plugins`, scoped to the caller's group
memberships — and **`Admin` gets no god-mode here**: admins curate their own
view by granting plugins to a group they belong to.

```bash
agnes admin grant create Engineering marketplace_plugin <slug>/<plugin-name>
```

A grant at `requirement='required'` is always in the stack for that group and
cannot be unsubscribed. Separately, `marketplace_plugins.admin_disabled` gates
*above* RBAC and removes a plugin instance-wide, 404 even for admins.

### Content authored for offline use

Curator metadata lives at `.claude-plugin/marketplace-metadata.json`, every key
optional. One field has an egress consequence: a `cover_photo` or `doc_links[]`
entry given as an `https://` URL is **downloaded by the server once at sync
time** and cached. Ship assets under `.agnes/` in the repository instead and the
sync makes no outbound request at all. `video_url` is fetched by the *analyst's
browser*, so omit it on a disconnected network.

---

## Phase 7 — Analyst workstations

```bash
curl -fsSL https://agnes.example.internal/cli/install.sh | sh
agnes onboard
```

`install.sh` is generated per-instance with **your** server's URL baked in, and
the wheel it fetches is served from your own server (it is built into the
image). `agnes onboard` is idempotent: it runs `init`, smoke-tests the catalog —
where an **empty list is a healthy outcome**, not an error — preflights `git`
and `claude` on `PATH`, bootstraps the marketplace clone, and runs `diagnose`.

### The one external dependency you must solve

The wheel comes from your server. **Its dependencies do not.** `install.sh`
ends in a plain `uv tool install --force "$WHEEL"` or
`python3 -m pip install --user --force-reinstall "$WHEEL"` — no `--no-deps`, no
index pin (on an Intel Mac it only sets `UV_NO_BUILD_PACKAGE=cryptography` and
`PIP_ONLY_BINARY=cryptography`, so `cryptography` comes as a wheel) — so the
workstation resolves `duckdb`, `pyarrow`, `httpx`, `typer`,
`anthropic`, `openai`, `mcp` and the rest from a package index. The same is
true of `agnes self-upgrade`.

On a network with no route to a public index, point the workstations at an
internal mirror via `UV_INDEX_URL` / `PIP_INDEX_URL`, or distribute pre-built
virtualenvs. **This is the hardest external dependency in the whole
deployment** — harder than anything on the server — so settle it before you
onboard the first analyst rather than after.

Separately: Claude Code itself is installed and updated through its own vendor
channel and reaches its own model provider at use time. Agnes only registers a
marketplace into it.

### Fleet-wide instead of per-person

For more than a handful of analysts, deploy Claude Code settings by MDM with
`extraKnownMarketplaces` pointing at `https://<your-host>/marketplace.git`,
plus `enabledPlugins` and `strictKnownMarketplaces`
([`global-distribution.md`](global-distribution.md):45-61). That skips
`agnes onboard` per person entirely.

`agnes global enable` is the other axis — it converges user-scope artifacts so
skills are available in every repository on the machine, not only the anchored
workspace. Worth knowing: transcripts upload **only** from the anchored
workspace; sessions in other repositories are never pushed.

---

## Phase 8 — Verify before you hand it over

Do not skip to "it loads in a browser". Each of these has failed silently in
the field.

| # | Check | Command / where |
|---|---|---|
| 1 | Health endpoint answers | `curl -sf https://<host>/api/health` — it returns more than a status: `vault_key_configured`, `db_schema`, and the `current`/`expected` migration head, which must match |
| 2 | Boot log is clean of refusals | `docker compose logs app \| grep -iE "refus\|DeploymentConfigError\|GUARDRAILS ENABLED BUT"` |
| 3 | Bootstrap window is **closed** | the open-window warning no longer appears in the boot log |
| 4 | App-state really is Postgres | `docker compose exec postgres psql -U agnes -c '\dt'` lists app tables |
| 5 | **Postgres is on the persistent disk, not the boot disk** | `docker inspect` the `postgres` service's mounts and confirm the source is under `/data` |
| 6 | Certificate chain is what you think | `echo \| openssl s_client -connect <host>:443 -servername <host> 2>/dev/null \| openssl x509 -noout -issuer -dates` |
| 7 | Marketplace serves, filtered | `curl -H @<(printf 'Authorization: Bearer %s' "$(cat ~/.agnes/token)") https://<host>/marketplace.zip -o /tmp/m.zip && unzip -l /tmp/m.zip` |
| 8 | Git channel serves | `agnes refresh-marketplace --bootstrap` (it clones and strips the credential from the clone's origin) |
| 9 | A non-admin sees only their grants | repeat 7 as a plain analyst and diff the member list |
| 10 | End-to-end from a clean workstation | `agnes onboard` then `agnes diagnose` reports healthy |
| 11 | Survives a restart | `docker compose down && docker compose up -d`, then re-run 1, 4, 7 |
| 12 | Backups actually restore | restore a Postgres dump plus `/data` into a scratch host and reach `/api/health` |

> **Check 7 on a fresh instance legitimately returns an almost empty archive —
> two files, no plugin directories. That is not a failure.** Verified live: the
> built-in marketplace seeds its grants at the *available* tier, and the served
> set is `granted ∩ (subscribed ∪ required)`, so nothing appears until someone
> subscribes or a grant is marked required. What check 7 proves at this stage is
> that the channel authenticates and serves (HTTP 200 with a deterministic
> archive; unauthenticated is a clean `401`, not a login redirect). Test content
> filtering only after you have granted and subscribed something.

Check 5 is the one that matters most, because a wrong answer stays invisible
until the host is rebuilt. Check 12 is the one everyone defers; the managed path
ships a restore canary precisely because untested backups are not backups — and
note that `/api/health` proves connectivity and the migration head, not that
your rows came back, so a restore test must assert on actual users and grants.

**Never put a token in a command's arguments or in a git URL.** Argv is visible
in the host process list; a credential in a remote URL also lands in shell
history and in `.git/config`. The checks above read the token from a file or let
the CLI's own credential helper handle it, which is the same rule the server-side
code follows for marketplace PATs.

---

## Phase 9 — What to add later

### Upgrades

Choose the immutable application release and check its schema requirements
before stopping the serving stack. Back up Postgres and rehearse pending DDL on
a restored copy; [Copilot upgrade and rollback](migrations.md#copilot-upgrade-and-rollback)
applies even when its rollout is off. Extract the candidate's host bundle and
prepare its matching sandbox before application adoption, using the private-base
credentials described under [Chat](#chat).

Automatic upgrades resolve the chat provider from the `AGNES_CHAT_PROVIDER`
deployment pin first, then the writable `${STATE_DIR}/instance.yaml`. When
neither specifies a provider, the updater treats the host as one without chat
and skips the docker sandbox preparation, although the application itself
reads a missing provider as `docker`. A host that serves chat must therefore
pin `docker` in one of the two. YAML is read in the selected application image
with a read-only state mount; host Python needs no PyYAML and the serving API
need not be healthy. An unreadable or invalid configuration, an unsupported
provider (including the removed `kai-agent`), or an unavailable parser runtime
holds the running release and sends the configured upgrade alert with a
corrective action.

When an older standard installed updater receives this host bundle through the
shared compose resolver, it first installs the current driver and ends that
tick. This includes an updater from a release that still accepted `kai-agent`
whenever it resolved that provider, so a host still pinned to `kai-agent` is
refused by the current driver before its serving release is replaced. The serving release, database schema and applied-configuration markers
remain unchanged. The next allowed scheduled tick runs the current driver and
prepares the matching sandbox and sidecar before migration. A failed driver
installation holds the upgrade for a later retry. No manual restart or extra
configuration switch is needed for this transition.

With the Postgres compose overlays from Phase 2, pull the candidate and run its
one-shot migration while the previous application still serves:

```bash
cd /opt/agnes
docker compose pull
docker compose up -d --no-deps --wait apps-runner
docker compose run --rm --no-deps -T migrate
docker compose up -d
```

Run the sidecar step only when Docker chat or data apps use it, with `apps`
added to the existing `COMPOSE_PROFILES` list as described under [Chat](#chat). For Docker chat, verify the
candidate application can read `/sandboxes/probe` with integer
`container_identity_protocol: 1` before migrating or replacing the gateway. A
sidecar override must be upgraded too. A failed sandbox preparation, capability
check or migration stops adoption; retain the serving image and investigate.
The migration targets the real instance database and cannot be undone by merely
restoring an image tag.

The managed path runs this from a cron tick every five minutes and refreshes
its bind-mounted host artifacts — compose overlays, `Caddyfile`, the ops
scripts — by extracting `/opt/agnes-host/` **out of the pinned image**, not by
fetching from a branch. That is deliberate: it means a running instance's only
external dependency is the container registry, and it keeps working for private
forks and egress-restricted hosts. Reuse the same idea, or accept that your
host files and your image can drift apart.

> **Re-extract the host bundle, and re-install the scripts you copied out of
> it.** `docker compose pull` moves the image; it does not touch `/opt/agnes/`.
> So repeat the Phase 1 extract on every upgrade, and then repeat the one Phase 4
> line that copies scripts into `/usr/local/bin/`:
>
> ```bash
> install -m 0755 /opt/agnes/agnes-tls-rotate.sh /opt/agnes/tls-fetch.sh /usr/local/bin/
> ```
>
> This is easy to miss because the two locations age differently. A re-extract
> refreshes `/opt/agnes/agnes-tls-rotate.sh`, but your systemd timer runs the
> copy at `/usr/local/bin/`, and on this path nothing updates that for you.
>
> A managed VM does get it: its upgrade tick self-updates both itself and the
> rotator out of the pinned image
> ([`agnes-auto-upgrade.sh`](../scripts/ops/agnes-auto-upgrade.sh):467-505).
> **An on-prem host has no tick at all**, so you are the delivery mechanism — a
> fix to the rotation script reaches your host only when you re-run that line.
> Note also that the rotator is deliberately outside the config set the tick
> hashes (:275-280), so a host-script change never triggers a container
> recreate; that is why re-running the install is a separate step from
> `docker compose up -d` rather than a consequence of it.

For reproducibility pin a **digest**, not a tag. Channel tags move by design, so
"pinning `stable`" reproduces nothing. The app image reference is assembled as
`${AGNES_IMAGE_REPO}:${AGNES_TAG}`, so the digest goes in the tag half — Docker's
reference grammar accepts `repo:tag@sha256:…`:

```
AGNES_IMAGE_REPO=<your-registry>/agnes
AGNES_TAG=stable@sha256:<64-hex-digest>
```

Verified against `docker compose config`: that resolves to
`<your-registry>/agnes:stable@sha256:…`, a valid pullable reference.
`AGNES_CADDY_IMAGE` and `AGNES_POSTGRES_IMAGE` are whole references instead, so
for those a bare `image@sha256:…` goes straight in. Note too that upstream
rollback tooling re-points tags in the upstream registry only, so a mirrored
registry needs its own rollback path.

### Artifacts

Artifacts publish self-contained HTML or Markdown at a stable link on a second
hostname ([`artifacts.md`](artifacts.md)). **They do not need Google Cloud.**
The Terraform module's bucket and HMAC key are one way to provide a store on
GCP; the application itself reaches a store through one interface with three
backends (`artifacts.object_store.backend`: `s3`, `local`, `gcs`), and off
Google Cloud you use `s3` or `local`. Artifacts are off by default.

**Requirements.**

- Postgres app-state. The side-car from [Phase 2](#phase-2--secrets-and-env)
  is enough; Artifacts refuse to start on a DuckDB app-state backend.
- A second hostname for the reader (for example `hub.agnes.example.internal`).
  It must be its own name, never the main host.
- A blob store, chosen below.
- Only for the automatic security check on "each reader sees their own" live
  data: a model API (see Appendix A). Without one, an admin approves each such
  version by hand.

#### Choose a store

| Store | Use it when | You run | Downloads |
|---|---|---|---|
| `local` (disk) | One host. The simplest path and the recommended start. | Nothing extra: blobs are files under `artifacts.object_store.root` (default `${DATA_DIR}/artifacts-store`, so `/data/artifacts-store`). | Always streamed through Agnes |
| `s3` with SeaweedFS | You want an S3 API, or expect to grow past one host. | A SeaweedFS container, from the overlay below. | Set `stream` |
| `s3` with an existing store | You already operate an S3-compatible store (AWS S3, Ceph, SeaweedFS). | Nothing. You bring a bucket and a key pair. | `redirect` only if readers' browsers can reach and trust the store's own URL, else `stream` |

`local` needs no credentials. Every `app` and worker container must mount the
same durable volume, which the compose chain from Phase 2 already does for
`/data`. A deployment spanning several hosts must use `s3`. MinIO is
deliberately not documented: its licence is not acceptable for this project.
`gcs` is the keyless Google Cloud backend and is not for on-prem use.

`artifacts.download_mode: redirect | stream` (default `redirect`) decides how
`/raw?download=1` is served. Agnes redirects to a presigned store URL only when
the setting is `redirect` and the backend can presign (`local` cannot). A store
internal to your network, such as the SeaweedFS below, is reachable by the
server but usually not by readers' browsers, so set `stream` there. Page views
always stream.

#### SeaweedFS overlay (documented, not bundled)

Agnes ships no object store in its compose stack. If you choose SeaweedFS,
create this overlay yourself in `/opt/agnes/`. First generate the key pair,
once, into a root-only file that only SeaweedFS and the one-shot bucket step
read:

```bash
umask 077
cat > /opt/agnes/seaweedfs-s3.json <<EOF
{
  "identities": [
    {
      "name": "agnes",
      "credentials": [
        {
          "accessKey": "$(openssl rand -hex 12)",
          "secretKey": "$(openssl rand -hex 24)"
        }
      ],
      "actions": ["Admin", "Read", "Write", "List", "Tagging"]
    }
  ]
}
EOF
install -d /data/seaweedfs
```

Then `/opt/agnes/docker-compose.seaweedfs.yml`. **Pin the image.** `4.48` was
the current release when this was written; look up the latest release tag and
pin it (a digest is better still, as in [Upgrades](#upgrades)), and never use
`latest`.

```yaml
services:
  seaweedfs:
    image: chrislusf/seaweedfs:4.48
    command:
      - server
      - -dir=/data
      - -s3
      - -s3.port=8333
      - -s3.config=/etc/seaweedfs/s3.json
    volumes:
      - /data/seaweedfs:/data
      - /opt/agnes/seaweedfs-s3.json:/etc/seaweedfs/s3.json:ro
    restart: unless-stopped

  seaweedfs-init:
    image: ${AGNES_IMAGE_REPO:-ghcr.io/keboola/agnes-the-ai-analyst}:${AGNES_TAG:-stable}
    user: "0:0"
    depends_on:
      - seaweedfs
    volumes:
      - /opt/agnes/seaweedfs-s3.json:/s3.json:ro
    restart: "no"
    command:
      - python
      - -c
      - |
        import json, time
        import boto3
        from botocore.exceptions import ClientError

        cred = json.load(open("/s3.json"))["identities"][0]["credentials"][0]
        client = boto3.client(
            "s3",
            endpoint_url="http://seaweedfs:8333",
            region_name="us-east-1",
            aws_access_key_id=cred["accessKey"],
            aws_secret_access_key=cred["secretKey"],
        )
        for _ in range(60):
            try:
                client.create_bucket(Bucket="agnes-artifacts")
                break
            except ClientError as exc:
                if exc.response["Error"]["Code"] in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                    break
                time.sleep(2)
            except Exception:
                time.sleep(2)
        else:
            raise SystemExit("seaweedfs never became reachable")
```

Two users are involved, and the file is `root:root` with mode `0600`.
`seaweedfs-init` uses the Agnes image, which runs as UID 999, so without
`user: "0:0"` it cannot open the key file and no bucket is created. The
`chrislusf/seaweedfs` image declares no `USER` in its Dockerfile (checked at
tag `4.48`), so the `seaweedfs` service runs as root and reads the file as is.
If you add a `user:` to the `seaweedfs` service, `chown` the key file to that
UID (or give it a group the user shares) and keep the mode at `0640` or
tighter.

Append `:docker-compose.seaweedfs.yml` to the **end** of the `COMPOSE_FILE` line
in `.env` and run `docker compose up -d`. The reconcile step in
`agnes-compose-file.sh` keeps an overlay it does not manage, so the TLS rotator
and upgrades preserve it. The store is reachable only on the compose network;
do not publish port 8333. For an encrypted internal hop, front it with your own
proxy and use an `https://` endpoint instead.

#### Configure it

Settings go in `config/instance.yaml` (created in Phase 1). On the role-split
chain (`docker-compose.mtier.yml`) the role services mount
`config/instance.mtier.yaml` in its place, so put the section there instead.
Artifacts is not one of the sections that is inert there. Only some keys are editable later in
`/admin/server-config`: `code_review.model`, `status_bars.*`,
`expiry_reminders.*`, `usage_telemetry.*`, `chat.*`, `download_mode` and
`object_store.endpoint_url` / `region`. `enabled`, `host`, `backend`, `bucket`,
`prefix` and `root` are not. A value you edit in the file by hand (rather than
through `/admin/server-config`) is not picked up live, because the config cache
is invalidated only by the writable overlay: run
`docker compose up -d --force-recreate app` after such an edit.

```yaml
artifacts:
  enabled: true
  host: hub.agnes.example.internal
  download_mode: stream
  object_store:
    backend: local
```

For SeaweedFS use this `object_store` block instead:

```yaml
  object_store:
    backend: s3
    bucket: agnes-artifacts
    prefix: agnes/artifacts
    endpoint_url: http://seaweedfs:8333
    region: us-east-1
```

For an existing S3-compatible store, set its `endpoint_url` and `region`
(omit `endpoint_url` for AWS S3) and your own bucket. For `local` you may add
`root: /data/artifacts-store` to place it elsewhere.

`.env` carries one Artifacts line, because the Caddy container reads the reader
host from the environment and does not read `instance.yaml`:

```
AGNES_ARTIFACTS_HOST=hub.agnes.example.internal
```

It overrides `artifacts.host` for the app too, so the two cannot disagree. You
may set `AGNES_ARTIFACTS_ENABLED=true` in `.env` instead of `enabled: true` in
the yaml; either works. Backend, bucket, prefix and root are not editable in
`/admin/server-config`: moving them on a store that already holds artifacts
strands every stored reference, so that is a migration (copy the objects, then
change the file), never a setting. `backend` and `root` are `instance.yaml`
only: `AGNES_ARTIFACTS_OBJECT_STORE_BACKEND` and `_ROOT` are not read (a warning
is logged when one is set), so setting `..._BACKEND=local` in `.env` does not
select the local store.

The bundled, self-hosted fonts (`/_static/fonts/fonts.css`) need no entry. A
design system accepts no other font stylesheet, so no browser contacts Google
or another font provider for artifact fonts.

A store reached over `https://` whose certificate your corporate CA signed needs
that CA bundle given to the AWS SDK, which ignores the `SSL_CERT_FILE` the
compose file sets: set the standard `AWS_CA_BUNDLE=<path inside the container>`
(an existing AWS SDK variable, not an Agnes setting) on the `app` and worker
services through a compose overlay, with the bundle mounted read-only. It is
not needed for `http://seaweedfs:8333` on the compose network.

#### Credentials (S3 only)

The key pair lives in the vault, never in `instance.yaml` or `.env`. Take it
from the JSON file above, or from your existing store:

```bash
agnes admin artifacts store-credentials set
agnes admin artifacts store-credentials status
```

`set` prompts for the two values with hidden input, or reads two lines from
stdin. `status` names the active source (`vault`, `legacy_env`,
`default_chain` or `invalid`; the `local` backend reports `none`, `gcs` reports
`adc`, and a store that is not configured `not_configured`) and never prints a
value; `clear` removes the
pair. The REST equivalent is `PUT/GET/DELETE /api/admin/artifacts/store-credentials`.
Rotation needs no restart. The older `AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV`
and `_SECRET_KEY_ENV` indirection still works while the vault holds nothing, but
it is frozen: do not use it on a new instance. `local` needs none of this.

#### DNS and TLS for the reader host

Point the reader host at the same machine as the main host. Then:

- **Public ACME.** Nothing more. Caddy obtains a certificate for the reader host
  on first start, which needs its public DNS name and port 80.
- **Your own CA (the Phase 4 path).** The reader host has no certificate of its
  own. `agnes-tls-rotate.sh` adds `AGNES_ARTIFACTS_HOST` (and `DOMAIN_ALIAS`,
  when set) as subject alternative names of the CSR it generates, and Caddy
  serves the reader host from the same loaded certificate. Set
  `AGNES_ARTIFACTS_HOST` in `/opt/agnes/.env` **before the first rotator run**
  (Phase 2, from the hostname you chose in Phase 0), so the first CSR already
  carries the reader host and one CA round trip is enough. A certificate you
  supply yourself must already include the reader host as a SAN. If the
  certificate was issued before the host was set, the second round trip is
  needed: with `AGNES_ARTIFACTS_HOST` set, the next rotator run writes a new
  `cert.csr` to `/data/state/certs/cert.csr` from the existing `privkey.pem`
  (it logs an `ACTION:` line); submit that CSR to your CA, publish the signed
  fullchain at `TLS_FULLCHAIN_URL`, and the following rotator run installs it.
  Before installing a fetched fullchain, the rotator checks it against the main
  host, the reader host and `DOMAIN_ALIAS` (when set), and logs an `ERROR` when
  it lacks one. When it installs the fetched certificate anyway, the error
  names every host that certificate lacks; when it keeps the installed one, it
  names the hosts the fetched one would lose. It keeps the installed
  certificate only when the fetched one drops a name the installed one covers
  and the installed one is CA-issued (not the self-signed bring-up
  certificate), matches the private key on disk and stays valid for at least
  two more days; in every other case it installs the fetched one anyway, so a
  gap never blocks renewal. A wildcard certificate also works where your CA
  issues one: a wildcard SAN covers a host one label below it, and names match
  case-insensitively. With the reader host named `hub.<DOMAIN>`, ask for
  `DOMAIN` plus `*.<DOMAIN>`: a wildcard for the parent of `DOMAIN` covers
  `DOMAIN` but not the reader host.
- **Caddy may try public ACME until a covering certificate is loaded.** The
  reader-host block has no `tls` directive, so while no loaded certificate
  covers the name, Caddy's automatic HTTPS may attempt a public ACME issuance
  for it. Behind a corporate network that is a failed outbound attempt to a
  public CA (Appendix A), not a security problem, but it is noise and retries.
  Avoid it by setting `AGNES_ARTIFACTS_HOST` in `.env` before the rotator's
  first run, so the first CSR and the self-signed bring-up certificate already
  carry it; when you add the host to a running instance, recreate `caddy` only
  after a certificate covering it is installed. That Caddy then serves the
  name from the loaded certificate, with no automatic certificate for it, was
  verified with `caddy:2-alpine` and a test CA, for a certificate listing both
  names and for a wildcard one
  ([ADR 0009](adr/0009-artifacts-reader-host-tls.md)). A name that cannot get
  a public certificate (one under `.internal`, for example) gets one from
  Caddy's own CA instead of a public ACME attempt; either way the reader sees
  a certificate error until the covering certificate is loaded.
- **Your own terminator in front of the multi-tier proxy.** The multi-tier
  Caddyfile has a reader-host block on its plain-HTTP listener; the proxy in
  front of it must terminate TLS for the reader host too.

#### Verify

```bash
docker compose up -d --force-recreate app caddy
docker compose logs app | grep -i artifacts_misconfigured
agnes admin artifacts store-credentials status
printf '# First artifact\n\nIt works.\n' > /tmp/first.md
agnes artifact create --markdown /tmp/first.md
agnes admin artifacts usage --json
agnes admin artifacts store-probe
```

The first line recreates `app`, which reads the static `instance.yaml` edit
only when it starts, and `caddy`, which reads `AGNES_ARTIFACTS_HOST` from
`.env` only when it starts; the SeaweedFS overlay's services were started when
you added it. That line is for the bundled Caddy. With your own TLS
terminator, recreate only `app`: naming `caddy` enables its `tls` profile and
starts it on ports 80 and 443. On the role-split chain
(`docker-compose.mtier.yml`), naming `app` starts its `standalone`-profiled
service beside the role services, so run
`docker compose up -d --force-recreate api1 api2 gateway worker caddy-mtier`
instead and read the boot logs of those services rather than `app`'s; they
pick up the edit only if it is in `config/instance.mtier.yaml` (see
*Configure it*).
`artifacts_misconfigured` in the boot log names the missing piece. The
`artifacts_store` check of `/api/health/detailed` is `ok` when a
trial listing of the store succeeds and a **warning** otherwise (bad
credentials never block boot); the same result is the `store` field of
`agnes admin artifacts usage --json` (the plain table output omits it). The
health detail is for admins only.
That check only lists, so a read-only key passes it and publishing then fails;
`agnes admin artifacts store-probe` (REST `POST /api/admin/artifacts/store-probe`,
admin only) performs a write check instead. Run it after setting credentials.
If you call the health endpoint with `curl` rather than the CLI, the CLI's token
is in `~/.config/agnes/token.json` (not the bootstrap file under `~/.agnes/`).
Open the link `artifact create` prints in a browser that resolves the reader
host and trusts its certificate, and try one download (`/raw?download=1`).

#### Backups and restore

The blobs are as irreplaceable as the database: Postgres holds the metadata,
the store holds the content, and one without the other restores nothing.

- **Sequence.** Keep blob deletion out of the window, then dump, then copy:
  1. Pick a time away from the scheduler's daily `artifacts-gc` tick (05:45,
     which drains the blob-delete outbox), or stop its trigger for the
     window: `docker compose stop scheduler`. On this layout `scheduler` only
     calls the API at 05:45 for this job; the job itself runs in `app`'s worker
     lane, and `extraction-worker` (behind its own profile, extraction only)
     plays no part. That is enough as long as the morning's run has finished
     and nobody runs `agnes admin artifacts gc` during the window.
  2. Dump Postgres:
     `docker compose exec -T postgres pg_dump -U agnes -Fc agnes > /backup/agnes-$(date +%F).dump`.
  3. Straight after it, copy the store: the `artifacts.object_store.root`
     directory for `local`, or `/data/seaweedfs` for the overlay. Copy
     SeaweedFS from a filesystem snapshot or cold (`docker compose stop
     seaweedfs`), because a running volume copied file by file is not
     consistent.
  4. `docker compose start scheduler`, and `docker compose start seaweedfs`
     if you stopped it.
- **Why this order.** Blobs written between the dump and the copy are orphans
  that garbage collection removes later: harmless. A purge followed by a
  blob-delete drain between the dump and the copy is the opposite case: the
  dump still holds the row, the copy no longer holds its blob, and the restored
  artifact has no content. Keeping `scheduler` stopped, or the window clear of
  the tick, closes that.
- **Restore.** Stop every service that connects to the database first
  (`app`, `scheduler`, and any worker or role services), since `--clean` can
  block on or partly fail against open connections. With only `postgres`
  running (`docker compose up -d postgres`), restore the dump:
  `docker compose exec -T postgres pg_restore -U agnes -d agnes --clean --if-exists < /backup/agnes-<date>.dump`.
  Copy the store back to the same root (or the SeaweedFS data directory), then
  bring the stack up. On a scratch host, open one artifact from the restored
  data in a browser (not only `/api/health`) and confirm `artifacts_store` is
  `ok`.
- **Escrow.** Besides `.env`, `config/instance.yaml` and the vault key, keep
  `/opt/agnes/docker-compose.seaweedfs.yml` and `/opt/agnes/seaweedfs-s3.json`
  (the key pair) off the host. The S3 pair is also in the vault, but the file
  is what the SeaweedFS container itself reads.

Unlike the GCP bucket there is no object versioning to fall back on.

#### Upgrades

Nothing beyond [Upgrades](#upgrades): the image and its migrations move the
metadata and the store keeps its layout. Re-extract the host bundle as usual;
the overlay and the S3 JSON are yours and are not overwritten. Bump the
SeaweedFS tag deliberately, with a backup of its data directory first. `boto3`
ships in the `server` extra, so there is no package to add. Re-copy the
rotator after the host-bundle extract (`install -m 0755
/opt/agnes/agnes-tls-rotate.sh /opt/agnes/tls-fetch.sh /usr/local/bin/`, see the
note under [Upgrades](#upgrades)): the reader-host SAN logic and the fullchain
check described above exist only in the new script, and the systemd timer runs
the copy in `/usr/local/bin`. An instance whose certificate predates the reader
host regenerates its CSR from the existing key on the next rotator run: submit
`/data/state/certs/cert.csr` to your CA and publish the signed fullchain at
`TLS_FULLCHAIN_URL` before Artifacts are enabled.

### Data sources — read this before you promise a date

Connecting any external warehouse introduces a dependency that the skills-only
posture does not have: **DuckDB community extensions are installed at runtime,
on every boot.**

The query path issues `LOAD` without `INSTALL` on purpose — a read-only query
must never reach out to the network — which is only safe while the extension is
already on disk. DuckDB keeps community extensions in a per-container directory,
which a container **recreate** wipes (a plain `restart` of the same container
does not). Since an upgrade recreates containers, that is frequent enough to
matter: after it, the `LOAD` fails, the ATTACH is skipped, and every query
against a remote-mode table answers `Catalog "<alias>" does not exist` with
nothing in the response to explain why. A startup prewarm moves that network work
to boot, where it belongs — but it is still network, on every boot after a
recreate ([`src/remote_extension_prewarm.py`](../src/remote_extension_prewarm.py)).

Scope this accurately before you quote a risk: the prewarm covers sources that
register `_remote_attach` rows, not every external warehouse. A warehouse reached
by materialising SQL through a vendor's own statement API needs no DuckDB
extension at all, and some sources install theirs during sync rather than at
query time.

There is no `extension_directory` setting, no vendored-extension bundle and no
offline mirror mechanism **shipped in the tree**. Only the Snowflake ADBC driver
is pre-staged into the image, and only `fts` degrades gracefully (it falls back
to `ILIKE`, losing relevance ranking but keeping the search box alive). The
DuckLake preflight names the remedy — "vendor the extension locally for an
air-gapped deploy" — but that is advice, not tooling.

"Not shipped" is not "impossible": you can build a derived image that bakes the
extensions in, or mount a persistent extension directory, the same way the image
already pre-stages the Snowflake driver. Budget it as a task; do not report it as
a blocker.

**Practical consequence:** either allow egress to the DuckDB extension
repository, or treat vendoring as a prerequisite task with its own estimate.
A `local` data source needs none of this — there are no remote-attach rows to
prewarm.

### Chat

Chat is off by default. Turning it on has one trap that costs an afternoon:

> **`chat:` in `config/instance.yaml` is inert.** Most sections of that file are
> deep-merged with the writable overlay, so editing them works. Chat is the
> exception — boot resolves its config from `${STATE_DIR}/instance.yaml`
> **only**, with no static merge
> ([`app/main.py`](../app/main.py):1902-1903 →
> [`app/chat/config.py`](../app/chat/config.py):530-545). Configure chat through
> `/admin/server-config`, which writes that overlay, or pin it from the
> environment (`AGNES_CHAT_PROVIDER` and friends, which outrank the file).

For an ordinary application image, use these settings. For an opt-in bundled
release, replace `chat.docker_image` with its manifest’s `sandbox_tag` as described
below:

```yaml
chat:
  enabled: true
  provider: docker
  docker_image: "agnes-chat-sandbox:latest"
  docker_network: "agnes-apps"
```

The provider is `docker` (the former `kai-agent` provider is removed). It runs
each session in a container on this host's own daemon and has no cloud sandbox
dependency: durable per-user workspaces, agent memory writes,
operator-controlled egress, and enforced per-tool budgets.

Prerequisites, all yours to provide:

1. A Docker daemon on the host running the gateway.
2. The `apps-runner` sidecar (compose profile `apps`) — the only process that
   touches `/var/run/docker.sock`; the gateway reaches it over a token-gated
   HTTP API. Needs `APPS_RUNNER_TOKEN` and `DOCKER_GID`. Run the sidecar from the
   matching application release. Every Docker harness requires probe capability
   `container_identity_protocol: 1`; a custom older sidecar is refused even with
   Copilot disabled. Update and verify it before replacing the gateway.
3. The sandbox image matching the chosen application release:

   **Ordinary image:** on a source-less host, the host helper extracts the build
   context from the application image and builds the sandbox:

   ```bash
   /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh \
       "$AGNES_IMAGE_REPO:$AGNES_TAG" agnes-chat-sandbox:latest
   ```

   It takes any app-image reference — upstream, a mirror, a tag, or a
   digest-pinned one. The Dockerfile's base is a SHA-256-pinned private Python
   image in `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases/python`.
   The build identity needs read access and a Docker credential helper for that
   registry host, independently of how it reads the application image. For an
   authorized Artifact Registry identity, configure
   `gcloud auth configure-docker europe-west1-docker.pkg.dev`; this configures
   authentication and does not grant access.

   To build without an Agnes-operated registry dependency, publish the equivalent
   base in your own private registry, authenticate using its normal Docker
   mechanism, and pass the immutable reference explicitly:

   ```bash
   /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh \
       "$AGNES_IMAGE_REPO:$AGNES_TAG" agnes-chat-sandbox:latest \
       'registry.example.internal/base/python:3.13-slim@sha256:<64-hex-digest>'
   ```

   The helper passes this build argument and includes it in the image identity.
   It refuses unpinned or Docker Hub references. From a source checkout, use
   `docker build --build-arg AGNES_SANDBOX_BASE_IMAGE=<private-image@sha256:digest> -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox`.
   This build also pulls from npm, a Python index and pinned native-runtime release
   assets, so build where those are permitted and distribute the finished sandbox
   if the runtime host has no egress. See the [private image
   contract](container-images.md#keeping-a-version-available-automatically).

   **Opt-in bundled release:** retain `deployment-release.json` from the
   [variant build](cloud-chat.md#bundled-native-runtime-releases), install both
   adjacent host helpers from that same application image, and load its verified
   archive using the exact manifest values:

   ```bash
   native_app_image=$(jq -er '.application_image' /secure/deployment-release.json)
   native_sandbox_tag=$(jq -er '.sandbox_tag' /secure/deployment-release.json)
   /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh \
       "$native_app_image" "$native_sandbox_tag"
   ```

   Run the application at that same immutable `application_image`, set
   `chat.docker_image` in `/admin/server-config` to that same `sandbox_tag`, and
   keep upgrades manual. The archive loader needs no npm or Python index access.
   Do not pass `agnes-chat-sandbox:latest` for a bundled release: a mismatched tag
   is refused. Supplying a third base-image argument instead builds the shipped
   context and opts out of the sealed archive; that is a separate custom build,
   not the verified bundled release. Keep enough disk space for both images.

   After the compatible release is running, an administrator selects Copilot and
   its existing prerequisites in [one configuration
   save](CONFIGURATION.md#copilot-model-routing), then applies the returned
   process restart targets. No VM recreation or per-user model setup is needed.
4. **A model credential on the Agnes server** — `ANTHROPIC_API_KEY`, or Vertex
   credentials if you set `chat.llm.provider: vertex`, or none of its own with
   `chat.llm.provider: main`, where chat uses the main AI provider's key or
   Google Cloud project ([`cloud-chat.md`](cloud-chat.md#llm-provider-the-main-provider)).
   Chat refuses to spawn without one. This is server-side, not in the sandbox: the sandbox's only
   network dependency is the broker.
5. **The profiles actually started.** `apps` for the sidecar, and
   `chat-docker-egress` as well if you choose `docker_egress_mode: allowlist`.
   Add them to `COMPOSE_PROFILES` in `.env` alongside `tls`, because every
   command in this runbook is bare.

   > **Never mix `COMPOSE_PROFILES` with a `--profile` flag — pick one.** All
   > three behaviours are measured, not inferred:
   >
   > | What you run | Result |
   > |---|---|
   > | `COMPOSE_PROFILES=tls` in `.env`, no flag | `caddy` present |
   > | the same `.env`, plus `--profile apps` | `apps-runner` present, **`caddy` gone** |
   > | `--profile tls --profile apps`, no variable | both present |
   >
   > A flag **replaces** the variable; multiple flags **union**. So on a TLS
   > instance one `docker compose --profile apps up -d` drops Caddy out of the
   > project — and `up -d` converges the project, so it takes your TLS
   > terminator down with it.
   >
   > The Terraform module and [`DEPLOYMENT.md`](DEPLOYMENT.md) use flags rather
   > than the variable, and
   > [`startup-script.sh.tpl`](../infra/modules/customer-instance/startup-script.sh.tpl):2178-2185
   > explains why. Both styles work; only mixing them breaks. So the moment you
   > copy a command from there you are in flag mode for that invocation and your
   > variable is ignored — pass *every* profile the instance needs as a flag that
   > time, or drop the flag.
6. For `allowlist`, remember the **enforcing** host list is the proxy sidecar's
   own `EGRESS_ALLOW_HOSTS` environment variable. The `chat.docker_egress_allow_hosts`
   config key is documentation only and setting it alone changes nothing except a
   startup warning.
7. `AGNES_INTERNAL_URL=http://app:8000`. Use the **plain-HTTP internal** URL,
   not your public `https://` origin: the in-sandbox relay verifies
   certificates and has no CA-bundle knob, so a private-CA certificate fails
   every brokered call. Chat refuses to start on a loopback or unset value, and
   — under the default `docker_egress_mode: none` — on a host that resolves to
   a public address.

Egress default is `none` (fail-closed, internal-only bridge). Note what that
costs: a skill's `requirements.txt` can never install at runtime, so its
packages must be baked into the sandbox image. `allowlist` adds an egress-proxy
sidecar and **requires** it — without the proxy, chat refuses to start rather
than coming up with no egress at all.

Limits to accept: single-gateway only, sandboxes contend with the gateway for
host resources (`docker_max_total_sandboxes` defaults to 10), and `pause` is
`docker pause`, lost on a daemon restart.

**The LLM.** The chat broker forwards to the first-party model API, to one
specific cloud vendor's hosted variant, or, with `chat.llm.provider: gateway`,
to an Anthropic-compatible gateway you run (a LiteLLM proxy, a corporate AI
gateway). On a gateway every chat completion and token count goes to
`chat.llm.gateway.base_url` with the gateway's own key from the vault, and chat
titles and the other calls that use the chat credentials follow it, so chat
needs no egress to the model provider. The gateway's host must be in
`AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, the gateway must serve the Claude model ids
chat asks for; see
[`llm-routing.md`](llm-routing.md#chat-through-an-llm-gateway).
With `chat.llm.provider: main`, chat uses the instance's main AI provider (the
`ai:` section) when that is Anthropic or Vertex, with its key or its Google
Cloud project, so one credential serves both.
`chat.llm.provider` accepts nothing else and refuses an unknown value at boot.
On the Copilot chat engine, an agent that pins a model an `openai_compat` named
provider lists runs on that provider's `base_url` instead, so such an agent needs no Claude model at
all. A model an `openai` named provider lists runs on OpenAI's API the same
way, and a model that is not Claude from a `vertex` named provider on Vertex
AI with the server's Google credentials. With `chat.copilot.conversation.model` and `chat.copilot.work.model` set
to such a model, no conversation does; see
[`cloud-chat.md`](cloud-chat.md#llm-provider-a-named-providers-model-copilot-engine).
`LLM_DISPATCHER_URL`, which redirected only `POST /v1/messages` and sent every
other path to the pinned upstream, is deprecated: it logs a warning at startup,
a gateway ignores it, and a later release removes it.

The **other** LLM surface is more flexible, but not uniformly — check
per-feature before you promise anything. The shared `ai:` factory supports
`provider: openai_compat` with your own `base_url`, so corporate memory, table
autodoc and session analysis can run against a self-hosted OpenAI-compatible
gateway with no external egress
([`connectors/llm/factory.py`](../connectors/llm/factory.py):123-166).

Two features **bypass that factory** and are closed to first-party or Vertex
clients only:

- **Skill-upload guardrails** construct an Anthropic or Vertex client directly
  ([`src/store_guardrails/llm_review.py`](../src/store_guardrails/llm_review.py):75-98).
  So do not point `LLM_API_KEY` at a local gateway and assume uploads stay
  inside your network — set `guardrails.enabled: false` instead if the egress is
  unacceptable, and accept that uploads then get static checks only.
- **Fact extraction**'s own provider knob accepts a closed set that does not
  include `openai_compat`
  ([`src/anonymization_ner.py`](../src/anonymization_ner.py):659-665).

Verify the rest against the code for your release rather than assuming the
`ai:` block covers everything that reads it.

### Computers

Optional, behind the `computers` switch (off by default). It needs a host that can run Incus machines, which the standard compose path does not install: Ubuntu 24.04 with Incus 6.0 and `qemu-system-*` from universe, an Incus storage pool `agnes` and the bridge `incusbr0`, and `/dev/kvm` for the virtual-machine flavour (on a hypervisor or cloud VM, nested virtualization must be on; without it `computers.kind: auto` picks the system-container flavour, where Docker inside does not work yet). Then set `INCUS_GID` (the group that owns `/var/lib/incus/unix.socket`) in `.env`, add `COMPUTERS_HOST_DATA_DIR` only if `/data` is not a host bind mount, add the `DOCKER-USER` accepts for `incusbr0` so guests reach the internet, build the `agnes-computer/<app version>` image, and start the `computers` compose profile. The idle sweep is the job kind `computers-idle-sweep`, enqueued every five minutes on Postgres instances. Every step, the limits and the backup unit (the `agnes-c-<id12>-home` volumes) are in [`computers.md`](computers.md).

### Pin the chat model

The model chat runs on is the `chat.llm.model` setting, resolved on every turn;
a model pinned on an agent wins. Set it in `/admin/server-config` so chat does
not stay on a superseded model.

Left on a superseded model, chat answers on it and only your provider's
usage report shows it. Agnes does surface it after the fact: the
`/admin/server-config` overview's **Chat** line names the model the most
recent chat turn ran on and warns when that model is not a current one, and
`GET /api/admin/server-config/overview` carries the same fact as `chat_model`.
It is read from the LLM call ledger, so it needs Postgres app-state (the
default install).

### Private-network-only instances

An intranet-only instance is a supported posture, not a workaround. In-network
MCP clients work normally. Only *cloud-hosted* AI clients cannot reach you, and
there are three documented answers: a narrow operator-run outbound tunnel
exposing only the agent API, a wider one exposing the MCP connector, or
accepting that the surface does not apply and setting
`mcp.connector_ui_enabled: false` so users are never shown a setup path that
cannot work for them. Templates are in
[`infra/examples/vpn-agent-tunnel/`](../infra/examples/vpn-agent-tunnel/).

---

## Appendix A — What leaves your network

| Destination | When | Avoidable? |
|---|---|---|
| Container registry | image pull, every upgrade | Mirror it. Something must serve the bytes. |
| Package index (workstations) | CLI install and self-upgrade | The *public* index is avoidable: point `UV_INDEX_URL` / `PIP_INDEX_URL` at an internal mirror, or ship pre-resolved environments and take the install path out entirely. What is **not** avoidable is needing *some* dependency source. |
| DuckDB extension repository | every boot, per remote-mode source | Not with a `local` source. Otherwise vendoring, which is unimplemented. |
| Model provider API | chat, and the Artifacts security check (`artifacts.code_review`, on by default) | On the chat surface only with `chat.llm.provider: gateway`: chat, its titles and the Artifacts check then go to a gateway you run (`chat.llm.gateway.base_url`, or the `anthropic_base_url` of the named provider `chat.llm.gateway.provider` names, with that provider's key), whose host is on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, and saving a gateway host the instance does not use yet needs an admin's acknowledgement as a new subprocessor. The `ai:` block is redirectable. The Artifacts check can be switched off with `artifacts.code_review.enabled: false`; an admin then approves each viewer-data version by hand. |
| Model provider API (document processing) | Collection image transcription, scanned-PDF OCR, document anonymization, fact extraction and knowledge digests | Image uploads: set `extraction.image_transcription.enabled: false` (default on). Scans: `extraction.scan_ocr.enabled: false` (on by default when a model credential is configured). Images and scans share the scan-OCR provider ladder. Fact extraction and knowledge digests have their own switches. Anonymization is configured per scope; disabling it leaves content unanonymized. These calls send document content to the selected provider. |
| Gemini API (`generativelanguage.googleapis.com`), OpenAI API (`api.openai.com`) and Gemini on Vertex AI (`aiplatform.googleapis.com` or the configured region's host) | Only with the `inprocess_llm_runtime` switch on and `ai.provider` set to `google`, `openai`, or `vertex` with a `gemini-*` model, or with `llm_model_routing` on and a route or tier on a model a named provider (`ai.providers`) of one of those kinds serves: the prompts and structured answers of the server's own calls configured under `ai:`, and of the personal artifact agent's wakes when `personal_agent.model` is not Claude, sent from the API server and worker processes. The Gemini API and OpenAI get the AI key (`ai/api_key`), or a named provider's own key (`ai/providers/<name>/api_key`), in a request header; Vertex gets the server's Google credentials. Retention and processing location follow the provider's API terms | Leave the switch off, or keep `ai.provider` on `anthropic`, on `vertex` with a Claude model, or on `openai_compat` pointed at an internal endpoint (vLLM, LiteLLM), and add no named provider of those kinds. A named provider the instance does not use yet is saved only after an admin acknowledges it as a new subprocessor. |
| A named provider's address (the `base_url` of an `openai_compat` provider in `ai.providers`, and its `anthropic_base_url` when chat's Claude calls go there, `api.openai.com` for an `openai` provider, or the Vertex AI host of a `vertex` provider's region) | Only with the `llm_model_routing` switch on, the Copilot chat engine selected and either an agent that pins a model that provider lists or `chat.copilot.conversation.model` / `chat.copilot.work.model` naming one: every model call of those conversations and agent API runs, sent from the API process. It carries the conversation (instructions, messages, tool definitions and tool results) and the provider's own key (`ai/providers/<name>/api_key`) as a bearer token, or for a `vertex` provider a Google access token from the server's credentials. An `openai_compat` host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`; no redirects are followed; a call to OpenAI carries `store: false`; saving a provider the instance does not use yet needs an admin's acknowledgement as a new subprocessor | Run the endpoint inside your network, or leave the switch off and name no such model. |
| Another Agnes instance (the address in `instance_mirror.source_url`) | Only on an instance mirror target, every `instance_mirror.interval_minutes`: the worker asks the source instance for pages of its finished sessions and Brain rows, sending only the source's service account token (vault row `instance_mirror/token`) and paging cursors; it receives the conversations and knowledge it copies. https, or http to this machine only; no redirects are followed | Leave `instance_mirror.source_url` empty or clear the token. On the source side nothing leaves unless an administrator mints a `read:instance-mirror` token for the target. |
| Slack API (`slack.com`) | Only with `autonomous_agent` on and Slack configured: a title and a link to the agent's message in Agnes, sent as a DM to a person who linked Slack. Never the message content | Leave Slack unconfigured or `autonomous_agent` off; the message stays in Agnes and the conversation notes that Slack was skipped. |
| Slack API (`slack.com`) and the upload URL Slack returns for a file | With the Slack bot configured: the questions people ask it and Agnes's answers, posted to their Slack conversation. Answer content is also sent as Slack blocks (tables and chart data), and when the app has the `files:write` scope each chart is uploaded as a PNG image of its labels and values | Leave Slack unconfigured. Without `files:write`, no image is uploaded; the answer itself still goes to Slack. |
| Search model endpoints (the hosts in `search.embeddings.url` and `search.reranker.url`) | Only with the `better_search` switch on and an endpoint set (with no endpoint, the built-in model runs in the Agnes process and sends nothing out): at indexing, the worker sends each artifact's section text (its home document and its pages, titles and heading paths included) to the embeddings endpoint; at search, the API server sends the query text to the embeddings endpoint and the query with the leading results' titles and passages to the re-ranker. The optional key is the vault secret `search/api_key`, sent as a bearer token. A host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`; no redirects are followed | Run both models inside your network (the intended setup), or leave both the address and the model name empty: search then ranks by meaning with the model built into the image and sends nothing out while its weights are in the image (see the Hugging Face row for an image without them). With the switch off, search ranks by words alone. |
| A decision model server (the host in `decision_model.url`) | Only with `decision_model.url` and `.model` set and a scorer switch on it (`brain_fast_path_scorer` or `session_sensitivity_scorer: decision_model`): the worker posts each new message of a person with the answer before it, and the pieces of sessions it rates (secrets masked), with the bearer token of the vault row `decision_model/token`. The host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`; no redirects are followed | Run Kev's `kev.serve` on your own GPU and point `decision_model.url` at it, or keep the default scorers (the embedding classifier and the session-analysis model). |
| An organization-hosted sensitivity provider (the host in `session_analysis.sensitivity.http.url`) | Only with the `session_sensitivity` switch on and `session_analysis.sensitivity.provider: http`: the worker posts each conversation it rates (its events and raw transcript lines, secrets masked) with the bearer token of the vault row `session_analysis/sensitivity/provider_token`. The host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`; no redirects are followed | Run the provider inside your network, or keep the built-in provider (the default), which asks the session-analysis model instead. |
| Hugging Face Hub (`huggingface.co`) | Not on the standard image: the built-in embedding models' weights (bge-small, the default, and bge-m3, used for Collections search, artifact search, notes, corporate memory and session-analysis topics) are in the image, so they load with no network. Only on the `-rich` image, when Docling fetches its layout models on first use | Keep the built-in models. For Docling, pre-populate `HF_HOME` (`/opt/agnes-models/huggingface`) from a host that can reach the hub. Blocked with an empty cache, embedding degrades until the worker restarts and the page says so. |
| Public ACME CA | Caddy, for the Artifacts reader host, only while `AGNES_ARTIFACTS_HOST` is set and no loaded certificate covers it (Phase 4 path) | Set `AGNES_ARTIFACTS_HOST` in `.env` before the rotator's first run, so the first CSR and certificate already carry it. On an instance whose certificate predates it, expect the attempts until the re-issued certificate is loaded. |
| Google Fonts API (`fonts.googleapis.com`) | no browser: a design system refuses any font stylesheet other than the bundled one, and the reader's CSP blocks external fonts | None; the bundled self-hosted fonts need no host. |
| Object store | Artifacts, only with an external S3 store (not with `local` disk, nor the SeaweedFS overlay on the compose network) | Use `local`, or SeaweedFS inside your network. |
| Your git host | marketplace sync | Internal host is fine; the built-in marketplace needs no git. |
| GitHub API (`api.github.com`) | Only with `features.agent_git_github_app` on and an agent whose git credential is a GitHub App: from the API process, when the owner stores the credential (`GET /app`, `GET /app/installations/{id}`) and when the git broker mints an installation token (`POST /app/installations/{id}/access_tokens`, about once an hour per agent and repository). Requests carry a JWT signed with the App's key; the key itself never leaves the server | Leave the switch off, or use token git credentials; the broker then reaches only `github.com`. |
| Curator asset URLs | marketplace sync, only if authors use remote URLs — fetched initially, then conditionally revalidated on later syncs, not once and never again | Ship assets in-repo under `.agnes/`. |
| Gravatar (`secure.gravatar.com`) | browser, wherever the React app draws a person's avatar: artifact cards, chat (channel messages, members, mentions), agent sharing and share requests, admin People, Access and Adoption, my activity and Library; with the `person_initials_avatars` switch on, also the rail account menu on every page, the admin API tokens list and the admin user header. One avatar image request per person shown, its URL carrying a SHA-256 hash of that person's trimmed, lowercased email | Block the host. Only the avatar photos are lost: with `person_initials_avatars` off each avatar keeps its generated pattern, and with it on each keeps the person's initials on their colour; the pages otherwise work unchanged. There is no setting to turn the requests off. |
| Embed providers: YouTube (`www.youtube-nocookie.com`), Vimeo (`player.vimeo.com`), Loom (`www.loom.com`), Figma (`embed.figma.com`, `www.figma.com`) and Google (`docs.google.com`) | browser only, with the `artifact_embeds` switch on: a reader who presses Play on a marked video or design loads that provider's player, outside the artifact sandbox, sending the page's origin as the Referer and never the artifact path; a marked Google Sheets or Docs link on a page without live data or form responses loads in the page itself. The provider sees the reader's IP address and the item's ID. The server contacts none of them | Leave the switch off (the default): every marked link then stays an ordinary link. Blocking the hosts in the readers' browsers instead keeps the cards and the inline frames, but the player window or the frame shows the browser's connection error. |
| cdnjs (CodeMirror) | browser, `/admin/prompts` only | No. That editor does not work offline. |
| npm + package index | sandbox image build only | Build elsewhere, ship the image. |
| Node.js downloads (`nodejs.org`, `unofficial-builds.nodejs.org`) | application image build only: the `web` stage's `pnpm install` fetches the Node version pinned in `web/package.json` `devEngines.runtime`, checked against the lockfile's sha256 (the Alpine arm64 build comes from `unofficial-builds.nodejs.org`) | Build the image on a host that reaches both, or use the published image. The frozen install fetches the exact URL recorded in the lockfile, so a Node download mirror does not replace these hosts. Running the image needs neither host. |
| GitHub release assets (`github.com`, `release-assets.githubusercontent.com`) | Pinned Copilot runtime archive and checksum download during both the application image build and sandbox image build, including an application build that uses the default chat engine; conversation execution uses the configured model broker | Build both images on a permitted build host and distribute them through a private registry. Running prebuilt images needs no runtime download. A source build requires these hosts. |
| W3C (`www.w3.org`) | Never by Agnes itself. The sandbox's `pre_tool_use.py` hook does not refuse a command that contains a `www.w3.org` URL, because SVG and XML namespace names are URLs on this host (`http://www.w3.org/2000/svg`) and a chart script contains them as text. A sandbox command reaches the host only where the enforced egress policy allows it | Yes. Nothing needs the host: no program fetches a namespace name. |
| Directory / OAuth endpoints | only for the providers you enable | Use `password`. |
| A workflow owner's run-event receiver (any public HTTPS host the owner sets) | Only with `agent_workflows` on and an owner who set a run-event address in a workflow's Settings: signed `workflow_run.started`, `.waiting` and `.finished` messages for live runs, carrying ids, states, times and counts, never text, outputs, names or emails; sent by the worker's `workflow-event-deliveries` job. Private, loopback and link-local addresses are refused | Yes. Leave `agent_workflows` off, or block outbound HTTPS from the worker except to the receivers you allow; deliveries then fail, retry and stop, and the workflow keeps running. |
| Slack API (`slack.com`), app owner alerts | Only with data apps on, the Slack bot configured and an app owner who added a Slack channel to an app's alerts: one `chat.postMessage` per alert from the API process, carrying the app's name (Slack control characters escaped), the event and a link to the app's page in Agnes, never error text or logs | Leave the Slack bot unconfigured; an owner or an admin can remove the channel from the app's Alerts section. |
| Telegram Bot API (`api.telegram.org`), app owner alerts | Only with data apps on, the Telegram bot configured and an app owner who linked Telegram and turned it on in the app's alerts: a message to that owner's own chat with the app's name, a short error line for a failed deploy or an app error, and a link to the app's page | Leave Telegram unconfigured; the owner turns Telegram off in the app's Alerts section. |
| The package access request webhook (the https host in `access_requests.webhook_url`) | Only with the `package_access_requests` switch on and `access_requests.destination: webhook`: when a reader presses Request access on a data package, the API process posts JSON with the package id, the table ids, the reader's email address, the reader's reason text and the time, signed in `x-agnes-signature` with the vault secret `access_requests/webhook_secret`; at most 3 attempts, every attempt audited. The address must be https and resolve only to public addresses, is re-checked before each attempt and no redirects are followed. The receiver's answer (a request id and an https status link) is stored and shown to the reader | Yes. Leave `access_requests.destination` on `off` (the default); the Request access button then does not appear. |
| The access request form (the https host in `access_requests.url_template`) | Only with the `package_access_requests` switch on and `access_requests.destination: url`: the reader's own browser opens the address in a new tab, with the package slug and id, the table ids, the reader's email address and the reader's reason text filled into it, URL-encoded. The server itself contacts no host | Yes. Leave `access_requests.destination` on `off` (the default). |
| An app owner's alert webhook receiver (any public HTTPS host the owner sets) | Only with data apps on and an owner who added a webhook to an app's alerts: signed messages (`x-agnes-signature`) from the worker process (the Send test button sends from the API process) with the event, the app's slug, name and link, a deployment id, state and trigger, and a reason code, never an email address or error text; at most 3 attempts a minute apart, and the webhook is switched off after 5 failed deliveries in a row. Each send re-checks that the address is HTTPS and resolves only to public addresses and posts to the resolved address | An address in a private, loopback or link-local range is refused when it is added and before every send; owners and admins can remove a webhook. Allow outbound HTTPS from the worker only to the receivers you expect. |
| The public web sites a workflow reads (the hosts bound as `web_domain`) | Only with workflows on (`agent_workflows` or `agent_workflows_engine`) and a workflow whose `web.fetch` step is run: outbound HTTPS on port 443 from the API and worker processes to those hosts, one GET per page plus at most 5 redirects, each to a bound host (at most 50 pages per run), without credentials or cookies. Addresses must be globally reachable (private, loopback, link-local and shared ranges are refused) and a redirect must stay on a bound host | Yes. Leave workflows off (the default), or block outbound HTTPS except to the hosts you allow; the step then fails and the workflow keeps its other steps. |
| The sites an agent's browser opens in its Computer | Only with `computers` and `computer_browser` on and a conversation that runs in a Computer: outbound HTTP and HTTPS from the Computer (the Incus guest, through the host's bridge NAT, or the instance's proxy when one is set) to the sites the agent opens, signed in with the Computer's own browser profile. A Computer with allowed sites set (`agnes computer sites`) opens only those origins; with none set it opens any site | Yes. Leave `computer_browser` off (the default): Computer conversations get no browser. To bound it while on, set each Computer's allowed sites or block the guests' egress at the host or proxy; a refused site fails in the browser and the conversation goes on. |
| Stripe MCP (`mcp.stripe.com`) and OAuth (`access.stripe.com`) | only for a configured Stripe MCP source: discovery, client registration, token exchange and refresh, tool discovery and tool calls; calls use the signed-in user's credential and send the tool's arguments | Leave the Stripe source unconfigured or disabled. |
| Intercom MCP and OAuth (`mcp.intercom.com` for US workspaces, `mcp.eu.intercom.com` for EU workspaces) | only for a configured Intercom MCP source: discovery, client registration, token exchange and refresh, tool discovery and tool calls; calls use the signed-in user's credential and send the tool's arguments | Leave the Intercom source unconfigured or disabled. Allow the host for the selected workspace region only. |
| Salesforce hosted MCP (`api.salesforce.com`) and OAuth (`<my-domain>.my.salesforce.com`, or `<my-domain>.develop.my.salesforce.com` for a Developer Edition org) | only for a configured Salesforce MCP source: discovery, token exchange and refresh, tool discovery and tool calls; calls use the signed-in user's credential and send the tool's arguments | Leave the Salesforce source unconfigured or disabled. Allow your own org's My Domain host only. |
| Snowflake managed MCP (`<account>.snowflakecomputing.com`) | only for a configured Snowflake MCP source: discovery, token exchange and refresh, tool discovery and tool calls against your own account; calls use the signed-in user's credential and send the tool's arguments | Leave the Snowflake source unconfigured or disabled. Allow your own account's host only. |
| Databricks managed MCP (`<workspace>.cloud.databricks.com`) | only for a configured Databricks MCP source: discovery, sign-in, tool discovery and tool calls against your own workspace; calls use the signed-in user's credential and send the tool's arguments | Leave the Databricks source unconfigured or disabled. Allow your own workspace's host only. |
| Google MCP servers (`gmailmcp.googleapis.com`, `calendarmcp.googleapis.com`, `chatmcp.googleapis.com`, `drivemcp.googleapis.com`, `docsmcp.googleapis.com`, `sheetsmcp.googleapis.com`, and BigQuery MCP at `bigquery.googleapis.com/mcp`) and Google OAuth (`accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`) | only for a configured Google MCP source: discovery, token exchange, refresh and revocation (`oauth2.googleapis.com`), Google's sign-in metadata and the person's sign-in redirect (`accounts.google.com`), the token signing keys (`www.googleapis.com`), tool discovery and tool calls; calls use the signed-in user's credential and send the tool's arguments | Leave the Google MCP sources unconfigured or disabled. |
| Google OAuth token endpoint (`oauth2.googleapis.com`) and BigQuery API (`bigquery.googleapis.com`), per person | only with a BigQuery source in `passthrough` enforcement mode: each person's token exchange, refresh and revocation, and their queries | Use `service` mode, or no BigQuery source. |
| Google Workspace (`oauth2.googleapis.com` and `admin.googleapis.com`) | only when Google group sync is configured: by environment variables (keyless, Google Cloud only), or by the admin-managed Google source (`google_group_source` switch, with a service-account key held in the vault, so it also works off Google Cloud): at most one `groups.list` call per active user every 15 minutes, plus a token request when a token is needed | Leave Google group sync unconfigured, or the managed source off; groups are then assigned by an admin. |
| Google Drive API (`www.googleapis.com`) and the Google OAuth token endpoint (`oauth2.googleapis.com`) | only for a Google Drive connection: every sync reads the connected folder's listing and exports each Google Doc as text with the stored service-account key (read-only scope), at most once per connection's schedule (at least 15 minutes apart); the connection test and a key change read the folder's metadata. The document text is stored in the connection's Collection | Do not add a Google Drive connection, or set its schedule to `manual`. The hosts are fixed and cannot be redirected to an internal mirror. |
| Google Drive API (`www.googleapis.com`) and Google OAuth (`oauth2.googleapis.com`) | only for Google Drive with reader access: verifies the identity, complete file listing and accessible revisions of each configured reader, and downloads or exports their files. The OAuth refresh credential is sent only to the token endpoint. | Leave the reader-scoped source unconfigured. |
| Your Confluence Cloud site and its explicitly allowed HTTPS attachment hosts | only for a configured reader's verification or refresh: reads page and attachment inventories, bodies and files. The reader's credentials are sent only to the Confluence site. | Leave the source unconfigured. List other attachment hosts only when the site redirects downloads to them. |
| Your configured Confluence Cloud site (`https://<tenant>.atlassian.net`) and the Atlassian API gateway (`https://api.atlassian.com`) | only for Confluence Cloud with a service account. Agnes checks the Cloud ID at the configured site without credentials. It sends the scoped API token only to the gateway to verify access to the configured space and read its page inventory and current page bodies during sync. Both destinations use HTTPS. | Leave the service-account connection unconfigured. |
| Atlassian sign-in (`auth.atlassian.com`), the Atlassian API gateway (`api.atlassian.com`) and the allowed Confluence Cloud site (`knowledge_import.confluence.allowed_site`) | Only with the `confluence_import` switch on and an admin who connects Confluence for a knowledge import: the admin's browser goes to Atlassian's consent page, and the API and worker processes exchange and refresh the OAuth token (`auth.atlassian.com`), then read the site's spaces, pages, versions, comments, attachments and databases through the gateway or the site with that token or an admin's API token. Credentials go only to these hosts | Yes. Leave `confluence_import` off (the default), or leave `knowledge_import.confluence.allowed_site` empty, which refuses every connection. |
| Your configured HCL Domino REST API HTTPS origin | only for a configured reader's verification or refresh: reads the selected view, documents and attachments with that reader's access token. | Leave the source unconfigured, or allow only the Domino REST API origin configured for it. |
| Claude Enterprise Analytics API (`api.anthropic.com`) | Only with a `claude_enterprise` source connection: the daily sync reads per-person token usage and activity counts with the stored Analytics API key, no prompt content; the connection's key test sends one small request | Do not add the connection. The host is fixed and cannot be redirected to an internal mirror. |
| The signing keys of an identity-aware edge proxy (the host in `mcp_edge_identity.jwks_url`, for Cloudflare Access `<team>.cloudflareaccess.com`) | Only with the `mcp_edge_identity` switch on and a key URL set: the API process fetches the public signing keys over HTTPS, caches them for five minutes and refetches on an unknown key id; and once when an admin saves the `mcp_edge_identity` section. Never the assertion or any user data | Leave the switch off. |
| Your Okta org (`https://<your-okta-domain>`) | only when the Okta group source is turned on; about one token request an hour; one or more API calls per active user every 15 minutes | Leave the group source off. |
| Microsoft Graph (`graph.microsoft.com`) | only when Entra group sync is on (`auth.microsoft.group_sync_enabled` for the `microsoft` provider, `auth.sso.group_sync_enabled` for the `sso` provider's `entra` preset): one `GET /me/transitiveMemberOf` call, paged, per sign-in, with the signed-in user's delegated token | Leave both group-sync switches off; groups are then assigned by an admin. |
| Microsoft Graph (`graph.microsoft.com`) and the Microsoft token endpoint (`login.microsoftonline.com`) | only when the Entra group source is turned on: one token request an hour, and per active user every 15 minutes one user lookup plus one group listing request per 999 groups, all against your own tenant | Leave the group source off. |
| Microsoft Graph (`graph.microsoft.com`), your tenant's SharePoint host (`<tenant>.sharepoint.com`) and the Microsoft token endpoint (`login.microsoftonline.com`) | only for a connected SharePoint source after an admin starts a permission walk: one listing of each connected library per walk, `/permissions` reads of its folders and files with their own permissions, SharePoint REST reads of site groups and role definitions, and every 15 minutes a directory read (`transitiveMemberOf`, `ownedObjects`, the user) of each person whose membership snapshot is due; after a walk, delta reads of each walked library on a change notification or at the latest every 5 minutes, and a full reconcile every `sharepoint.access.reconcile_interval_hours`. An instance Microsoft cannot reach receives no notifications and runs on those 5-minute reads and the reconcile alone (permission freshness is then at most the reconcile interval) | Do not start a permission walk; SharePoint content then keeps the `collection` read model. |
| Microsoft Graph (`graph.microsoft.com`), the Microsoft token endpoint (`login.microsoftonline.com`), the configured SharePoint host and Microsoft file download hosts (`*.files.1drv.com`) | only for SharePoint with reader access: checks the enrolled reader's identity and uses their delegated access to list the approved folder and read file revisions and content. Redirected file downloads use the returned download URL without the reader's bearer token. | Leave the reader-scoped source unconfigured. |
| Your SSO issuer — `login.microsoftonline.com` for the `entra` preset, your Okta org or custom domain for `okta`, whatever issuer you enter for `generic` | only while the external SSO sign-in is configured: the discovery document on the first sign-in and after each config change, the signing keys when they rotate, and one token exchange per sign-in, plus one userinfo request per sign-in for the `okta` and `generic` presets when the ID token carries no `email_verified` claim (Okta's org authorization server never carries it); the admin *Test config* probe fetches the discovery document on demand | Leave the external SSO sign-in unconfigured; the deploy-time providers (`microsoft`, `password`, `email`) do not use it. |
| Your SMTP relay | only if `email` is enabled | Internal relay; invite links print regardless. |
| Your reply mailbox (IMAP host and port 993, TLS with certificate verification) | only when workflows are on (`agent_workflows` or `agent_workflows_engine`) and a workflow reads replies: a read-only login that lists and fetches replies to workflow emails; Agnes never changes or deletes mail. The workflow mail itself goes through your SMTP relay above, which must use TLS when it needs a login | Leave workflows off, or do not set the reply mailbox: no reply is read. |
| OTLP collector, log/metric vendors | only when configured | All off by default. |
| Google Cloud metadata server (`metadata.google.internal`, plain HTTP, never through a proxy) | only on an instance set up for or calling Vertex AI: once per process, at startup when `ai.provider` or `chat.llm.provider` is `vertex`, else on the first Vertex call, two reads (`project/project-id`, then `project/numeric-project-id`) with a one-second timeout, to label Vertex calls with `gcp_project_id` and `gcp_project_number`. Nothing is sent but the request | Nothing to set up. An instance whose `ai.provider` and `chat.llm.provider` are not `vertex` and that never calls Vertex AI never asks. Off Google Cloud the reads fail in the background, never on a request, with no warning logged (how fast depends on your DNS resolver; the one-second timeout covers the connection, not name resolution), and the calls go out without the `gcp_*` labels; the other labels are unchanged. |
| Product-event receiver (`product_events.endpoint`) | only when `product_events.enabled` is on: batches of usage metadata (no content; person ids hashed, or none with `include_person: false`) every `flush_interval_s` from the worker, plus an admin's *Send test* from the API | Leave the switch off (the default). An on-prem instance can instead let its own warehouse pull `GET /api/admin/product-events/export`. |
| Keboola Storage API (`connection.<stack>`) and its import service (`import.<stack>`), same stack, both on a `keboola.com` or `keboola.cloud` host | only when `ops_export.enabled` is on and a Storage token is stored (`ops_export/token` in the vault): once a day (`ops_export.interval_hours`) from the worker, the `ops_*` operating aggregates (30 numbers, plus the instance's version and health, the value and source of every feature switch, and unless `ops_export.include_recent` is off the lists of recent calls and sessions with opaque ids, with the account id of a person only on the spend per person, the per-call list and the daily spend cap refusals; no e-mail address or prompt, message, title, body or query text; plus, only while `product_events` is on with no `product_events.endpoint` and `ops_export.include_product_events` is not turned off, one row per product event with a hashed person id, see `docs/observability.md`), written to the one bucket named in `ops_export.bucket`, every row tagged with the instance's name. HTTPS only, public addresses pinned at connect time, no redirects, no proxy; a table description read, then for the daily tables a delete of that instance's recent days, then a gzipped CSV upload to the import service. The token and the destination are an admin's or the operator's provisioning call's to set; nothing is derived from the host | Leave the switch off (the default), or clear the token (`agnes admin ops-export token clear`, which also writes `enabled: false`; that choice is never overwritten by provisioning). An on-prem instance that never sets a destination sends nothing. |
| Your S3-compatible bucket, or Google Cloud Storage (`storage.googleapis.com`, plus the metadata server for the service account token) | hosted data app files, only with `data_apps.object_store.backend` `s3` and a bucket, or `gcs` and a bucket; the `gcs` backend is for instances on Google Cloud and is not for on-prem use | Use `s3` against an in-network store (MinIO, SeaweedFS), or `local` (files under `${DATA_DIR}/data-apps-files`, nothing leaves the host); off by default. |
| Base JSON-RPC endpoint | Agent Wallet only: the URL an admin stores (`agnes admin wallet rpc set`) for the wallet's network (Base Sepolia, or Base mainnet when `wallet.network: base`), called from the API and worker | The URL must be a public https host (private and internal addresses are refused, so a node inside your network cannot be used). Block the host, or leave the wallet off (`wallet` switch, off by default). |
| x402 merchants | Agent Wallet only: HTTPS services an agent chooses, contacted from the API server | Leave the wallet off. Not restrictable per merchant beyond blocking one. |
| x402 discovery catalog | Agent Wallet only: `GET https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources` (public, no credentials), from the worker, once an hour while the `wallet` switch is on (about 25 requests of up to 1000 entries each per run, at most 200 requests or 15 minutes). Searches (`agnes wallet discover`, `wallet_discover`) read the stored copy and send nothing | `wallet.discovery_url` must be a public https host (private and internal addresses are refused, so an internal mirror cannot be used). Block the host, or leave the wallet off: with the host blocked the sync fails, searches answer from the last copy (or, if there never was one, `503 discovery_unavailable`, or `404 wallet_disabled` with the wallet off) and nothing else is affected. |
| Purchased Access merchant (Apify) | Agent Wallet only: `https://agi.apify.com` (purchase and prepaid-balance reads) and `https://mcp.apify.com` (tool calls), from the API server and worker, and only when an access is bought, called or its balance polled. HTTPS only, public addresses pinned at connect time, no redirects | Block both hosts, or leave the wallet off (`wallet` switch); existing accesses then answer `upstream_error` or `destination_refused` and a balance shows `unknown`. The hosts are fixed by Agnes's reviewed Access Adapter, not by instance configuration. |
| Model provider (intent check) | Agent Wallet only, once per purchase | Set `wallet.intent_check_enabled: false`, or point the `ai:` block at an internal provider. |
| Google Gemini Live (`generativelanguage.googleapis.com`, WebSocket) | Voice calls only, from the gateway-role process, for the length of every call: the caller's audio, the agent's instruction text (including an Instruction Artifact's content) and the conversation, from which Gemini returns audio and the transcript. The API key travels in a request header, never in the URL. Processing location and retention follow Google's Gemini API terms for paid services, which the operator accepts with the key: Google does not use paid-tier prompts and responses to improve its products, keeps them for a limited period to detect abuse, and offers no regional pinning on this API. Confirm the current terms before turning it on | Leave the `voice_calls` switch off, or store no Gemini key: with `voice.enabled` and no key the Call button is hidden and every voice route answers `503 voice_not_configured`. There is no on-prem speech model in this release. |
| Microsoft Bot Framework (`login.botframework.com`, `login.microsoftonline.com`, `smba.trafficmanager.net`, and the Bot Framework Connector connecting in) | Only with the Teams bot configured. Agnes fetches Microsoft's public signing keys from `login.botframework.com` to check each inbound request, gets an access token from `login.microsoftonline.com` with the bot's app ID and app password, and posts its replies to `smba.trafficmanager.net`: the binding link for a person whose Teams account is not linked, and the chat answers for one who is. Inbound, the Bot Framework Connector must reach `<public-url>/api/teams/messages`, carrying what people write to the bot in Teams; publishing that one path is enough, and every request on it must carry a valid Bot Framework token | Leave the Teams bot unconfigured: the path answers 503 and nothing is sent to Microsoft. A private-network-only instance cannot serve the Teams bot. |
| Google Chat API and Admin SDK (`chat.googleapis.com`, `admin.googleapis.com`, `oauth2.googleapis.com`) | Only with the `google_chat_notifications` switch on and the service account key stored. Agnes gets an access token for its service account, looks a person up in the Workspace directory by email, finds the Chat app's direct message with them and posts the notification text there. Outbound only; nothing connects in, and the Pub/Sub topic the Chat app needs is never read | Leave the `google_chat_notifications` switch off (the default): nothing is sent to Google. |
| Twilio (`api.twilio.com`, and Twilio's Media Streams connecting in) | Phone calls only: Twilio carries the call audio between the phone network and this instance, and sees the caller's and the dialled number. Agnes calls `api.twilio.com` to place each Phone Enrolment call (the code is read to the person by Twilio's text-to-speech) and to hang up a call whose gateway was lost. Only with workflows on (`agent_workflows` or `agent_workflows_engine`) and a workflow that has a `phone.call` step, Agnes also calls the Twilio REST API (`POST /Calls` to place an approved workflow call, `GET /Calls/{sid}` to read its status, duration and price, and a hang-up when the run is cancelled or the call times out), and the call's text-to-speech opening is played by Twilio; Twilio's status callbacks for such a call reach `/api/voice/twilio/status`, and the speech callback that opens it reaches `/api/voice/twilio/outbound/opening`, each with a one-off correlation in the query string. Inbound, Twilio must reach `<public-url>/api/voice/twilio/incoming`, `/api/voice/twilio/status`, `/api/voice/twilio/outbound/opening` and the `wss://` stream, so the instance's public origin has to be reachable from the internet. Agnes asks for no recording; Twilio keeps its own call logs (numbers, times, durations) under the account's retention settings | Store no Twilio credentials and assign no agent a number: browser calls keep working, phone calls and Phone Enrolment answer `503 voice_not_configured`; leave workflows off and no outbound call is ever placed. A private-network-only instance cannot take phone calls. |
| Apple Push Notification service (`api.push.apple.com`, and `api.sandbox.push.apple.com` for development builds), over HTTP/2 | Push notifications to the Agnes iPhone app only: from the worker, one request per alert when an answer is ready, an approval or question is waiting or an Inbox notification arrives, for each registered iPhone. The request carries the device token, the app's bundle ID, the agent's name, a fixed line ("Answered", "Needs your approval" or "Needs your answer") the title of the conversation, artifact or workflow when the recipient can open it, and the app-icon badge number (the recipient's count of new Needs you items, an integer), never message content or the Inbox item's own text; it is signed with the push key stored in the vault. Apple sees the device token, the bundle ID, the badge number and the time | Leave the `push_notifications` switch off (the default), or remove the push signing keys (`agnes admin push-secret clear`). Not redirectable: there is no proxy or self-hosted alternative to Apple's service. |
| Apple speech services, from the person's iPhone, not from this instance | Dictation in the iPhone app only. Nothing goes from the Agnes server. On iOS 26 or later the phone downloads Apple's on-device speech model for the chosen dictation language (Czech or English) the first time someone dictates in it. When the phone cannot recognise that language on the device, the app asks once per language; only after the person agrees, the dictated audio goes from the phone to Apple's server speech recognition. The app keeps no audio, and nothing is sent to Agnes until the person presses Send | Not controlled by this instance: the person declines server recognition in the app (or turns it off in More), or the device's management profile blocks dictation. Your network sees only the phone's own traffic to Apple. |

**No telemetry, no phone-home, no licence check.** The application ships no
vendor observability agent, no usage beacon and no licence validation; the only
optional outbound telemetry is OTLP traces, product-event reporting (`product_events`) and the ops export, all
off unless you set an endpoint. The ops export (`ops_export`) also carries operating numbers: it pushes
them once a day to a Keboola Storage bucket (see the row above) and is off by default.
Logging's no-cloud posture is one structured JSON line per event on stdout,
read with `docker logs` — there is no separate sink to configure.

---

## Appendix B — Deliberate omissions from this path

Things the managed path provides that you now own:

- **Backups.** Nothing snapshots your disk, and the irreplaceable material is
  **not all under `/data`**. Escrow `/opt/agnes/.env` (it holds
  `AGNES_VAULT_KEY`, `JWT_SECRET_KEY`, `SESSION_SECRET` and the Postgres
  password) and `config/instance.yaml` separately from the data backup — losing
  the vault key alone makes the database's stored secrets undecryptable no matter
  how good the dump is. For Postgres take a logical dump (`pg_dump -Fc`) and
  rehearse `pg_restore`; **exclude the live `/data/postgres` directory from an
  ordinary file-level backup**, since copying a running cluster's files is not a
  consistent backup — back it up that way only from a cold copy or a filesystem
  snapshot. Also include `/data/state/certs/`. Then run the restore test in
  check 12 and assert on real rows, not on `/api/health`.
- **Artifact blobs.** With Artifacts enabled, back up the object store together
  with the dump: the `artifacts.object_store.root` directory (`local`) or
  SeaweedFS's data directory, taken in the order given under *Backups and
  restore* (job runners stopped or clear of the 05:45 tick, then dump, then
  copy), plus the SeaweedFS overlay and its key file. Restore-check by opening
  one artifact. See [Artifacts](#artifacts).
- **Scout Runs.** Hosted Scout Runs (`scout_runtime`) need the docker chat
  provider and the `scout` sandbox image, which you build from
  `app/initial_workspace_default/docker-sandbox/Dockerfile.scout` next to the
  chat sandbox image (see `docs/cloud-chat.md` → *Sandbox templates*). They add
  no outbound destination: the repository is served from your own data disk.
- **The Microsoft Teams bot on a private-network-only instance.** The Bot
  Framework Connector calls the bot from Microsoft's cloud, so the instance
  must publish `/api/teams/messages` to the internet and reach
  `login.botframework.com`, `login.microsoftonline.com` and
  `smba.trafficmanager.net` (Appendix A). With no inbound path from the
  internet, do not set up the Teams bot; people use web chat or another
  surface instead.
- **Uptime monitoring and alerting.** Point any external prober at
  `/api/health`; use `/api/health/detailed` with a Bearer token for
  service-level detail.
- **TLS rotation timer.** See Phase 4.
- **Postgres and container sizing.** See Phase 2.
- **The watchdog and DB-backup systemd units.** These ship with the Terraform
  module, not with the compose path, and their scripts are cloud-agnostic —
  worth lifting rather than rewriting. The DB-backup script needs GNU coreutils
  8.31 or newer on the host.
- **An object store.** None is bundled. Artifacts use local disk or a store
  you run (the [SeaweedFS overlay](#artifacts) is documented, not shipped), and
  there is no object versioning as on the GCP bucket.
- **Voice calls to agents.** Off until an admin turns on the `voice_calls`
  switch and stores a Gemini API key (and, for phone calls, Twilio
  credentials) through `agnes admin voice-secret set`. Without them the Call
  button is hidden, phone numbers cannot be verified, and the API answers
  `503 voice_not_configured`, never a 500. The speech model and the telephone
  carrier are third-party services (Appendix A); no self-hosted alternative
  ships. Postgres app-state only.
- **Push notifications to the iPhone app.** Unavailable until an operator
  signs an iPhone build with a bundle ID of their own, creates an Apple Push
  Notification service key for it, sets the team ID, the bundle ID and the key
  IDs in `/admin/server-config` (`push.apns`), stores the key from its file with
  `agnes admin push-secret set production --value-stdin < /path/to/apns-key.p8`
  (and `sandbox` for Debug builds) and turns on the `push_notifications` switch. The iPhone
  build Keboola distributes carries a bundle ID that only its own signing keys
  can push to, so an instance that does not build and sign its own iPhone app
  has no push. Without all of that the feature is off: no push notification is queued, the
  device registration answers `503 push_not_enabled`, and nothing is sent to
  Apple (Appendix A). Postgres app-state only.
- **Infrastructure as code.** The compose path is a documented sequence, not a
  reproducible artifact. The upstream Terraform module targets one specific
  cloud; porting it is mostly mechanical — the secret fetch, the registry
  auth, one disk-device path and a metadata lookup — because the bootstrap
  script is otherwise portable Linux, Docker and systemd, and everything under
  `scripts/ops/` already is.
