> Companion: [docs/PLATFORM_SETUP.md](./PLATFORM_SETUP.md) is the day-2 operator playbook — marketplaces, scheduler cadence, telemetry, privacy posture, daily routine. It complements this doc rather than replacing it.

# Headless / CI usage

For unattended clients (CI, cron, Claude Code), authenticate with a Personal Access Token (PAT) rather than an interactive session.

## Create a PAT

**Via UI:** sign in, open `/settings/api`, create a token. Copy the raw value — it is shown exactly once.

**Via CLI (requires an interactive session):**

```bash
agnes auth token create --name "github-actions" --ttl 365d --raw
```

The `--raw` flag prints only the token, suitable for piping into a secret store.

## Use the PAT

Set the `AGNES_TOKEN` env var:

```bash
export AGNES_TOKEN=<your-token>
agnes query "SELECT 1"
```

### GitHub Actions example

```yaml
- name: Sync data
  env:
    AGNES_TOKEN: ${{ secrets.AGNES_TOKEN }}
    AGNES_SERVER: https://agnes.example.com
    # Required on a fresh runner: `agnes pull` refuses to download into a
    # directory that is not a workspace, and a runner has none. Naming the
    # target explicitly is what turns the refusal into a scaffold.
    AGNES_LOCAL_DIR: ${{ github.workspace }}/agnes-data
  run: |
    # Download via the unversioned /cli/download endpoint (-OJ honours
    # Content-Disposition, saving the real PEP-427 filename) rather than a
    # version-pinned /cli/wheel/<name> URL — the pinned form 404s if the
    # server upgrades between when this workflow was authored and when it
    # runs.
    curl -fsSL -OJ "$AGNES_SERVER/cli/download"
    WHEEL=$(ls agnes_the_ai_analyst-*.whl)
    uv tool install "$WHEEL"
    agnes pull
```

`agnes pull --workspace <dir>` is the per-invocation equivalent of
`AGNES_LOCAL_DIR`, for pipelines that sync more than one workspace.

Without either, `agnes pull` exits 1 with
`Error: not in an Agnes workspace. Run 'agnes init' first, or pass
--workspace <dir> / set AGNES_LOCAL_DIR`. That is deliberate: an analyst standing in an
unrelated repository should not have a `server/parquet` + `user/duckdb`
tree scaffolded into it. CI is the case that wants the scaffold, so CI
says where.

## Revoke

```bash
agnes auth token list
agnes auth token revoke <id|prefix|name>
```

A name or prefix matches only tokens that are not revoked yet. When it
matches more than one, as repeated `agnes auth login` runs on one host do, the
command revokes nothing and lists the candidates; pass the id instead.

Or from `/settings/api` → Revoke.

## Renewal (interactive analysts)

`agnes auth login` (the browser loopback flow, not this doc's headless
`--ttl` path) mints a 90-day PAT. Rather than a refresh-token grant, the CLI
proactively reminds analysts to re-mint before that PAT expires: any
non-quiet command prints a one-line stderr nudge once the stored token is
within `AGNES_TOKEN_RENEW_DAYS` (default 7; `0` disables) of `exp`, at most
once per day. `agnes auth whoami` always shows the current status
(`Token: valid until <date> (<N> days)`). Renew by simply re-running:

```bash
agnes auth login
```

which overwrites the stored token in place. Renewal needs no `--server`
because the workspace's config already names one; on a machine that has never
been initialized, pass `--server https://<your-host>` (login refuses rather
than guessing a local instance). See [`docs/RBAC.md`](./RBAC.md#pat-lifetime--renewal)
for the rationale behind this model over a refresh-token grant.

For unattended/headless clients using `--ttl`-minted PATs (this doc's main
path), there is no nudge — rotate on your own schedule (CI secret rotation,
cron) since there's no interactive terminal to print a warning to.

## Checking sign-in state: `status` vs `whoami`

`agnes auth status [--json]` answers one narrow question — is this machine
signed in, as which account, until when — and never fails on a "no" answer
(exit code 0 either way, spec §5.8):

```bash
agnes auth status --json
# {"signed_in": true, "credential": "user_pat", "account_id": "u_123",
#  "instance_id": "i_1", "expires_at": "2026-12-01T00:00:00+00:00",
#  "verified": true}
```

`verified` is `true` when the server accepted the stored token on this call,
`false` when it rejected it (`signed_in` is then `false` too), and `null` when
the server could not be reached, so the token is only stored, not verified.

`agnes onboard --json` and `--yes` never prompt in the terminal. When a sign-in
is needed, the browser flow still opens and waits up to `--login-timeout`. With
`--no-browser` and no credential at all it prints the URL and waits up to
`--login-timeout`; with a saved token the server rejected, `--no-browser` makes
onboard exit 1 with the `auth` step failed.

Reach for `agnes auth whoami [--json]` instead when you need the fuller
identity payload (name, features, onboarding journey) or want a non-zero
exit when the stored credential is rejected — `whoami` surfaces that
rejection as a typed error, one of `{"error": "not_signed_in"}` (no
credential sent at all), `{"error": "credential_expired"}` (revoked,
expired, or otherwise fixed by running `agnes auth login` again; the
`message` field names the server's reason when it gives one), or
`{"error": "credential_rejected"}` (a structural refusal — a wrong-surface
agent PAT, a deactivated account — where re-running `agnes auth login`
would fail again identically; the `message` field carries the server's own
explanation instead of a generic "expired" claim). Every Agnes CLI command
shares this vocabulary: `cli/auth_errors.py` is the one place a 401 becomes
one of these three codes, raised directly by the shared HTTP client for
every command, not only `auth`/`library`/`chat`.

## Signing out

```bash
agnes auth logout [--json]
```

Local-first: the locally stored token is cleared immediately, and only then
does the CLI best-effort revoke it on the server (only possible for a token
this server still recognizes — the `--json` body's `server_token_revoked`
field says whether that succeeded). This order means an interrupted or
offline revoke never leaves the machine still signed in locally:

```json
{"signed_out": true, "server_token_revoked": true}
```

A failed server-side revoke never blocks the local sign-out; it only means
the CLI could not confirm the token is unusable server-side before its
natural expiry.
