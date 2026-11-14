# Local Development

Single source of truth for working on Agnes against `localhost`. Covers the dev-mode auth bypass, mocked Google Workspace groups, what isn't mocked, and the safety rails that keep the dev shortcuts off production.

## TL;DR

```bash
make local-dev
```

Then open <http://localhost:8000>. You land on `/dashboard` already logged in as `dev@localhost` (role `admin`). No login screen, no `.env` file, no SMTP, no GCP project — just code.

On Windows (or anywhere GNU Make / bash aren't available), `scripts\run-local-dev.ps1` is the feature-equivalent sibling — same compose stack, same `LOCAL_DEV_GROUPS` default. Verified on Docker Desktop for Windows.

```powershell
.\scripts\run-local-dev.ps1            # up — reuses existing image (auto-builds first run)
.\scripts\run-local-dev.ps1 -Build     # up --build — after pyproject.toml / Dockerfile changes
.\scripts\run-local-dev.ps1 down       # stop + remove containers (data volume preserved)
.\scripts\run-local-dev.ps1 logs       # tail logs
```

What `make local-dev` actually does:

- Stacks three Compose files: `docker-compose.yml` (base) + `docker-compose.dev.yml` (hot-reload + source bind mount) + `docker-compose.local-dev.yml` (LOCAL_DEV_MODE overlay).
- Seeds `LOCAL_DEV_GROUPS` with a sensible default (engineers + admins on `example.com`); today that value is only validated and echoed in the startup banner — see *Groups in dev mode* below.
- Touches an empty `.env` if missing — Compose validates `env_file:` paths even for services that never start, and the local-dev overlay drops the env-file requirement for the services that do.

`make local-dev-down` stops the stack; `make local-dev-logs` tails it.

## What `LOCAL_DEV_MODE=1` actually bypasses

The local-dev overlay sets `LOCAL_DEV_MODE=1`, which flips four switches:

1. **Auth bypass.** `app/auth/dependencies.py::get_current_user` short-circuits to a seeded admin user (`dev@localhost` by default; override via `LOCAL_DEV_USER_EMAIL`) before any token check runs. Every protected route — REST and HTML — auto-authenticates.
2. **Magic-link emails skip SMTP.** When the email-link auth provider is exercised in dev, the link is logged to stderr and returned in the response body instead of sent over wire. No mail server, no inbox.
3. **Secrets self-seed.** `JWT_SECRET_KEY` and `SESSION_SECRET` auto-generate into `/data/state/` on first boot if not provided. You don't need to manage them manually.
4. **No `.env` requirement.** The overlay declares `env_file: []` on the affected services, so the project-level `.env` doesn't need to exist. Everything dev-relevant is inline in `docker-compose.local-dev.yml`.

A loud warning banner is logged at startup when `LOCAL_DEV_MODE=1`:

```
============================================================
LOCAL_DEV_MODE is ON — authentication is bypassed.
All requests auto-authenticate as: dev@localhost
LOCAL_DEV_GROUPS: mocking 2 group(s) into session: local-dev-engineers@example.com, local-dev-admins@example.com
NEVER enable this in a deployment reachable from the internet.
============================================================
```

If you don't see that banner at boot, dev mode isn't on — check `LOCAL_DEV_MODE=1` made it into the container's env.

## Groups in dev mode

Group membership is not mocked. The dev user (`dev@localhost`, or
`LOCAL_DEV_USER_EMAIL`) is seeded at startup by `app/main.py` and made an
`Admin`, so every group-gated code path answers as an admin. Memberships for
any other user come from `user_group_members` exactly as in production — the
OAuth callback writes them via `app/auth/group_sync.py`, and `/settings/profile`
lists those rows. To exercise a *non-admin* group path in dev, add a group
and members with `agnes admin group …` (or `/admin/access`) and use
`/admin/view-as` to browse as that user.

`LOCAL_DEV_GROUPS` still exists but does less than its name suggests: it is a
JSON array of `{id, name}` objects that `app/auth/dependencies.py::get_local_dev_groups`
parses and that `app/main.py` validates and prints in the startup banner —
nothing else reads it. Malformed input is logged at `WARNING` and treated as
empty, so it can never break the dev flow:

```bash
export LOCAL_DEV_GROUPS='[{"id":"engineers@example.com","name":"Engineering"}]'
LOCAL_DEV_GROUPS= make local-dev   # empty — the banner just omits the groups line
```

## Browser smoke test: a synthetic custom group

Use an isolated checkout at the commit you want to verify, not a shared or
customer database. Follow the [real-app verification guide](../.claude/skills/verify-agnes-app/SKILL.md)
for the repository Python environment, pinned pnpm/corepack and PostgreSQL
tools on `PATH`. From the repository root, with the environment activated:

```bash
.claude/skills/verify-agnes-app/scripts/launch.sh
```

Keep it running in one terminal. The launcher builds the actual frontend
(`pnpm install --frozen-lockfile && pnpm build` in `web/`), initializes a
private PostgreSQL cluster, migrates it to head and starts the real backend
at `http://127.0.0.1:9100` with the local `dev@localhost` admin persona.
Do not skip the web build or point this check at an existing database.
In a second terminal at the same checkout, run:

```bash
.claude/skills/verify-agnes-app/scripts/doctor.sh
```

Require `doctor: OK`, schema at head and user `dev@localhost` before driving
the browser. Use the same `AGNES_VERIFY_PORT` on all helpers if overriding
the default port; the verification guide explains parallel runs.

1. Open `/admin/access` on that local instance (the Admin rail's **Access**
   page). In **By group**, click the plus button named **New group** beside
   **Groups**.
2. In the **New group** dialog, fill **Name** with a unique synthetic name,
   for example `teag-1586-smoke`, and **Description** with
   `Synthetic local group persistence smoke test.` Capture the filled form.
   This dialog exposes no ownership fields; leave defaults unchanged.
3. Click **Create group** exactly once. The new group opens at
   `/admin/access?open=<id>` and the toast says `teag-1586-smoke created`.
   Its name and description appear with **0 members** and **0 grants**;
   the members empty state says **Nobody yet. Add people above.** Do not
   add members or grants.
4. Reload the page and locate or reopen that same group. Confirm its name,
   description and zero member/grant counts remain, and capture the result.
   In the same browser, open `/api/admin/groups` (a read-only GET). Retain
   the response and match the group's `id` to the `open` URL, its `name` and
   `description` to the inputs, `origin` to `custom`, `is_system` to `false`,
   `created_by` to `dev@localhost`, `member_count` and `grant_count` to `0`,
   and `owner_id` to `null`. Return to the group page for a final screenshot.

Keep screenshots and the API response with the tested commit and browser
steps; a creation toast alone is not persistence proof. This check uses only
synthetic local data, no provider sign-in, LLM call or production environment.
Stop the launcher and run `.claude/skills/verify-agnes-app/scripts/cleanup.sh`
when finished; the helper deletes disposable state but keeps evidence.

## What's NOT mocked

`LOCAL_DEV_MODE` is intentionally narrow. These still need real configuration if you exercise them:

- **Workspace group sync.** No Google/Microsoft Graph call ever fires in dev — there is no OAuth callback to trigger it, and `LOCAL_DEV_GROUPS` does not stand in for it (see above). To debug the real Google call, use `scripts/debug/probe_google_groups.py` against a real OAuth token.
- **Real OAuth round-trip.** Google login button is hidden / no-op in dev mode. To test the full OAuth flow, follow `docs/auth-google-oauth.md` (or `docs/auth-microsoft-oauth.md` for Entra ID) and unset `LOCAL_DEV_MODE`.
- **Admin Workspace permissions.** Nothing in dev mode grants access outside Agnes; the dev user's admin authority exists only inside this instance.
- **PAT (Personal Access Token) flow.** PATs work normally in dev mode; the dev bypass only short-circuits cookie/session auth. Token-bearer requests still hit the JWT validation path.

## Security model

`LOCAL_DEV_MODE=1` is a footgun by design — every protected route auto-authenticates as admin without any check. The codebase has these rails to keep it from leaking into prod:

- **`docker-compose.local-dev.yml` is a separate overlay**, never stacked into `docker-compose.prod.yml`. Production deployments never see it.
- **The startup banner is loud and unmissable** — `WARNING` level, repeated 60-character separator. Anyone reading container logs at startup will spot it immediately.
- **`is_local_dev_mode()` reads `os.environ` fresh on every call** — no startup-time cache that could be poisoned.
- **`LOCAL_DEV_GROUPS` is read only inside the `if is_local_dev_mode():` startup block** in `app/main.py`. Setting it without `LOCAL_DEV_MODE=1` does nothing.

If you ever see the dev banner in a real deployment's logs, treat it as a P0 incident: the auth boundary is gone.

## Cross-links

- [`docs/auth-groups.md`](auth-groups.md) — production Google Workspace groups: GCP setup checklist, the `security` label gotcha, debugging the real Cloud Identity call.
- [`docs/auth-google-oauth.md`](auth-google-oauth.md) — full Google OAuth setup for non-dev environments (client ID, scopes, redirect URIs).
- [`docs/auth-microsoft-oauth.md`](auth-microsoft-oauth.md) — Microsoft Entra ID OAuth setup, single-tenant enforcement, and the guest-account trust model.
- [`docs/QUICKSTART.md`](QUICKSTART.md) — first-time setup for a real (non-dev) instance.
- [`CLAUDE.md`](../CLAUDE.md) — the hard rules for changing this repository and a map to where each area's rules live.
