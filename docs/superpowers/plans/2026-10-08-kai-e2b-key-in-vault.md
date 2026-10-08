# Kai-agent E2B key in the Agnes vault — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do NOT follow test-first/TDD steps: this repo owner's rules allow only the tests listed in the tasks below.

**Goal:** An admin enters the kai-agent engine's E2B API key in Agnes system settings (`/admin/server-config`). It is stored in the secrets vault. The VM boot reads it from there instead of from GCP Secret Manager. A documented one-line operator command applies a newly entered key to the engine without restarting the app.

**Architecture:**
- The key is a vault row `kai/e2b_api_key` (`system_secrets`).
- A new in-container CLI, `python -m scripts.kai_e2b_key get|set`, reads and writes it.
- A new host helper, `scripts/ops/agnes-kai-e2b-key-sync.sh`, has two modes:
  - `boot`, called by the startup script in place of the `gcloud secrets` fetch: it writes a managed block at the end of `/opt/agnes/kai-agent/.env`, and the existing boot steps then build the template and start the engine;
  - `apply`, run by an operator over IAP after the key is entered or changed: it writes the same block, builds the E2B sandbox template and recreates only the `kai-agent` container (`up -d --no-deps --force-recreate kai-agent`).
- When there is no key, the block sets the placeholder `E2B_API_KEY=not-configured`. The engine then starts on every VM, with or without the sandbox gateway, and E2B sandbox turns fail instead of the engine crash-looping. The helper never writes `SANDBOX_BACKEND_DEFAULT`; a docker-backend VM keeps the startup script's own `SANDBOX_BACKEND_DEFAULT=keboola`.
- There is no automatic propagation: the key is set once when an instance is configured and rarely changes, so the manual step is documented.

**Tech Stack:** FastAPI + Pydantic (app), Postgres-backed vault (`system_secrets_repo()`), bash host script, Terraform module `infra/modules/customer-instance`, vanilla JS in `app/web/templates/admin_server_config.html`, fleet repo skill + runbook.

**Spec:** none. The design was agreed in conversation ("variant 1" with a manual apply step: the engine stays unchanged, and the host materializes the key from the vault into the engine env file at boot or on an operator's command).

## Global Constraints

- Repos:
  - `keboola/agnes-the-ai-analyst` ("Agnes"): Tasks 1-5, one PR.
  - `keboola/agnes-fleet` ("fleet"): Tasks 7-8, two PRs.
  - Task 6 is an operator procedure.
- Start every Agnes task from a fresh worktree off `origin/main`: `git fetch origin && git worktree add ../agnes-e2b-vault -b feat/kai-e2b-key-in-vault origin/main`.
- Agnes venv: `uv venv && uv pip install ".[dev,server]"`. Do not let tooling re-lock (CONTRIBUTING.md:34). Tests run as `.venv/bin/pytest <files> --tb=short -q`.
- Before each Agnes commit, run:
  - `.venv/bin/ruff format <changed .py files>`
  - `.venv/bin/ruff check <changed .py files>`
  - `python3 scripts/verify_syncmap.py`, which must be clean.
- Before the Agnes PR, run `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.
- Fleet worktree setup: `git fetch origin && git worktree add ../fleet-e2b-vault -b docs/kai-e2b-key-in-vault origin/main`, then `make verify` before each push.
- No code comments. Rationale goes in the commit/PR body. Shell scripts may keep the one-line header that every `scripts/ops/*.sh` has.
- No new env var for the secret: it is a vault row (CONTRIBUTING.md:269).
- Vault secret name: `kai/e2b_api_key`.
- Accepted key format: `^e2b_[A-Za-z0-9]+$`. This also guarantees that no newline or `=` can reach the env file.
- Audit actions: `kai.e2b_key.read`, `kai.e2b_key.set`, `kai.e2b_key.clear`. Write them through `src.audit_helpers.log_safe` and never include the value.
- The key value must never reach stdout, logs, argv or audit, except for the single stdout of `scripts.kai_e2b_key get`, which the helper captures.
- Operator command to apply a key: `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply`.
- Conventional commits. No AI attribution lines.
- Changelog: a fragment in `changelog.d/kai-e2b-key-in-vault.md` (format in `changelog.d/README.md`). Never edit `CHANGELOG.md`.

## Review Focus

1. **A failed key read during `apply` must not wipe a working key.** If `get` exits 1 (DB or app down), `apply` exits non-zero and changes neither the env file nor the container. Pinned in Task 3.
2. **A malformed value must not inject env lines.** A value with a newline, `=`, a space or a non-`e2b_` prefix is rejected by the API, by the CLI `set`, and again by the helper before it writes. Pinned in Tasks 1 and 3.
3. **The key must not leak.** It must never appear in the API response, the audit row, or the helper's stdout/stderr, which an operator sees in the terminal. Pinned in Tasks 1 and 3.
4. **Clearing the key must not crash-loop the engine.** After a clear plus `apply` on an e2b-backend VM, the engine starts with the placeholder `E2B_API_KEY=not-configured` and stays up, including on a VM without the sandbox gateway. Pinned in Task 3 (block content); verified live in Task 6.
5. **The boot must not abort when the vault is unreachable.** `boot` with a failed read writes the no-key block and returns 0, so the rest of the boot (template build skipped, engine start) proceeds. Pinned in Task 3.

---

### Task 1: Vault-backed key, admin API, in-container CLI (Agnes)

**Files:**
- Create: `app/kai_e2b_key.py`
- Create: `app/api/admin_kai_e2b_key.py`
- Create: `scripts/kai_e2b_key.py`
- Modify:
  - `app/main.py`: import next to line 670 (`admin_otlp_headers_router`), include next to line 3551.
  - `src/audit_events.py`: three entries next to the otlp ones at 2544-2558.
  - `src/audit_posture.py`: PUT/DELETE next to 1053-1055 (`POSTURE`), GET next to 2249-2250 (`READ_POSTURE`).
  - `tests/test_documentation_api_triple_surface.py`: `_EXEMPT` entry next to 1930-1937, same exemption wording as otlp ("admin credential-provisioning writes", CONTRIBUTING.md:315).
  - `tests/db_pg/test_endpoints_smoke.py`: a `TestKaiE2bKeySmoke` class copying `TestOtlpHeadersSmoke` (152-183).
  - `tests/test_validation_error_redaction.py:24-25`: add the new PUT.
  - `docs/api-reference.md`: one bullet next to line 4592.
- Test: `tests/test_admin_kai_e2b_key.py`

**Interfaces:**
- Produces, in `app/kai_e2b_key.py`:
  - `SECRET_NAME = "kai/e2b_api_key"`
  - `class InvalidE2bKey(ValueError)`
  - `def validate(value: str) -> str` returns the stripped value or raises `InvalidE2bKey`.
  - `def read() -> str | None`
  - `def has_value() -> bool`
  - `def store(value: str) -> None` raises `InvalidE2bKey` or `VaultKeyNotConfiguredError`.
  - `def clear() -> None`
- Produces the HTTP routes:
  - `GET /api/admin/kai/e2b-key` returns `{"has_value": bool}`.
  - `PUT /api/admin/kai/e2b-key` takes the body `{"value": str}` and returns 204. Errors: 400 for an empty value, 422 for an invalid one, 409 `vault_key_not_configured`.
  - `DELETE /api/admin/kai/e2b-key` returns 204.
- Produces the CLI `python -m scripts.kai_e2b_key get|set`:
  - `get` prints the key with no trailing newline and exits 0. It exits 3 when no key is stored and 1 on any error, printing nothing to stdout in both cases.
  - `set` reads the key from stdin and exits 0. It exits 2 on an invalid value and 1 on any other error.

- [ ] **Step 1: Write `app/kai_e2b_key.py`**

```python
from __future__ import annotations

import re

from src.repositories import system_secrets_repo

SECRET_NAME = "kai/e2b_api_key"
_KEY_SHAPE = re.compile(r"^e2b_[A-Za-z0-9]+$")


class InvalidE2bKey(ValueError):
    pass


def validate(value: str) -> str:
    candidate = (value or "").strip()
    if not _KEY_SHAPE.fullmatch(candidate):
        raise InvalidE2bKey("an E2B API key looks like e2b_ followed by letters and digits")
    return candidate


def read() -> str | None:
    return system_secrets_repo().get(SECRET_NAME)


def has_value() -> bool:
    return system_secrets_repo().has(SECRET_NAME)


def store(value: str) -> None:
    system_secrets_repo().upsert(SECRET_NAME, validate(value))


def clear() -> None:
    system_secrets_repo().delete(SECRET_NAME)
```

- [ ] **Step 2: Write `app/api/admin_kai_e2b_key.py`.** Copy the shape of `app/api/admin_otlp_headers.py:34-119`.

```python
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import kai_e2b_key
from app.auth.access import require_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/kai", tags=["admin-kai"])


class E2bKeyBody(BaseModel):
    value: str


class E2bKeyStatus(BaseModel):
    has_value: bool


@router.get("/e2b-key", response_model=E2bKeyStatus)
def get_e2b_key_status(user: dict = Depends(require_admin)) -> dict:
    log_safe(user_id=user.get("id"), action="kai.e2b_key.read", resource=kai_e2b_key.SECRET_NAME)
    return {"has_value": kai_e2b_key.has_value()}


@router.put("/e2b-key", status_code=204)
def set_e2b_key(body: E2bKeyBody, user: dict = Depends(require_admin)) -> None:
    if not body.value.strip():
        raise HTTPException(status_code=400, detail="value must not be empty")
    try:
        kai_e2b_key.store(body.value)
    except kai_e2b_key.InvalidE2bKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user.get("id"), action="kai.e2b_key.set", resource=kai_e2b_key.SECRET_NAME)


@router.delete("/e2b-key", status_code=204)
def clear_e2b_key(user: dict = Depends(require_admin)) -> None:
    kai_e2b_key.clear()
    log_safe(user_id=user.get("id"), action="kai.e2b_key.clear", resource=kai_e2b_key.SECRET_NAME)
```

Before finalizing, check the exact `log_safe` keyword names against `admin_otlp_headers.py:80-119` and match them.

- [ ] **Step 3: Write `scripts/kai_e2b_key.py`**

```python
from __future__ import annotations

import sys

from app import kai_e2b_key


def _get() -> int:
    try:
        value = kai_e2b_key.read()
    except Exception:
        print("kai_e2b_key: could not read the vault", file=sys.stderr)
        return 1
    if not value:
        return 3
    sys.stdout.write(value)
    return 0


def _set() -> int:
    try:
        kai_e2b_key.store(sys.stdin.read())
    except kai_e2b_key.InvalidE2bKey as exc:
        print(f"kai_e2b_key: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"kai_e2b_key: could not store the key ({type(exc).__name__})", file=sys.stderr)
        return 1
    print("kai_e2b_key: stored; run agnes-kai-e2b-key-sync.sh apply to hand it to the engine", file=sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    commands = {"get": _get, "set": _set}
    if len(argv) != 1 or argv[0] not in commands:
        print("usage: python -m scripts.kai_e2b_key get|set", file=sys.stderr)
        return 64
    return commands[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

- [ ] **Step 4: Register the router and add the sync-map entries.** Edit the files listed under **Files**. Use the otlp entries as the template for each.

- [ ] **Step 5: Write `tests/test_admin_kai_e2b_key.py`.** Copy the fixtures of `tests/test_admin_otlp_headers.py`: the autouse `_stable_vault_key` and the admin/analyst clients. Cover these cases:
  - An analyst gets 403 on GET, PUT and DELETE.
  - The default GET is `{"has_value": false}`.
  - PUT of `e2b_abc123` returns 204, and the response body does not contain the value. GET then returns `has_value: true`.
  - PUT of `"e2b_abc\nFOO=1"`, `"e2b_a=b"`, `"sk-123"` and `"e2b_ "` each return 422, and the row stays absent.
  - Without a vault key the write is refused with 409. Copy `test_without_a_vault_key_the_write_is_refused` (otlp test, line 109).
  - DELETE returns 204, and `has_value` becomes false.
  - The audit rows for set and clear exist, and their serialized form does not contain the value. Copy the otlp test at line 132.
  - The CLI round trip:
    - `main(["set"])` with a monkeypatched stdin `e2b_abc123` returns 0.
    - `main(["get"])` writes exactly `e2b_abc123` to capsys stdout.
    - `main(["get"])` after `clear()` returns 3 with empty stdout.
    - `main(["set"])` with stdin `bad` returns 2.

- [ ] **Step 6: Run the tests.** `.venv/bin/pytest tests/test_admin_kai_e2b_key.py tests/test_documentation_api_triple_surface.py tests/test_validation_error_redaction.py tests/test_api_docs_coverage.py --tb=short -q` must pass. Then run `python3 scripts/verify_syncmap.py`. If it demands an `agnes admin` REST CLI command for the new routes, add `agnes admin kai e2b-key set|clear|status` by copying `cli/commands/admin_usage.py:640-676` (value from a hidden prompt or stdin, never argv) and registering it in `cli/commands/admin.py`. If it demands an OpenAPI refresh, run `make update-openapi-snapshot` and `python scripts/list_untyped_api_routes.py --write`, and commit `tests/snapshots/openapi.json` together with `web/src/api/schema.d.ts`.

- [ ] **Step 7: Commit.** `git commit -m "feat(kai): store the engine's E2B key in the secrets vault"`

---

### Task 2: System settings panel (Agnes)

**Files:**
- Modify: `app/web/templates/admin_server_config.html`
  - New HTML section after the Cloud chat section (`#chat-section`, around 437-469).
  - Sidebar entry in `SECTION_GROUPS` (Services group, around 1842).
  - JS next to the OTLP JS (3792-3920).
- Modify: `app/user_docs/admin-guide.md` (next to the secrets mention around line 249).

**Interfaces:**
- Consumes: `GET/PUT/DELETE /api/admin/kai/e2b-key` from Task 1, and `GET /admin/chat/readiness` (`provider`, `secrets.kai_host_jwt_secret.set`).

- [ ] **Step 1: Add the HTML section.** Copy the OTLP section (688-728) and change these parts:
  - `id="kai-e2b-section"`, title "Kai sandboxes — E2B API key", `hidden` by default.
  - Input `<input type="password" id="kai-e2b-key" autocomplete="off" placeholder="e2b_…">` with Save and Clear buttons.
  - A status line `#kai-e2b-status` with the text "Set" or "Not set — new chats cannot start an E2B sandbox".
  - Helper text: "Stored in the Agnes secrets vault. The Kai engine reads it when the server boots. After saving or clearing, the operator applies it with agnes-kai-e2b-key-sync.sh apply on the server, which restarts only the Kai engine."

- [ ] **Step 2: Add the JS.** Copy `otlpStatusLoad` / `otlpHeadersSave` / `otlpHeadersClear` as `kaiE2bStatusLoad` / `kaiE2bSave` / `kaiE2bClear` against `/api/admin/kai/e2b-key`:
  - Show the section only when the readiness payload has `provider === "kai-agent"` and `secrets.kai_host_jwt_secret.set === true`. Reuse the readiness fetch the chat panel already makes (2804-2943); do not add a second request.
  - On 409 show the same "AGNES_VAULT_KEY is not configured" banner as OTLP. On 422 show the server's `detail`.
  - Clear the input after a successful save, and re-load the status after save and after clear.
  - Add a sidebar entry `{id: "kai-e2b-section", title: "Kai E2B key"}`.

- [ ] **Step 3: Update the user docs.** Add one short paragraph to `admin-guide.md`: where to enter the key; that it takes effect after the operator's apply step or the next server boot; and that the apply restarts only the Kai engine and interrupts turns running at that moment.

- [ ] **Step 4: Verify the panel.** Run the template's frontend gates per CONTRIBUTING.md:278, then the `local-chat-ui` skill flow (`make local-dev`). Open `/admin/server-config`, save a fake `e2b_abc123`, and confirm the status reads "Set", that Clear works, and that an invalid value shows the 422 detail.

- [ ] **Step 5: Commit.** `git commit -m "feat(admin): enter the Kai engine's E2B key in server config"`

---

### Task 3: Host helper (Agnes)

**Files:**
- Create: `scripts/ops/agnes-kai-e2b-key-sync.sh` (mode 0755, `git update-index --chmod=+x`).
- Modify: `Dockerfile:105-108`. Add `/app/scripts/ops/agnes-kai-e2b-key-sync.sh` to the first `cp` list (into `/opt/agnes-host/scripts/ops/`) and to the `chmod 0755` list. The boot's recursive `docker cp` of `/opt/agnes-host/.` (startup-script line 603) then puts it at `/opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh`.
- Test: `tests/test_kai_e2b_key_sync_script.py`

**Interfaces:**
- Consumes: the CLI exit codes from Task 1.
- Produces: `agnes-kai-e2b-key-sync.sh <boot|apply> [docker-compose-global-arg ...]`.
  - Env inputs:
    - `AGNES_DIR` (default `/opt/agnes`).
    - `KAI_ENV_FILE` (default `$AGNES_DIR/kai-agent/.env`).
    - `COMPOSE_FILE` and `KAI_SANDBOX_BACKEND`: when unset, both are read from `$AGNES_DIR/.env` with a first-match `grep` (never sourced, same as `_env_get` in `agnes-auto-upgrade.sh`).
  - `boot`: writes the managed block and exits 0 even when the read fails, in which case it writes the no-key block. It never builds or recreates.
  - `apply`:
    - read error: exits 1 and changes nothing;
    - key present: writes the block, builds the template when `KAI_SANDBOX_BACKEND=e2b`, recreates `kai-agent`, exits 0;
    - key absent: writes the no-key block, recreates, exits 0.
  - Human-readable status goes to stderr and never contains the key. Nothing goes to stdout.

- [ ] **Step 1: Write the helper**

```bash
#!/bin/bash
# Writes the vault's kai/e2b_api_key into the kai-agent engine env (boot) and applies it on an operator's command (apply).
set -euo pipefail

MODE="${1:-}"
shift || true
AGNES_DIR="${AGNES_DIR:-/opt/agnes}"
KAI_ENV_FILE="${KAI_ENV_FILE:-$AGNES_DIR/kai-agent/.env}"
BEGIN_MARK="# BEGIN agnes-vault-e2b-key"
END_MARK="# END agnes-vault-e2b-key"

say() { echo "agnes-kai-e2b-key-sync: $*" >&2; }
env_get() { grep -m1 -E "^$1=" "$AGNES_DIR/.env" 2>/dev/null | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" || true; }

cd "$AGNES_DIR"
COMPOSE_FILE="${COMPOSE_FILE:-$(env_get COMPOSE_FILE)}"
KAI_SANDBOX_BACKEND="${KAI_SANDBOX_BACKEND:-$(env_get KAI_SANDBOX_BACKEND)}"
export COMPOSE_FILE
dc() { docker compose "$@"; }

read_key() {
    local out rc=0
    out=$(dc "$@" exec -T app python -m scripts.kai_e2b_key get 2>/dev/null) || rc=$?
    if [ "$rc" -eq 3 ]; then KEY=""; return 0; fi
    if [ "$rc" -ne 0 ]; then return 1; fi
    if ! printf '%s' "$out" | grep -qE '^e2b_[A-Za-z0-9]+$'; then
        say "the vault holds a malformed E2B key; ignoring it"
        return 1
    fi
    KEY="$out"
}

write_block() {
    local tmp
    tmp=$(mktemp "$KAI_ENV_FILE.XXXXXX")
    chmod 600 "$tmp"
    awk -v b="$BEGIN_MARK" -v e="$END_MARK" '$0==b{s=1;next} $0==e{s=0;next} !s' "$KAI_ENV_FILE" > "$tmp"
    {
        printf '%s\n' "$BEGIN_MARK"
        if [ -n "$KEY" ]; then
            printf 'E2B_API_KEY=%s\n' "$KEY"
        else
            printf 'E2B_API_KEY=not-configured\n'
        fi
        printf '%s\n' "$END_MARK"
    } >> "$tmp"
    mv "$tmp" "$KAI_ENV_FILE"
}

build_template() {
    [ "$KAI_SANDBOX_BACKEND" = "e2b" ] && [ -n "$KEY" ] || return 0
    say "building the E2B sandbox template (takes a few minutes)"
    dc "$@" run --rm --no-deps -T -w /app/apps/kai-agent kai-agent npm run e2b:build:prod >/dev/null 2>&1 \
        || say "WARN: the E2B sandbox template build failed; a sandbox turn answers 404 template not found until it succeeds"
}

KEY=""
case "$MODE" in
    boot)
        if ! read_key "$@"; then
            KEY=""
            say "WARN: could not read the E2B key from the vault; the engine starts without E2B"
        fi
        write_block
        ;;
    apply)
        if ! read_key "$@"; then
            say "could not read the E2B key from the vault; nothing changed"
            exit 1
        fi
        write_block
        build_template "$@"
        dc "$@" up -d --no-deps --force-recreate kai-agent >/dev/null 2>&1 || { say "kai-agent failed to recreate"; exit 1; }
        if [ -n "$KEY" ]; then say "applied: the engine runs with the vault's E2B key"; else say "applied: no E2B key; the engine runs with a placeholder and E2B sandbox turns fail until a key is entered"; fi
        ;;
    *)
        say "usage: agnes-kai-e2b-key-sync.sh boot|apply [compose-arg ...]"
        exit 64
        ;;
esac
```

The boot does not build the template here: it keeps its existing template-build block (Task 4), which runs after this helper.

- [ ] **Step 2: Write `tests/test_kai_e2b_key_sync_script.py`.** Run the real script with `subprocess.run` and a temp dir that holds a fake `docker` on `PATH`:
  - The fake `docker` is a bash stub. It appends its argv to `calls.log`. For `... exec -T app python -m scripts.kai_e2b_key get` it prints `$FAKE_KEY` and exits `$FAKE_GET_RC`; every other call exits `$FAKE_DC_RC` (default 0).
  - Set `AGNES_DIR` to the temp dir and write a `.env` there with `COMPOSE_FILE=docker-compose.yml:docker-compose.kai-agent.yml` and `KAI_SANDBOX_BACKEND=e2b`. Seed `kai-agent/.env` with `HOST_MODULE=jwt\nSANDBOX_BACKEND_DEFAULT=keboola\n` to prove that lines outside the block survive.

  Cover these cases:
  - **apply, key `e2b_abc`:**
    - the env file ends with the block containing `E2B_API_KEY=e2b_abc`;
    - the original lines are kept;
    - `calls.log` contains `run --rm --no-deps -T -w /app/apps/kai-agent kai-agent npm run e2b:build:prod` before `up -d --no-deps --force-recreate kai-agent`;
    - exit 0;
    - stdout is empty and stderr does not contain `e2b_abc` (Review Focus 3).
  - **apply, `FAKE_GET_RC=1`:** exit 1, the env file is byte-identical, and there is no `up`/`run` call (Review Focus 1).
  - **apply, `FAKE_GET_RC=3`:** the block holds `E2B_API_KEY=not-configured` and no `SANDBOX_BACKEND_DEFAULT` line, the build is skipped, the recreate happens, exit 0 (Review Focus 4).
  - **apply, `FAKE_KEY=$'e2b_a\nFOO=1'`, rc 0:** exit 1, nothing written, no `FOO=` in the file (Review Focus 2).
  - **apply with `KAI_SANDBOX_BACKEND=docker` in `.env`:** no `run` call, the recreate happens.
  - **boot, key `e2b_abc`:** the block is written, there is no `up`/`run` call, exit 0.
  - **boot, `FAKE_GET_RC=1`:** the no-key block is written, exit 0 (Review Focus 5).
  - **Running twice:** the block is replaced, not duplicated (exactly one `BEGIN` line).
  - **File mode:** the env file stays `0600`.

- [ ] **Step 3: Run the tests.** `.venv/bin/pytest tests/test_kai_e2b_key_sync_script.py tests/test_state_applier_unit_file.py --tb=short -q` must pass. The second file holds `test_dockerfile_ships_every_startup_installed_ops_unit`. Check whether it expects every new `scripts/ops` file in a Dockerfile list, and satisfy it.

- [ ] **Step 4: Commit.** `git commit -m "feat(ops): write the vault's E2B key into the kai-agent engine env"`

---

### Task 4: Boot wiring, Secret Manager retired (Agnes, Terraform module)

**Files:**
- Modify: `infra/modules/customer-instance/startup-script.sh.tpl`
- Modify: `infra/modules/customer-instance/variables.tf` (203, 565, 1398-1407)
- Modify: `infra/modules/customer-instance/main.tf` (216-229, 1092, 1169-1196)
- Modify tests:
  - `tests/test_startup_kai_agent_toggle.py`
  - `tests/_startup_template_vars.py:81`
  - `tests/test_third_party_image_pins.py:80`
  - `infra/modules/customer-instance/tests/per_vm_kai_e2b_key.tftest.hcl`: delete it.
  - `infra/modules/customer-instance/tests/retired_inputs.tftest.hcl`
- Modify docs:
  - `docs/cloud-chat.md` (1355-1374)
  - `docs/planning/configuration-surface-map.md` (406, 482) and `docs/planning/configuration-surface-map.html` (802-1033): the E2B key now lives in the vault, and `<instance>-kai-e2b-key` is retired.
  - `changelog.d/kai-e2b-key-in-vault.md`: create it.

**Interfaces:**
- Consumes: `agnes-kai-e2b-key-sync.sh boot` from Task 3, at `$APP_DIR/scripts/ops/`.

- [ ] **Step 1: Change the startup script.**
  - Delete the `KAI_E2B_API_KEY=$(gcloud secrets versions access ...)` line (1790) and its mention in the comment above (1786-1788).
  - Delete `E2B_API_KEY=$KAI_E2B_API_KEY` from the `KAIENVEOF` heredoc (1971).
  - Add `KAI_SANDBOX_BACKEND=${kai_sandbox_backend}` to the main `.env` inside `%{ if kai_agent_enabled ~}` (after `KAI_AGENT_PG_MEM_LIMIT`, around 2179). The helper's `apply` mode reads it.
  - In the engine block at 2460-2482, right after `export COMPOSE_FILE="$KAI_FULL_COMPOSE_FILE"` and before the pull, insert:

```bash
    AGNES_DIR="$APP_DIR" KAI_ENV_FILE="$KAI_DIR/.env" KAI_SANDBOX_BACKEND="${kai_sandbox_backend}" \
        "$APP_DIR/scripts/ops/agnes-kai-e2b-key-sync.sh" boot $COMPOSE_PROFILES_ARG \
        || echo "WARN: could not write the kai-agent E2B key from the vault" >&2
```

  This runs after the main `docker compose up -d` (2384-2398), so the app is healthy and the vault is readable. Leave the existing template-build block unchanged: it now reads the key from the env file the helper just wrote.

- [ ] **Step 2: Retire the Terraform input.**
  - In `variables.tf`, delete the per-instance `kai_agent_e2b_key_secret = optional(string, "")` at 203 and at 565. This is pattern (a): Terraform drops undeclared object attributes, so old callers keep planning.
  - Turn the module variable at 1398-1407 into a retired variable, following `compose_ref` (1013-1033):

```hcl
variable "kai_agent_e2b_key_secret" {
  description = "RETIRED — the kai-agent E2B key is entered in Agnes server config and stored in the app's secrets vault. Must stay empty."
  type        = string
  default     = ""
  validation {
    condition     = var.kai_agent_e2b_key_secret == ""
    error_message = "kai_agent_e2b_key_secret is retired: enter the E2B key in Agnes server config (Kai E2B key) and stop passing this input."
  }
}
```

  - In `main.tf`:
    - drop both e2b terms from `local.kai_agent_secrets` (216-220), leaving only `var.kai_agent_jwt_secret`;
    - delete `local.kai_e2b_key_reserved_secrets` (222-229) and the per-VM collision precondition (1189-1196);
    - remove the E2B clause from the enabled-engine precondition at 1173 and from its `error_message`;
    - delete the `kai_agent_e2b_key_secret = ...` template variable (1092).
  - Keep `vm_kai_agent` IAM (711-717) and its `depends_on` (1276): they still grant the JWT secret.
  - Delete `tests/per_vm_kai_e2b_key.tftest.hcl`.
  - In `retired_inputs.tftest.hcl`:
    - remove `kai_agent_e2b_key_secret = "example-kai-e2b"` at line 90;
    - add a run that passes the per-instance attribute `kai_agent_e2b_key_secret = "old"` on an enabled instance and asserts the plan succeeds and the rendered startup script has no `--secret=old`;
    - add a run with module-level `kai_agent_e2b_key_secret = "old"` and `expect_failures = [var.kai_agent_e2b_key_secret]`.

- [ ] **Step 3: Fix the Python template tests.**
  - In `tests/test_startup_kai_agent_toggle.py`:
    - drop the assertions at 51, 66-69, 103 and the e2b part of 76-87;
    - replace 428 and 760 with assertions that `E2B_API_KEY=` does not appear in the rendered heredoc;
    - add one assertion that the rendered engine block calls `agnes-kai-e2b-key-sync.sh" boot` after `export COMPOSE_FILE="$KAI_FULL_COMPOSE_FILE"` and before `pull kai-agent`;
    - add one assertion that `KAI_SANDBOX_BACKEND=` is in the main `.env` heredoc when the engine is enabled;
    - keep the template-build tests at 790-865, setting `E2B_API_KEY` in the env the same way they do now.
  - Drop the `kai_agent_e2b_key_secret` render var in `tests/_startup_template_vars.py:81` and `tests/test_third_party_image_pins.py:80`.

- [ ] **Step 4: Docs and changelog.**
  - In `docs/cloud-chat.md` 1355-1374, cover:
    - the key is entered in Server config → Kai E2B key and stored in the vault;
    - the boot reads it, and after entering or changing it the operator runs `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply`, which rebuilds the template and recreates only the engine (or reboots the VM);
    - the recreate interrupts turns in flight: Docker stops the engine after 10 s, so long turns end without the engine's restart notice;
    - change the key outside working hours;
    - a key from a different E2B team cannot reach sandboxes created under the old one;
    - without a key, the engine runs with the placeholder `E2B_API_KEY=not-configured` and E2B sandbox turns fail.
  - Write the fragment:

```markdown
### Changed

- **The Kai engine's E2B API key is entered in Server config, not in GCP Secret Manager.**
  It is stored in the Agnes secrets vault and read at boot; after entering or changing it, the
  operator applies it with `agnes-kai-e2b-key-sync.sh apply`, which restarts only the Kai engine.

### Removed

- **The `kai_agent_e2b_key_secret` module input is retired.** Passing a non-empty value
  fails the plan; a per-instance value is ignored.
```

- [ ] **Step 5: Run the verification.**
  - `.venv/bin/pytest tests/test_startup_kai_agent_toggle.py tests/test_third_party_image_pins.py tests/test_changelog_integrity.py --tb=short -q`
  - `cd infra/modules/customer-instance && terraform init -backend=false && terraform validate && terraform test`
  - `python3 scripts/verify_syncmap.py`
  - `bash -n scripts/ops/agnes-kai-e2b-key-sync.sh`
  - `python3 scripts/release_cut.py --dry-run`

- [ ] **Step 6: Commit.** `git commit -m "feat(infra)!: read the kai-agent E2B key from the vault at boot"`

---

### Task 5: Agnes PR

- [ ] **Step 1:** Rebase on `origin/main` and run `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.
- [ ] **Step 2:** Open a draft PR using `.github/pull_request_template.md`. The body names the rollout order in Task 6 and the fleet follow-ups.
- [ ] **Step 3:** Run the reviews:
  - `/agnes-review` (rbac and rules reviewers);
  - a Codex review;
  - a Gemini review, because the PR changes where a credential lives and the IAM it needs.
  Verify each finding in code. Re-request Copilot after every push. Wait for green CI.

---

### Task 6: Rollout and key migration (operator procedure, no code)

The order matters. The module change must not reach an instance before its key is in the vault.

1. The Agnes PR is merged and released, and the release is promoted to every kai instance (images only; the fleet module pin still points at the old module). The app now offers the panel and the CLI. The host still boots from Secret Manager.
2. For each instance with `kai_agent = true`, copy the key into the vault. The key goes from Secret Manager through a pipe to stdin and never reaches the terminal.
   - `set` exits 2 for the placeholder `placeholder-not-in-use`. Such an instance had no real key; nothing to migrate.
   - The instances are csu-demo, kaide, l1-support, najlos-02, pentest-01, qa-baseline, rc-qa, deloitte, katz, p3, vilgain and hackathon-2026.

```bash
gcloud secrets versions access latest --secret="<slug>-kai-e2b-key" --project="<instance project>" | gcloud compute ssh "<vm>" --project="<instance project>" --zone="<zone>" --tunnel-through-iap --command 'cd /opt/agnes && sudo docker compose exec -T app python -m scripts.kai_e2b_key set'
```

3. Check that the server config panel shows "Set".
4. Fleet PR A (Task 7) moves the module pin and bumps `vm_revision` for every engine instance, so each VM is replaced in the same apply and boots the new script, which reads the key from the vault. A VM that keeps its old startup script (`ignore_changes` on `metadata_startup_script`) would fail its next boot at the Secret Manager read, because the module no longer grants that access. Schedule it outside working hours: about 5 minutes of app downtime per instance.
5. Verify each instance over IAP:
   - `sudo grep -c '^E2B_API_KEY=e2b_' /opt/agnes/kai-agent/.env` prints `1`;
   - the engine log shows `backend: "e2b"`;
   - the serial console shows the template build.
6. Live test on one dev instance with the sandbox gateway and on hackathon-2026, which has no gateway:
   - Clear the key in the panel and run `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply`. The engine is recreated with the placeholder `E2B_API_KEY=not-configured` and stays up (`docker ps` shows `kai-agent` Up a minute later), chat answers, and an E2B sandbox turn fails.
   - Re-enter the key and run `apply` again. A chat runs a sandbox turn.
   - `docker ps` shows that the `app` container's uptime did not change during either step.
7. Fleet PR B (Task 8) after every instance passes step 5.

---

### Task 7: Fleet PR A — move the module pin, stop passing the input, update the skill and runbook (fleet)

**Files (fleet repo):**
- `infra/instance/main.tf`:
  - `?ref=` at 371;
  - delete the `kai_agent_e2b_key_secret = ...` argument at 436-438;
  - remove `google_secret_manager_secret_version.kai_e2b` from `depends_on` at 481.
- `infra/instance/module-inputs.yaml`: regenerate with the script in `docs/runbooks/cut-a-release.md` §6.
- `infra/instance/tests/instance.tftest.hcl`: assertions at 407-408 and 462-463 now only check that the secret resource still exists.
- `docs/runbooks/turn-on-the-engine.md`: §5a (336-424), the 5b-to-E2B move (513-526), the verification (695-708).
- `.claude/skills/creating-a-fleet-instance/SKILL.md`: step 7 (around 116-148) and the "Common mistakes" table.

- [ ] **Step 1: Pin move.** Follow `docs/runbooks/cut-a-release.md` §6. In the same PR bump `vm_revision` in `instances/<slug>.tfvars` for every engine instance so each VM is replaced in the same apply (the startup script of an existing VM is never updated); schedule the merge outside working hours, about 5 minutes of app downtime per instance. Keep the `kai_e2b` secret resources for now: rollback is a pin revert, which needs them.

- [ ] **Step 2: Rewrite runbook §5a "Put the real E2B key in".** Keep the existing E2B API procedure that creates the key `agnes-<slug>` (OAuth refresh in `~/.e2b/config.json`, `POST https://api.$domain/api-keys` with `X-Team-ID`, the `e2b_` prefix check). Replace its final `gcloud secrets versions add "$slug-kai-e2b-key" --data-file=-` and the version listing with a pipe into the VM. The key still never reaches the terminal:

```bash
... | gcloud compute ssh "$vm" --project="$project" --zone="$zone" --tunnel-through-iap --command 'cd /opt/agnes && sudo docker compose exec -T app python -m scripts.kai_e2b_key set && sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply'
```

  Also cover these points:
  - A human can instead paste the key into Server config → Kai E2B key and then run only the `apply` part over IAP, or reboot the VM.
  - `apply` builds the sandbox template in the key's team, takes a few minutes, and prints `applied: the engine runs with the vault's E2B key`.
  - It restarts only the engine. A turn in flight is cut off (Docker stops the engine after 10 s), so change a key outside working hours.
  - A key from another E2B team cannot reach sandboxes created under the old team.
  - Rotating or removing a key is the same procedure: clear in Server config, then `apply`.
  - Replace "reboot the VM" and the `vm_revision` bump with the `apply` step; a reboot also works.
  - The verification at 695-708:
    - key present: `sudo grep -c '^E2B_API_KEY=e2b_' /opt/agnes/kai-agent/.env` answers `1`;
    - no key: the managed block shows `E2B_API_KEY=not-configured`;
    - the `curl https://api.<domain>/sandboxes` check stays.

- [ ] **Step 3: Update the skill.** In `.claude/skills/creating-a-fleet-instance/SKILL.md` step 7:
  - The step no longer depends on a secret created by PR 2's apply. It needs only the instance up with the engine on, which is still after PR 2's apply.
  - Keep the billing sub-steps (usage limit, alert, payment) unchanged.
  - Replace "pipes it into the secret" with "pipes it into the instance's vault and applies it (runbook 5a)".
  - Replace "Expect a new `enabled` version above version 1, then reboot the VM" with "Expect `applied: the engine runs with the vault's E2B key` from the `apply` step; no reboot".
  - Keep the `curl` check and the template-build check, now pointing at the `apply` output instead of the serial console.
  - In "Common mistakes":
    - delete the rows "E2B key before PR 2's apply" and "E2B key without the reboot";
    - add "Key saved in Server config without `apply`": the engine keeps the previous key, or none, until `apply` or the next boot;
    - add "Key changed during working hours": turns in flight are cut off.

- [ ] **Step 4: Verify and merge.** Run `make verify`, plus `terraform test` in `infra/instance` by hand (it is excluded from `make verify`). Do not merge until Task 6 step 2 is done for every instance.

### Task 8: Fleet PR B — delete the unused secrets and grant (fleet)

**Files (fleet repo):**
- `infra/instance/main.tf`:
  - delete `google_secret_manager_secret.kai_e2b` and its version (318-345);
  - delete `google_project_iam_member.operator_secret_versions` (494-503), whose only stated purpose was the E2B key.
- `infra/instance/tests/instance.tftest.hcl` (387, 407-408, 462-463)
- `tests/test_instance_root.py` (78-90, 134-145)
- `src/agnes_fleet/fleet_infra.py:121`: drop `"-kai-e2b-key"`, then re-apply `infra/fleet-control`.
- `docs/decisions/identities-and-fleet-infra.md:18` (T8) and `docs/decisions/instance-lifecycle.md:58`: describe the vault instead of Secret Manager.

Capability change for the `operator_members` principals, per instance project:

| Capability | Today | After |
|---|---|---|
| Add a version to any secret in the instance project (`secretVersionAdder`) | yes | no |
| Read secret versions | unchanged (whatever other roles grant) | unchanged |
| Set the E2B key | via Secret Manager + reboot | via Agnes admin (server config or the in-container CLI over IAP) + `apply` |
| Change Agnes vault rows | only as an Agnes admin, or over IAP into the app container | unchanged |

- [ ] Check that no other runbook relies on `secretVersionAdder`: `git grep -n "secretVersionAdder\|versions add" docs .claude`. If one does, keep the grant and drop only the secret resources.
- [ ] Run `make verify` and `terraform test` in `infra/instance`, and get a Gemini review (IAM). This PR destroys the `<slug>-kai-e2b-key` secrets. Merge only after Task 6 step 5 has passed on every instance.
