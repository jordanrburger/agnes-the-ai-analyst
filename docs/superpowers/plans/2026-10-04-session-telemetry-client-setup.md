# Session Telemetry Client Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agnes telemetry enable|status|disable|headers` configures Claude Code and Codex on a person's machine to send sessions to Agnes, and a guide tells administrators how to do the same through MDM.

**Architecture:** A server route mints a never-expiring `telemetry` token from the CLI's own login token. A CLI module writes the clients' settings through the existing safe writers (`cli/lib/user_scope.py` for Claude Code JSON, `cli/clients/_toml.py` for Codex TOML), records a grant of exactly what it wrote in `config.yaml`, and removes only that. Claude Code gets the token through a helper command; Codex gets it in its config file with mode `0600`.

**Tech Stack:** typer CLI, FastAPI, the CLI's config store (`cli/config.py`), stdlib `tomllib` with the repo's line-span TOML editor.

**Spec:** `docs/superpowers/specs/2026-10-04-session-telemetry-client-setup-design.md`
**Builds on:** ingest Part 2 (the `telemetry` scope and the endpoint). Can be built in parallel with ingest Part 3.

## Global Constraints

- No telemetry token in Claude Code settings; Claude Code reads it through `otelHeadersHelper` = `<agnes binary> telemetry headers`.
- Codex config gets the token in `[otel.exporter.otlp-http].headers`; the file's mode is set to `0600` after the write.
- The token is stored in `<config dir>/telemetry.json` (`{"token", "token_id", "name", "server", "minted_at"}`), written with `mkstemp` + `os.fchmod(fd, 0o600)` + `os.replace`, the way `cli/config.py::_write_token_file` writes `token.json`.
- Unreadable user files are left untouched and reported (never backed up and rebuilt).
- `disable` removes only keys whose current value equals what the grant recorded; others are reported "changed by you".
- Codex part follows only the default CLI profile.
- Commands: `--json` emits one JSON object; exit 1 on any error row, 2 on usage errors; rows `{stage, status, detail}` as in `cli/commands/global_scope.py`.
- No comments in added lines; changelog fragment; a user documentation page.

## Review Focus

1. **A person who already set `OTEL_*` variables for another collector.** `enable` must not overwrite them silently: report `changed by you` and require `--force`. Pinned by Task 3.
2. **`config.toml` with comments and other tables.** Enable then disable restores it exactly. Pinned by Task 3.
3. **Running `enable` twice.** No second token, no duplicate keys. Pinned by Tasks 1 and 4.
4. **A machine with only one client installed.** Report the other as `not installed`, never silently skip. Pinned by Task 4.
5. **The helper when the CLI is signed out or points at another server.** Exit 1 with `{}` so Claude Code sends nothing, plus a stderr message. Pinned by Task 2.

---

### Task 0: Verify the client mechanics this plan relies on

Before writing code, measure on a scratch HOME (record results in the PR body, not in files):
- Claude Code (current version) reads `otelHeadersHelper` from `~/.claude/settings.json` together with the `env` block, calls it at startup, and sends the header on both logs and traces.
- Codex reads `[otel.exporter.otlp-http]` with `headers` from `~/.codex/config.toml`; `cli/clients/_toml.py::replace_table` round-trips the header `otel.exporter."otlp-http"` (quoted segment). If it cannot, write the table as `[otel]` with an inline `exporter = { otlp-http = { … } }` value through a dedicated render, and add a round-trip test.
- Machine-wide files for the MDM guide: Claude Code `managed-settings.json` locations on macOS, Linux and Windows and whether its `env` block and `otelHeadersHelper` apply; the Codex equivalent for a machine-wide config. Take paths from the vendors' current documentation and confirm each by a real run where a machine is available.

If any of these does not hold, stop and revise the spec before Task 1.

---

### Task 1: Server — mint a telemetry token from the CLI

**Files:**
- Modify: `app/api/tokens.py` (new route), `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py` (`_COHORT`: `"/auth/tokens/telemetry": ("telemetry enable", …)` — if `_COHORT` only covers `/api/*`, the path is outside the triple-surface map; check `test_new_endpoints_are_classified`), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/test_telemetry_token_route.py`

**Interfaces:**
- `POST /auth/tokens/telemetry` body `{"device": str}` (1-60 printable chars) → `201 CreateTokenResponse` (`expires_at` null). Gate: `get_current_user` and the caller must be a person (`require_person_credential` or the equivalent check used for person PATs); a `telemetry`-scoped token cannot call it (the resolver refuses it by default). Revokes earlier active tokens of the caller named `telemetry · <device>` before minting. Audit `token.create` with `params={"name", "scope": "telemetry", "replaced": n}`.

- [ ] **Step 1: Failing tests**

```python
def test_a_cli_login_token_mints_a_telemetry_token(client_with_cli_pat):
    r = client_with_cli_pat.post("/auth/tokens/telemetry", json={"device": "laptop"})
    assert r.status_code == 201 and r.json()["expires_at"] is None
    assert decode_scope(r.json()["token"]) == "telemetry"


def test_minting_twice_for_one_device_replaces_the_token(client_with_cli_pat):
    first = client_with_cli_pat.post("/auth/tokens/telemetry", json={"device": "laptop"}).json()
    client_with_cli_pat.post("/auth/tokens/telemetry", json={"device": "laptop"})
    assert resolve(first["token"], allow_telemetry_scope=True) is None


def test_a_telemetry_token_cannot_mint_another(client):
    tok = mint_telemetry_token_directly(...)
    assert client.post("/auth/tokens/telemetry", json={"device": "x"}, headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_a_service_account_cannot_mint_one(service_account_client):
    assert service_account_client.post("/auth/tokens/telemetry", json={"device": "x"}).status_code == 403
```

Write the fixtures from the repo's PAT test helpers (`tests/test_tokens*.py`, `tests/test_cli_auth*.py`); `decode_scope` reads the JWT payload with the app's decoder.

- [ ] **Step 2-4:** run (fail), implement with `mint_pat(user["id"], user["email"], CreateTokenRequest(name=f"telemetry · {device}", scope="telemetry", expires_in_days=None))` after revoking same-name active tokens through `access_token_repo()`, run with `tests/test_route_auth_guard.py`, `tests/test_audit_route_posture.py`, `tests/test_api_docs_coverage.py`.
- [ ] **Step 5: Commit** `feat(tokens): mint a telemetry token from the CLI`

---

### Task 2: Token store and the header helper

**Files:**
- Create: `cli/lib/telemetry_token.py`, `cli/commands/telemetry.py` (group with `headers` only for now)
- Modify: `cli/main.py` (`app.add_typer(telemetry_app, name="telemetry", rich_help_panel=_PANEL_LIBRARY_STACK)` next to `global`)
- Test: `tests/test_cli_telemetry_headers.py`

**Interfaces:**
- `load() -> dict | None`, `save(record: dict) -> None`, `clear() -> None` in `telemetry_token.py` (file `<config dir>/telemetry.json`, mode `0600`).
- `agnes telemetry headers`: prints `{"Authorization": "Bearer <token>"}`; exit 1 with `{}` on stdout and a stderr line when no record, or when `record["server"]` differs from `resolve_server_url()`.

- [ ] **Step 1: Failing tests** (CliRunner from `tests._cli`, `AGNES_CONFIG_DIR` pointed at `tmp_path`):

```python
def test_headers_prints_the_stored_token(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli.lib import telemetry_token

    telemetry_token.save({"token": "t0k", "token_id": "1", "name": "telemetry · laptop", "server": "https://a.example.com", "minted_at": "2026-10-04T00:00:00Z"})
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 0 and json.loads(r.stdout) == {"Authorization": "Bearer t0k"}
    assert oct((tmp_path / "telemetry.json").stat().st_mode & 0o777) == "0o600"


def test_headers_without_a_token_prints_an_empty_object(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    r = CliRunner(mix_stderr=False).invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1 and r.stdout.strip() == "{}" and "agnes telemetry enable" in r.stderr


def test_headers_for_another_server_refuses(tmp_path, monkeypatch):
    ...
```

- [ ] **Step 2-4:** run, implement (copy the atomic `0600` write of `cli/config.py::_write_token_file`; use the active profile's config dir via `cli.config._config_dir()`), run with `tests/test_cli_help_panels.py`.
- [ ] **Step 5: Commit** `feat(cli): telemetry token store and header helper`

---

### Task 3: Client writers with a grant

**Files:**
- Create: `cli/lib/telemetry_setup.py`
- Test: `tests/test_lib_telemetry_setup.py`

**Interfaces:**
- `CLAUDE_ENV: dict[str, str]` (the spec's block minus the endpoint), `claude_values(server_url) -> tuple[dict[str, str], str]` (env, helper command), `codex_tables(server_url, token) -> dict[str, str]` (header → body).
- `apply_claude(server_url, *, force: bool) -> Row`, `apply_codex(server_url, token, *, force: bool) -> Row`, `remove_claude(grant) -> Row`, `remove_codex(grant) -> Row`, `state_claude(grant) -> Row`, `state_codex(grant) -> Row`; `Row = {"stage": "claude-code"|"codex", "status": "installed"|"unchanged"|"changed_by_you"|"not_installed"|"skipped_malformed"|"removed"|"absent"|"error", "detail": str, "grant": dict | None}`.
- Grant shape stored by the caller under `telemetry_grant` in `config.yaml`: `{"claude-code": {"env": {...}, "otelHeadersHelper": "..."}, "codex": {"tables": {...}, "mode_before": int}}`.

Behaviour:
- Claude Code: `_load_user_settings()`; `None` → `skipped_malformed`; for each env key, a present different value without `--force` → `changed_by_you` (write nothing); else set it; same for `otelHeadersHelper`; `_write_user_settings`.
- Codex: detect with `cli.clients.get("codex").detect()` (None → `not_installed`); `[otel]`/`[otel.exporter.otlp-http]` present with different content and no `--force` → `changed_by_you`; else `replace_table` both; record the previous mode, then `os.chmod(path, 0o600)`.
- Remove: only keys/tables whose current value equals the grant; restore Codex's previous mode; report leftovers.

- [ ] **Step 1: Failing tests** — on a temporary HOME (`monkeypatch.setenv("HOME", …)`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`):
  - existing `settings.json` with other keys and an `env` with an unrelated variable: apply then remove → file identical to before;
  - existing `config.toml` with comments, `[mcp_servers.x]` and `[profiles.y]`: apply then remove → identical bytes (mode restored);
  - `OTEL_EXPORTER_OTLP_ENDPOINT` preset to another collector → `changed_by_you`, untouched; with `force=True` → installed;
  - a key edited after apply survives remove (`changed_by_you` in the remove row);
  - malformed JSON / TOML → `skipped_malformed` and the file's bytes unchanged.
- [ ] **Step 2-4:** run, implement with the existing helpers named above, run.
- [ ] **Step 5: Commit** `feat(cli): write and remove client telemetry settings with a grant`

---

### Task 4: `agnes telemetry enable | status | disable`

**Files:**
- Modify: `cli/commands/telemetry.py`
- Test: `tests/test_cli_telemetry.py`

Flow of `enable [--client …] [--force] [--json]`:
1. `resolve_server_url()` and a working login (`get_token()` + the same verification `agnes global enable` uses); otherwise the `render_error(401, …)` message pointing to `agnes auth login`.
2. Unless a stored record exists for this server: `api_post("/auth/tokens/telemetry", json={"device": socket.gethostname()[:60]})`; `501` → "this server does not support session telemetry" (write nothing, exit 1); other non-201 → error row; save the record.
3. Apply each selected client (default: both); merge the grant into `telemetry_grant`; `save_config({"telemetry_enabled": True})` only when no row is `error`.
4. Trailer: "Session telemetry enabled — restart Claude Code and Codex. Prompts, answers and tool content are sent to <server>."

`status [--json]`: per-client `state_*`, the endpoint, the token name and minted time (never the token), content flags.

`disable [--client …] [--json]`: remove per client; when nothing remains, `api_delete(f"/auth/tokens/{token_id}")`, `clear()` the record, `save_config({"telemetry_enabled": None, "telemetry_grant": None})`; else exit 1 listing what remains.

- [ ] **Step 1: Failing tests** with `api_post`/`api_delete` patched: enable on a HOME with both clients → two `installed` rows, record saved, flag set; second enable → no second mint, `unchanged`; Codex not installed → `not_installed` row and exit 0; `501` → exit 1, nothing written; disable → files restored, token revoked, flag cleared; `--json` emits one object.
- [ ] **Step 2-4:** run, implement, run with `tests/test_cli_help_panels.py`, `tests/test_instruction_surface_parity.py` (add `telemetry` to its `EXEMPT` only if an instruction source mentions the command).
- [ ] **Step 5: Commit** `feat(cli): agnes telemetry enable, status and disable`

---

### Task 5: Convergence and doctor

**Files:**
- Modify: `cli/commands/update.py` (a `telemetry` step after `global`, gated on `telemetry_enabled`, calling `apply_*` with `force=False` and recording unchanged/changed rows), `cli/commands/doctor.py` (a `telemetry` section: per-client state, endpoint, whether a token is stored)
- Test: `tests/test_cli_update_telemetry_step.py`, extend `tests/test_cli_doctor*.py`

- [ ] **Step 1: Failing tests** — a removed env key is put back by `agnes update`; a user-edited key is not; with the flag off the step is `skipped`; doctor shows the section without the token (its scrubber still runs).
- [ ] **Step 2-4:** run, implement, run.
- [ ] **Step 5: Commit** `feat(cli): agnes update keeps telemetry settings; doctor shows them`

---

### Task 6: Documentation and live check

**Files:**
- Create: `docs/session-telemetry-managed-machines.md` (administrator guide: per-person token vs shared service-account token, the exact `managed-settings.json` `env` block and helper/header variants, `OTEL_RESOURCE_ATTRIBUTES=agnes.user=<e-mail>` for shared tokens, the Codex machine-wide config, how sessions are attributed and how to assign identities with `agnes admin telemetry`, rotating a shared token), `app/user_docs/session-telemetry.md` (front matter `section: Using Agnes in your tools`; what `agnes telemetry enable` does, what is sent, who can read it, how to stop), `changelog.d/session-telemetry-client-setup.md`
- Modify: `docs/clients.md` (row in "What `agnes global enable` writes" style for telemetry), `docs/global-distribution.md` (link from "Operator — fleet-wide default"), `docs/README.md` (index), `app/user_docs/privacy-and-your-data.md` (link)

Changelog:

```markdown
### Added

- `agnes telemetry enable` configures Claude Code and Codex to send their sessions (prompts, answers, tool calls and token counts) to this server; `status`, `disable` and `headers` complete it. Claude Code gets the token through a helper command; Codex keeps it in its config file with owner-only permissions. A new `POST /auth/tokens/telemetry` mints the never-expiring, telemetry-only token from the CLI's login.
```

Live check (record in the PR body): on a machine with both clients, `agnes telemetry enable` against a development instance with Parts 1-3 deployed; one real session each; both appear in `agnes admin telemetry ingest-status` and in the session list as `telemetry`, owner `verified`; `agnes telemetry disable` restores both files and revokes the token; one Claude Code session afterwards sends nothing.

- [ ] Guards: `python3 scripts/verify_syncmap.py`, `tests/test_user_docs.py`, `tests/test_document_links.py`, `tests/test_changelog_integrity.py`; draft PR; CI.
