# Session telemetry client setup — design

Status: decision 1 (minting route) approved 2026-10-04; the rest proposed. Second of three specs for session telemetry:

1. [Session telemetry ingest](2026-10-03-session-telemetry-ingest-design.md): the endpoint, the store, the projection.
2. **Client setup** (this document): how a person's Claude Code and Codex start sending to it.
3. [Session store consolidation](2026-10-03-session-store-consolidation-design.md): later.

## Problem

The ingest endpoint receives nothing until each client is configured. Claude
Code needs about a dozen environment variables and Codex needs an `[otel]`
table in its config file. Both also need a token. Two kinds of machines have
to be covered:

- **A person's own machine** with the Agnes CLI. The person runs one command.
- **A managed machine**, where an administrator distributes settings through
  MDM. Nobody runs a command on it.

## Goals

- `agnes telemetry enable` configures both installed clients for the signed-in
  person in one step. `agnes telemetry status` shows what is configured, and
  `agnes telemetry disable` removes exactly what `enable` wrote.
- No telemetry token is written into Claude Code's settings.
- The configuration survives client updates, because `agnes update` puts it
  back the way it puts back the Agnes hooks.
- An administrator guide gives the exact files and keys for MDM, for both a
  per-person token and a shared token.

## Decisions

1. **Minting.** `POST /auth/tokens/telemetry` mints a `telemetry`-scoped token
   for the caller.
   - It accepts the CLI's own login token (a PAT), unlike `POST /auth/tokens`,
     which is limited to interactive sessions.
   - It mints only this scope, without an expiry, named `telemetry · <device>`.
   - It is audited as `token.create`, with `scope: telemetry` in the params.
   - A second call for the same device name revokes the previous token of that
     name.
   - The narrow scope is what makes it safe to mint from a PAT: the new token
     can only send telemetry.
2. **Claude Code holds no secret.** Its user settings get the telemetry
   variables in the `env` block, plus `otelHeadersHelper` set to
   `agnes telemetry headers`. That command prints
   `{"Authorization": "Bearer <telemetry token>"}`, reading the token from the
   Agnes config directory (file mode `0600`). Measured on 2026-10-02: Claude
   Code calls the helper from user settings.
3. **Codex holds the token in its config file.**
   - Codex reads OTLP headers from `otel.exporter.otlp-http.headers` in
     `~/.codex/config.toml`, or from `OTEL_EXPORTER_OTLP_HEADERS`. It has no
     helper for these headers.
   - `enable` therefore writes the header into `config.toml` and sets the
     file's mode to `0600`.
   - The token can only send telemetry, and the person can revoke it.
4. **Ownership.** `enable` records exactly the keys and tables it wrote in
   `config.yaml` under `telemetry_grant`, the same way the Codex CLI-access
   grant is recorded. `disable` removes only those, and only while their values
   are still the ones Agnes wrote. A value the person has since edited is left
   in place and reported.
5. **Content is on.** The prompt, answer and tool-content flags are enabled,
   because the purpose of the feature is the conversation. `status` says so in
   plain words.
6. **Profiles.** Like `agnes global`, the Codex part follows only the default
   CLI profile, because `config.toml` is shared across profiles.
7. **Convergence.** `agnes update` gets a `telemetry` step, gated on
   `telemetry_enabled: true` in `config.yaml`. The step puts back any missing
   key and never overwrites a key the person changed.
8. **Managed machines.**
   - Claude Code reads machine-wide `managed-settings.json`. That file carries
     the same `env` block, with either:
     - `OTEL_EXPORTER_OTLP_HEADERS` holding a shared service-account token plus
       `OTEL_RESOURCE_ATTRIBUTES=agnes.user=<company e-mail>`, or
     - per-person tokens placed by the MDM.
   - Codex gets the `[otel]` table in the config file the MDM manages.
   - The guide states which variant attributes sessions as claimed and which as
     verified.

## What gets written

Claude Code, `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`):

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://<your-host>/api/otlp",
    "OTEL_LOG_USER_PROMPTS": "1",
    "OTEL_LOG_ASSISTANT_RESPONSES": "1",
    "OTEL_LOG_TOOL_DETAILS": "1",
    "OTEL_LOG_TOOL_CONTENT": "1"
  },
  "otelHeadersHelper": "<agnes binary> telemetry headers"
}
```

Codex, `~/.codex/config.toml`:

```toml
[otel]
log_user_prompt = true
log_agent_responses = true

[otel.exporter.otlp-http]
endpoint = "https://<your-host>/api/otlp/v1/logs"
protocol = "binary"
headers = { "Authorization" = "Bearer <telemetry token>" }
```

The Codex trace exporter stays off. A trivial session produced 1,390 spans.

## Commands

| Command | Does |
|---|---|
| `agnes telemetry enable [--client claude-code\|codex ...] [--json]` | mints a token if none is stored, writes both clients (or the named ones), records the grant, sets `telemetry_enabled` |
| `agnes telemetry status [--json]` | per client: configured / missing / changed by you / not installed; the endpoint; whether content is sent; the token's name and when it was minted (never the token) |
| `agnes telemetry disable [--client ...] [--json]` | removes what was written, revokes the token (`DELETE /auth/tokens/{id}`), clears the flag; a partial removal leaves the flag set and exits 1 |
| `agnes telemetry headers` | prints the header JSON for Claude Code's helper; exits 1 with `{}` and a message on stderr when no token is stored |

A client that is not installed is reported as `not installed` and skipped. It
is never silently left out.

## Errors

- **Not signed in.** The command says so and points to `agnes auth login`.
- **Server on DuckDB app state.** The mint call answers `501`; `enable` reports
  that this server does not support session telemetry and writes nothing.
- **Unreadable `settings.json` or `config.toml`.** The file is left untouched
  and reported, with the path.
- **A key already set to another value.** It is reported as `changed by you`
  and not overwritten unless `--force` is given.

## Testing

- **Writers.** Round trip on a temporary HOME with existing user settings and
  an existing `config.toml` that has comments and other tables. Enable then
  disable restores the files byte for byte, apart from the file mode Codex's
  file gets.
- **Edited keys.** A key edited after `enable` survives `disable` and `update`.
- **Helper.** `agnes telemetry headers` prints the stored token. When the
  stored server differs from the configured one, it exits 1.
- **Server.** The mint route admits a PAT, mints only the `telemetry` scope,
  never expires, and revokes the previous token of the same device name. It is
  audited.
- **Live.** `enable` on a machine with both clients installed, then one real
  session each. Both appear in `agnes admin telemetry ingest-status`.

## Not in this spec

- Windows-specific helper quoting. The helper command is written with the
  resolved binary path; a path with spaces on Windows is a known gap, verified
  during the live check.
- A web page for minting the token. The existing token page can show
  `telemetry` tokens; making it mint them is not needed for the CLI or the MDM
  path.
