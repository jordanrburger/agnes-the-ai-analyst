# Session telemetry on managed machines

How an administrator points Claude Code and Codex on managed machines (MDM,
configuration management), and Claude Cowork for a whole Claude organization,
at an Agnes server so their sessions arrive as telemetry. Individuals do this with `agnes telemetry enable`
([user page](../app/user_docs/session-telemetry.md)); this page is for fleets.

## What gets sent

Prompts, assistant answers, tool calls with their content, and token counts.
Admins of the instance can read them in the session overviews (the Activity
center and the admin Sessions pages). Tell people before you roll it out.

## Endpoints

| Client | Endpoint |
|---|---|
| Claude Code | `<server>/api/otlp` (the OTLP base; the client appends the signal paths) |
| Codex | `<server>/api/otlp/v1/logs` (Codex needs the full logs path) |
| Claude Cowork | `<server>/api/otlp` (the OTLP base; see [Claude Cowork](#claude-cowork-organization-monitoring)) |

All of them authenticate with `Authorization: Bearer <telemetry token>`. The
server accepts OTLP over HTTP in protobuf only; a JSON export is refused with
`415`.

## Which token

A **telemetry token** is accepted by the telemetry endpoint only. It is the
only token kind that may never expire, and a service-account token does so only
when it is minted with `"expires_in_days": null`; without that field the
default lifetime is 90 days.

| Token | How it is minted | Attribution |
|---|---|---|
| Per person | `agnes telemetry enable` (or `POST /auth/tokens/telemetry` with the CLI login) | the owner is `verified`: the token identifies the account |
| Shared, service account | an admin mints it on the Users page: service account → Mint token → kind Session telemetry (alternative: `POST /api/admin/service-accounts/{id}/tokens` with `{"name": "...", "scope": "telemetry", "expires_in_days": null}` from an interactive admin session; `agnes admin service-account token` has no scope option, so it mints an ordinary expiring token) | see below |

A per-person token cannot be baked into an MDM profile that is identical on
every machine, which is why fleets use a shared service-account token or let
each person run `agnes telemetry enable`.

### Attribution with a shared token

- With `OTEL_RESOURCE_ATTRIBUTES=agnes.user=<company e-mail>` set per user,
  the server reads the resource attribute `agnes.user` and the owner is
  `claimed`. Both Claude Code and Codex were confirmed to send it (2026-10-06).
  A claimed owner is replaced when the person's own token or an upload arrives.
- Without that attribute the server falls back to the e-mail the client puts
  on its own events (`user.email`; for Claude Code that is the e-mail of the
  Claude account the person signed in with). When it matches an active Agnes
  account, the owner is `claimed` the same way.
- Without either, the session is `unassigned` until an admin assigns the
  client identity it arrived with:

  ```bash
  agnes admin telemetry ingest-status
  agnes admin telemetry identities --unassigned
  agnes admin telemetry assign <identity-id> person@example.com
  agnes admin telemetry unassign <identity-id>
  ```

  Assigning moves the identity's existing sessions to that account.
  With the `telemetry_identity_hints` switch on, `identities` prints a
  `hint` under an identity whose sessions sent a `user.email` or
  `agnes.user` that matched no account, and
  `agnes admin telemetry claims <identity-id>` shows what the batches of its
  latest 100 sessions from the last 7 days sent. `agnes admin sessions list --identity <identity-id>`
  lists its sessions. A hint never attributes a session.
- Only `agnes.user` and `user.email` are read for attribution. The one other
  resource attribute read is `os.type`, kept on the session as `os_type`
  (`darwin`, `linux`, `windows`) so a rollout that misbehaves on one platform
  can be checked from the session overviews. There is no device attribute.
- **Claude desktop app, Code tab.** The desktop app starts its bundled Claude
  Code with its own `OTEL_SERVICE_NAME=claude-code-desktop` and
  `OTEL_RESOURCE_ATTRIBUTES`, and settings cannot override either (measured on
  2026-10-08). The server accepts `claude-code-desktop` as Claude Code, but an
  `agnes.user` set through managed settings never arrives from the Code tab,
  so those sessions are attributed through `user.email` or by an admin.

## Claude Code: machine-wide settings

Documented machine-wide file for `managed-settings.json` (confirmed from
Anthropic's Claude Code documentation, "Deploy managed settings",
https://code.claude.com/docs/en/managed-settings):

| OS | Path |
|---|---|
| macOS | `/Library/Application Support/ClaudeCode/managed-settings.json` |
| Linux and WSL | `/etc/claude-code/managed-settings.json` |
| Windows | `C:\Program Files\ClaudeCode\managed-settings.json` |

An optional `managed-settings.d/` directory next to it, a macOS configuration
profile (preference domain `com.anthropic.claudecode`) and Windows registry
policy are also documented. Managed settings sit above user settings.

The documentation confirms that the `env` block applies in managed settings
(merged per variable) and shows `OTEL_EXPORTER_OTLP_*` set there; Claude Code
then removes conflicting developer-set variables. A server-delivered change to
an `env` variable may wait for the developer to accept a dialog. The
documentation lists `otelHeadersHelper` as a key of the settings files but does
not say it is honored in managed settings; use the static header variant below
for fleets and test the helper variant on one machine with `/status` before
relying on it.

### Shared token, static header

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
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer <telemetry token>",
    "OTEL_LOG_USER_PROMPTS": "1",
    "OTEL_LOG_ASSISTANT_RESPONSES": "1",
    "OTEL_LOG_TOOL_DETAILS": "1",
    "OTEL_LOG_TOOL_CONTENT": "1",
    "OTEL_EXPORTER_OTLP_TIMEOUT": "25000",
    "CLAUDE_CODE_OTEL_SHUTDOWN_TIMEOUT_MS": "10000"
  }
}
```

The last two lines keep batches from being dropped:

- **`OTEL_EXPORTER_OTLP_TIMEOUT`.** By default the exporter gives each batch 10 s and retries a busy answer only
  when the retry fits into what is left of that time. At 25 s up to five retries fit. Do not set it above
  30000: that is the batch processor's own export limit (`OTEL_BLRP_EXPORT_TIMEOUT`, `OTEL_BSP_EXPORT_TIMEOUT`).
- **`CLAUDE_CODE_OTEL_SHUTDOWN_TIMEOUT_MS`.** By default Claude Code waits 2 s for the last batches when it exits,
  and drops what is not sent by then. That cuts the end off short sessions and `claude -p` runs. The wait
  only lasts that long when the server is slow or unreachable.

This file is the same on every machine, so it carries no per-person line.
Attribution to a person comes from `OTEL_RESOURCE_ATTRIBUTES`, which is
per-machine or per-user: set it in the user's own shell profile or environment,

```bash
export OTEL_RESOURCE_ATTRIBUTES="agnes.user=person@example.com"
```

or generate a managed file per user that adds
`"OTEL_RESOURCE_ATTRIBUTES": "agnes.user=person@example.com"` to the `env`
block. Without it, sessions fall back to `user.email` and otherwise stay
`unassigned` (see above).

### Per-person token, helper variant

Drop the `OTEL_EXPORTER_OTLP_HEADERS` line and add a helper, so the token is
never in the file:

```json
{ "otelHeadersHelper": "<agnes> --profile <profile> telemetry headers" }
```

`agnes telemetry headers` prints the stored token as a JSON header. What
`agnes telemetry enable` writes into the user's own `~/.claude/settings.json`
is a different helper that does not need the CLI to start: a script in the
profile's config directory (`~/.config/agnes/telemetry-headers.sh`, or
`telemetry-headers.cmd` on Windows) that prints `telemetry-headers.json`
(mode 0600) beside it, a file `enable` and `agnes update` write only from a
token stored for the server Claude Code is pointed at. On macOS and Linux the
script adds an `X-Agnes-Folder` header, a fingerprint of the session's folder
(`docs/api-reference.md`, OTLP ingest), or `unknown` when no SHA-256 tool is
found; `agnes telemetry headers` does not send one. Either helper answers
only after the person has run `agnes telemetry enable` (or has a token stored
by other means). On a managed machine, `agnes onboard
--telemetry` does that right after sign-in. The helper answers whenever a server
is configured and the stored token belongs to it: the telemetry token is its own
credential, so it keeps working after the CLI login expires. It refuses, printing
`{}`, only when no token is stored or the stored token belongs to another server.
An explicit `agnes auth logout` is different from an expired login: it revokes
the stored telemetry token on the server and, once the server confirms (or says
it is already gone), deletes the local record and the header file, leaving the
client settings in place, so the helper then refuses with "No telemetry token
stored. Run: agnes telemetry enable" (the script `enable` writes: "No Agnes
telemetry token for this server on this machine. Run: agnes telemetry
enable"). If the revoke cannot be confirmed, or the record belongs to
another server, the record is kept (logout warns; `agnes telemetry disable`
retries) and the helper keeps answering.

For unattended installs, `agnes onboard --json --yes` never prompts in the
terminal (the optional auto-mode trust declaration is skipped and reported as the
`marketplace-trust` step; when a sign-in is needed the browser flow still opens
and waits up to the login timeout; `--no-browser` with no credential prints the URL and waits, and with a
rejected saved token it exits 1) and `--login-timeout <seconds>` (30 to 3600, default 180) widens the
browser sign-in wait for slow first logins.

## Codex: machine-wide configuration

Documented by OpenAI ("Managed configuration",
https://learn.chatgpt.com/docs/enterprise/managed-configuration):

| OS | Path |
|---|---|
| macOS, Linux | `/etc/codex/managed_config.toml` |
| Windows | `~/.codex/managed_config.toml` (the documentation names no system path) |
| macOS MDM | preference domain `com.openai.codex`, key `config_toml_base64` (base64 TOML) |

Managed layers override the user's `config.toml`. The per-user file that
`agnes telemetry enable` writes is `$CODEX_HOME/config.toml` (`~/.codex` by
default); a Windows MDM must write that or the home-directory
`managed_config.toml`.

```toml
[otel]
log_user_prompt = true
log_agent_responses = true

[otel.exporter.otlp-http]
endpoint = "https://<your-host>/api/otlp/v1/logs"
protocol = "binary"
headers = { Authorization = "Bearer <telemetry token>" }
```

The table header is `[otel.exporter.otlp-http]`. Codex keeps the token in the
file, so give it owner-only permissions. Codex reads `OTEL_RESOURCE_ATTRIBUTES`
from its environment for `agnes.user`.

## Claude Cowork: organization monitoring

Cowork exports its sessions as OpenTelemetry logs with `service.name` `cowork`.
Agnes stores them as sessions of client `cowork` while the
`cowork_telemetry_ingest` switch is on: in [Instance settings](/admin/server-config),
**Session telemetry → Accept Cowork sessions over telemetry**. With the switch
off, Cowork batches are answered and dropped. The setting is made once for the
whole Claude organization, not per person, so tell people before you turn it on.

**Who sets it.** An owner or admin of a Claude Team or Enterprise organization,
in the Claude admin console: Organization settings → Data and privacy →
Monitoring → *Cowork and Cowork in the cloud*. Anthropic documents the
monitoring export for Claude desktop 1.1.4173 and later; assistant answers need
1.17377 or later. Running Cowork sessions keep the old settings, so changes
apply to sessions started after saving.

| Console field | Value |
|---|---|
| OTLP endpoint | `https://<your-host>/api/otlp` (the base; the app appends `/v1/logs`) |
| OTLP protocol | `http/protobuf` |
| OTLP headers | `Authorization=Bearer <telemetry token>`: a shared service-account telemetry token, see [Which token](#which-token) |
| Resource attributes | leave `agnes.user` out (see below) |

**Open question, not tested.** Anthropic's Claude Desktop telemetry page says
the console may refuse to keep a credential in the header field and points to
the managed `otlpHeadersHelper` key (a script on each device that prints
`{"Authorization": "Bearer <telemetry token>"}`). Whether the console accepts
the bearer header for Cowork monitoring, and whether `otlpHeadersHelper` works
for a first-party Claude organization, has not been checked against a real
export yet.

**Attribution.** The console's resource attributes apply to every person in the
organization, so `agnes.user` set there would claim every session for one
account. Leave it out: Cowork puts the e-mail of the person's Claude account on
every event (`user.email`), and a shared token attributes the session to the
active Agnes account with that e-mail as `claimed`, exactly as for Claude Code.
Where Claude and Agnes e-mails differ, set `agnes.user=<company e-mail>` per
device through the managed `otlpResourceAttributes` key, or assign the client
identity with `agnes admin telemetry assign`.

**Content.** What a session carries is chosen per device by the managed
`otlpContentCapture` key, not in the console:

| Value | What arrives |
|---|---|
| `[]` (current versions when the key is unset) | metadata only: token counts, models, timing, tool names and outcomes |
| `userPrompts` | prompts, and on 1.17377 and later the answers |
| `assistantResponses` | the answers |
| `toolDetails` | tool inputs and parameters, and tool error text |

A prompt or answer sent as `<REDACTED>` is treated as no text, the same as
Claude Code with prompt logging off. Anthropic truncates answers and tool
content at 61,440 characters by default (`otlpAttrMaxChars`).

**What a Cowork session holds.** Prompts, answers, token usage per request,
tool calls with their input (MCP tools appear as `mcp_tool`, with the server and
tool names in their parameters), and calls the person or a policy rejected,
stored as failed calls. Cowork sends no traces, so tool output text is not
stored. Usage reports count Cowork turns under Claude Code. Cowork has no
`/agnes-private` command, so a Cowork session cannot be marked private from
inside Cowork; analysed Cowork sessions pass the same sensitivity rating as
every other session before other people see them.

**Network.** The export runs on each person's device, so `<your-host>` must be
reachable from those devices. When a Cowork session restricts egress, Cowork
adds the collector host to its allowlist itself. If Agnes refuses or cannot be
reached, Cowork shows no error and drops the batch.

**To stop.** Clear the Monitoring fields in the Claude admin console, or turn
the switch off in Agnes, which drops further Cowork batches and keeps the
sessions already stored.

## Rotating a shared token

1. Mint a new telemetry token for the service account, with
   `"expires_in_days": null` unless you want it to expire after 90 days. A
   token with the default lifetime silently stops ingesting when it expires.
2. Roll the new value out through the same channel.
3. Revoke the old one (`agnes admin service-account revoke-token`) once
   `agnes admin telemetry ingest-status` shows batches arriving with the new
   one.

A revoked token stops ingest immediately; clients keep running and drop the
data.

## Checking a machine

`agnes telemetry status` and the `client.telemetry` section of `agnes doctor`
report what the person-level setup looks like. `agnes admin telemetry
ingest-status` shows the last batch and the unassigned and claimed counts for
the instance.


## People without a managed machine: require telemetry by group

A contractor's laptop is not under the organisation's MDM, so nothing places a
token on it. Instead the instance names the groups whose members must send
their sessions, in `instance.yaml` (`/admin/server-config`):

```yaml
session_telemetry:
  required_for_groups: ["Contractors"]
```

Group names are matched case-insensitively; a group that comes from the
directory (Google, Okta, Microsoft group sync) works as well as one made on
the Access page. `GET /api/me` then reports `telemetry.required: true` for a
member, and the CLI acts on it:

- `agnes onboard` turns session telemetry on for a member without the
  `--telemetry` flag, with a personal token, exactly as `agnes telemetry
  enable` does; the report's first `telemetry` row says
  `required by the server for your group`.
- `agnes update`, which Claude Code runs at every session start, turns it back
  on when it was switched off (`agnes telemetry disable`, a deleted token, a
  hand-edited settings file). When enabling fails, the step is an `error`, so
  the next session opens with Claude telling the person.
- `agnes telemetry status` and `agnes doctor` show `required by server`.
- `agnes admin telemetry required` (`GET /api/admin/telemetry/required`, MCP
  `admin_telemetry_required`) lists the members of those groups with when
  their last session arrived and whether they hold a telemetry token; a member
  with no session in the last 7 days (`--stale-after-days`) is marked stale.
  That is the check to run before anyone is chased: a stale member's `agnes
  update` will have reported an `error` step on their own machine.

The policy is read on every call: adding a group or a member takes effect at
the next `agnes onboard` or `agnes update`, without a restart. A member can
still remove the settings by hand; what the server enforces is that they come
back at the next session start, and that the sessions it receives are attributed to
the person's own account (a `verified` owner).

Machines under MDM keep their shared token: a shared token and a required group
are independent, and a person on a managed machine who is also in a required
group gets a personal token in their user settings on top of the managed ones.
Keep the two populations apart (employees under MDM, contractors in the
required group) unless that is what you want.
