# Computer core (C1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every owner can have a persistent computer with Docker inside, run by the instance through Incus, that their agents' chats and runs execute in, with a screen and files the owner watches from `/computers`, proven live in a Lima lab on the development Mac.

**Architecture:** A new `computers-runner` sidecar is the only process that touches Incus (as apps-runner is for Docker); it creates one Incus instance per computer (a VM where KVM exists, an unprivileged system container with nesting elsewhere), shares the owner's data directory into it, executes the native chat runner inside it per session, relays the runner's stdio and the noVNC screen, and reports state. The app keeps computers in two Postgres tables, picks the computer for a session by the "runs as the person" rule, and swaps the docker provider for a `ComputerSandboxProvider` when the owner has one. The image is Ubuntu 24.04 provisioned once per host from `app/computer/cloud-init.yaml` and published as a local Incus alias.

**Tech Stack:** Incus 6 (LTS from Ubuntu 24.04 universe), `incus` CLI driven from Python asyncio subprocesses, FastAPI sidecar, Postgres + Alembic, the existing native runner (`app/chat/runner.py`, claude-agent-sdk), React patterns (`SplitView`, `DetailPage`, `IndexPage`), Lima on macOS (vz, nested virtualization).

**Spec:** `docs/superpowers/specs/2026-11-05-agent-computer-and-job-brief-design.md` (sections 7, 9 and 10; this plan is C1 of section 9).

## Plan set

C1 is this plan. The next plans reuse its interfaces and are written once C1 has a first commit: **Plan 2 (C2)** browser, logins, allowed sites, the hand request that waits, more computers per owner in the UI, capacity on unattended runs; **Plan 3 (C3)** boundaries, probation, the action review, the ledger; **Plan 4 (C4)** the builder; **Plan 5 (C5)** Teach a task.

## Global Constraints

- Every new capability behind a rollout `Switch(purpose="rollout", default=False, issue=<int>, introduced="2026-11-…")`; `tests/test_switches.py` enforces the fields.
- Settings are `instance.yaml` keys read on every call (`computers.*`, section 7.6 and 7.7 of the spec); secrets in the vault; no new environment variable for the app. The sidecar reuses `APPS_RUNNER_TOKEN` and the deployment's compose env, as apps-runner does.
- App state is Postgres-only: `src/repositories/computers_pg.py` behind `computers_repo()`, one Alembic revision, no `src/db.py` change; on the DuckDB app-state backend the routes answer `501 requires_postgres_backend`.
- Every route has an explicit authorization policy and a row in `src/audit_posture.py`; every audit action string is registered in `src/audit_events.py`.
- No comments in added code; the why goes in the PR description. One `changelog.d/computers.md` fragment. Glossary word: **Computer** (replaces the desk port's "Browser desk" entry, which is not on `main`).
- The sidecar never receives a path from the app that it did not build itself: shares are derived from `DATA_DIR` and the owner's email; files routes refuse `..` and absolute paths outside `/home/agent` and `/work`.
- Incus names: instance `agnes-c-<first 12 hex of computer id>`, home volume `agnes-c-<id12>-home` in pool `agnes`, profile `agnes-computer`, image alias `agnes-computer/<app version>`. Labels (Incus `user.*` config keys): `user.agnes.computer`, `user.agnes.owner`, `user.agnes.instance`.
- Kinds: `vm` (QEMU on KVM) and `container` (`security.nesting=true`, `security.syscalls.intercept.mknod=true`, `security.syscalls.intercept.setxattr=true`, never `security.privileged`). `computers.kind: auto` picks `vm` when the sidecar's probe reports KVM.
- Every PR targets `rnd`; a draft PR is opened at the first commit (CLAUDE.local.md), CI is the gate, no local full suite.

## Review Focus

Behaviours the spec implies that no task's tests covered on the first pass; each now has its test in the owning task:

1. The sidecar is down or Incus refuses: a chat of an owner with a computer must still answer, in a per-run docker sandbox, with a one-time notice in the conversation and an audit row; never a silent fallback and never a hang (Task 9).
2. A person who is not the owner runs a shared agent assigned to the owner's computer: the run never executes in that computer; it uses the runner's own default computer if they have one, else the docker sandbox (Task 7).
3. The capacity cap is reached: a start is refused `409 computer_capacity`, the message names the cap and the idle stop, and nothing else's computer is stopped (Task 7).
4. Reset or remove while a session runs in the computer: refused `409 computer_busy`; files and logins survive a reset (home volume kept) (Task 7, Task 4).
5. The files API: `..`, a symlink out of `/home/agent`, or an absolute path elsewhere is refused by the sidecar before any `incus file` call (Task 5).

---

### Task 1: Switch, settings and the tracking issue

**Files:**
- Create: `src/computers/__init__.py`, `src/computers/config.py`
- Modify: `app/switches.py` (append after `agent_vault`-style product switches), `docs/feature-flags.md`, `docs/CONFIGURATION.md`, `GLOSSARY.md`, `changelog.d/computers.md`
- Test: `tests/test_computers_config.py`

**Interfaces:**
- Produces: `src.computers.config.enabled() -> bool`; `settings() -> ComputerSettings` (frozen dataclass: `backend: str = "incus"`, `kind: str = "auto"`, `image: str`, `cpus: int = 2`, `memory_mb: int = 4096`, `disk_gb: int = 20`, `max_running: int = 5`, `max_per_owner: int = 3`, `idle_stop_minutes: int = 60`, `terminate_idle_days: int = 0`, `runner_url: str = "http://computers-runner:8791"`, `setup_script: str = ""`), read through `app.instance_config.get_value("computers", key, default=…)` on every call; `image` defaults to `f"agnes-computer/{app.version.VERSION}"`.
- Produces: switch name `computers`, config key `("features", "computers_enabled")`, `effect="live"`, `category="product"`, `editable=True`.

- [ ] **Step 1: Open the tracking issue** (ask Zdeněk before creating anything on GitHub): `gh issue create --repo keboola/agnes-the-ai-analyst --title "Computers: a persistent machine per owner, with Docker inside" --body-file -` with the spec's section 7 summary; record the number as `ISSUE`.
- [ ] **Step 2: Write the failing test** `tests/test_computers_config.py::test_defaults_and_overrides`: with no overlay, `settings().kind == "auto"`, `max_running == 5`, `image.startswith("agnes-computer/")`; with `monkeypatch` on `app.instance_config.get_value` returning `{"kind": "container", "max_running": 2}` values, `settings().kind == "container"` and `max_running == 2`; `enabled()` is `False` by default.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_computers_config.py -q` → FAIL (module missing).
- [ ] **Step 4: Implement** `src/computers/config.py` with the dataclass and the two functions; add the `Switch` to `app/switches.py` with `issue=ISSUE`, `introduced="<today>"`, description naming the routes, the sidecar and the lab.
- [ ] **Step 5: Run** `.venv/bin/pytest tests/test_computers_config.py tests/test_switches.py -q` → PASS.
- [ ] **Step 6: Docs**: a row in `docs/feature-flags.md` (format of the `agent_panel` row), the `computers.*` keys in `docs/CONFIGURATION.md`, the glossary entry **Computer** (one sentence: a person's own persistent machine their agents work in, with its own files, browser and Docker; *Avoid*: desk, sandbox, VM as the user-facing name), and `changelog.d/computers.md` with one `### Added` bullet (rewritten in Task 12).
- [ ] **Step 7: Commit** `feat(computers): switch, settings and the Computer glossary entry`.

### Task 2: The Lima lab

**Files:**
- Create: `scripts/dev/lab/agnes-lab.yaml`, `scripts/dev/lab/up.sh`, `scripts/dev/lab/provision-host.sh`, `scripts/dev/lab/incus-preseed.yaml`, `docker-compose.lab.yml`
- Modify: `docs/local-development.md` (new section "Computers lab on a Mac")

**Interfaces:**
- Produces: a Lima instance `agnes-lab` (Ubuntu 24.04 arm64 cloud image, `vmType: vz`, `nestedVirtualization: true`, `cpus: 8`, `memory: "14GiB"`, `disk: "60GiB"`, `mountType: virtiofs`, the repo mounted writable at the same absolute path, port forwards 8000 → 8000 and 8791 → 8791) with Docker CE, Incus (`apt install incus qemu-system-arm` from Ubuntu 24.04 universe), the preseed (storage pool `agnes` driver `btrfs` on a 40 GiB loop file, network `incusbr0` with `ipv4.nat=true`), the lab user in groups `docker` and `incus-admin`.
- Produces: `docker-compose.lab.yml` overlay: `computers-runner` service (built from `.`, `command: python -m services.computers_runner`, profile `computers`, mounts `/var/lib/incus/unix.socket:/var/lib/incus/unix.socket` and `data:/data`, env `APPS_RUNNER_TOKEN`, `INCUS_SOCKET=/var/lib/incus/unix.socket`, `COMPUTERS_RUNNER_LISTEN=0.0.0.0:8791`, `network_mode: host`), and for `app` the env `AGNES_INTERNAL_URL=http://app:8000`.

- [ ] **Step 1: Write** `agnes-lab.yaml` and `up.sh` (`limactl start --name agnes-lab scripts/dev/lab/agnes-lab.yaml --tty=false`, then `limactl shell agnes-lab -- bash scripts/dev/lab/provision-host.sh`).
- [ ] **Step 2: Write** `provision-host.sh`: Docker CE from `download.docker.com` apt repo, `incus` + `qemu-system-arm` (or `qemu-system-x86` on amd64), `incus admin init --preseed < incus-preseed.yaml`, add the user to `docker` and `incus-admin`, `uv` (for the image build in Task 3).
- [ ] **Step 3: Run** `bash scripts/dev/lab/up.sh`; verify: `limactl shell agnes-lab -- incus info | grep -iE 'kvm|driver'` shows `qemu` with KVM, `limactl shell agnes-lab -- incus launch images:ubuntu/24.04/cloud probe --vm && sleep 30 && incus exec probe -- uname -r` prints a kernel, `incus delete -f probe`.
- [ ] **Step 4: Bring up Agnes inside the lab**: `docker compose -f docker-compose.yml -f docker-compose.postgres.yml -f docker-compose.local-dev.yml -f docker-compose.lab.yml --profile apps --profile computers up -d` with `APPS_RUNNER_TOKEN=$(openssl rand -hex 32)`; verify `curl -s http://localhost:8000/api/health` from the Mac answers 200 (the `computers-runner` container may crash-loop until Task 4; that is expected here).
- [ ] **Step 5: Write** the `docs/local-development.md` section: prerequisites (Apple Silicon M3 or newer, macOS 15 or newer, Lima via Homebrew), the three commands, how to reach the stack, how to tear it down (`limactl delete -f agnes-lab`).
- [ ] **Step 6: Commit** `chore(lab): Lima lab with Docker and Incus for computers`.

### Task 3: The computer image

**Files:**
- Create: `app/computer/cloud-init.yaml`, `app/computer/provision.sh`, `app/computer/runner-requirements.txt`, `app/computer/computer-agent.py`, `app/computer/agnes-computer-agent.service`, `app/computer/desktop.sh`, `app/computer/README.md`, `scripts/dev/lab/build-image.sh`
- Test: `tests/test_computer_image_contract.py`

**Interfaces:**
- Produces: an Incus image alias `agnes-computer/<VERSION>` published on the host by `build-image.sh` (`incus launch images:ubuntu/24.04/cloud agnes-computer-build --vm -c cloud-init.user-data="$(cat app/computer/cloud-init.yaml)"`, wait for `cloud-init status --wait`, `incus stop`, `incus publish agnes-computer-build --alias agnes-computer/<VERSION>`, delete the build instance; `--container` builds the container flavour under the same alias with `--alias agnes-computer/<VERSION>/container`).
- Produces, inside the image: user `agent` (uid set at first boot from `user.agnes.uid`, default 1000, groups `docker`), Docker CE with `/etc/docker/daemon.json` proxy settings rendered from the instance env, `uv`-managed Python 3.13 venv at `/opt/agnes-runner/.venv` with `runner-requirements.txt` (the pip list of `app/initial_workspace_default/docker-sandbox/Dockerfile`, same pins), Node 22 and `@anthropic-ai/claude-code@2.1.286`, the desktop (Xvfb `:99`, openbox, x11vnc on 127.0.0.1:5900, websockify + noVNC on 0.0.0.0:6080 with basic auth `agnes:<COMPUTER_ACCESS_TOKEN>`), Chromium via `npx playwright install --with-deps chromium` and `@playwright/mcp@0.0.83` (wired in Plan 2), `tini`, and `computer-agent.py` on 127.0.0.1:8900 answering `GET /health → {"ok": true, "display": ":99", "docker": true}`.
- Produces: `app/computer/README.md` documenting the filesystem contract (`/work/<session id>` session dirs come from the host share; `HOME=/home/agent`; `PATH` includes `/opt/agnes-runner/.venv/bin`).

- [ ] **Step 1: Write the failing test** `tests/test_computer_image_contract.py::test_runner_requirements_match_sandbox_dockerfile`: every `pip install` pin in the sandbox Dockerfile appears verbatim in `app/computer/runner-requirements.txt` (parse the `RUN pip install` block).
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_computer_image_contract.py -q` → FAIL.
- [ ] **Step 3: Write** `runner-requirements.txt`, `cloud-init.yaml` (`packages`, `write_files` for the service, the desktop script and the agent, `runcmd` calling `provision.sh`), `provision.sh` (Docker repo, uv + python 3.13 venv, Node 22, playwright chromium, noVNC packages), `desktop.sh` (the desk entrypoint's Xvfb/openbox/x11vnc/websockify part, without Chromium start), `computer-agent.py` (stdlib `http.server`, health only), the systemd unit (runs `desktop.sh` then the agent, `Restart=always`).
- [ ] **Step 4: Run** the test → PASS.
- [ ] **Step 5: Build in the lab**: `limactl shell agnes-lab -- bash scripts/dev/lab/build-image.sh` (first run takes minutes); verify `incus image list agnes-computer` shows the alias; `incus launch agnes-computer/<VERSION> t --vm -c user.agnes.uid=1000`, then `incus exec t -- sudo -u agent docker run --rm hello-world` prints the hello text, `incus exec t -- curl -s -u agnes:x -o /dev/null -w '%{http_code}' http://127.0.0.1:6080/vnc.html` prints `401` (auth armed) and `/opt/agnes-runner/.venv/bin/python -c 'import claude_agent_sdk'` exits 0; `incus delete -f t`.
- [ ] **Step 6: Commit** `feat(computers): the agnes-computer image provisioning and the lab image build`.

### Task 4: computers-runner sidecar, lifecycle

**Files:**
- Create: `services/computers_runner/__init__.py`, `services/computers_runner/__main__.py`, `services/computers_runner/api.py`, `services/computers_runner/incus.py`, `services/computers_runner/spec.py`
- Modify: `docker-compose.yml` (service `computers-runner`, profile `computers`, same shape as the lab overlay but without `network_mode: host`; it joins `default` and mounts the socket), `pyproject.toml` only if a dependency is missing (expected: none; `httpx` and `fastapi` exist)
- Test: `tests/test_computers_runner_api.py`

**Interfaces:**
- Produces, token-gated by `X-Runner-Token` equal to `APPS_RUNNER_TOKEN` (`_check_token` as in `services/apps_runner/api.py:75`):
  - `GET /probe` → `{"incus": "<version>", "kvm": bool, "images": ["agnes-computer/<ver>", …], "pool": "agnes"}`
  - `POST /computers/{name}/up` body `ComputerSpec` → `{"name", "state", "ipv4"}`; creates the home volume if missing, launches when absent, starts when stopped, idempotent.
  - `GET /computers/{name}/status` → `{"state": "running"|"stopped"|"absent"|"error", "ipv4": str|None, "kind", "created_at", "sessions": int}`
  - `POST /computers/{name}/stop` (graceful, 60 s then force), `POST /computers/{name}/start`, `POST /computers/{name}/rm` body `{"keep_home": bool}`, `GET /computers` (instances carrying `user.agnes.instance` = this instance) → list of status rows plus labels.
  - `POST /computers/{name}/reset` → `rm(keep_home=True)` then `up` with the stored spec (sent again by the app).
- Produces: `ComputerSpec` (pydantic): `kind: Literal["vm","container"]`, `image: str`, `cpus: int`, `memory_mb: int`, `disk_gb: int`, `uid: int`, `access_token: str` (min 32 chars), `env: dict[str,str]` (proxy variables only), `shares: list[Share]` with `Share(source: str, path: str, readonly: bool)`, `labels: dict[str,str]`; `spec.render(spec) -> dict` returns the Incus config and devices: for both kinds `limits.cpu`, `limits.memory=<memory_mb>MiB`, `user.agnes.uid=<uid>`, the `user.agnes.*` labels, and `cloud-init.user-data` carrying the uid, the proxy env and `COMPUTER_ACCESS_TOKEN=<access_token>` (written by cloud-init into `/etc/agnes-computer/env`, which the desktop service reads for noVNC's basic auth); for `vm` the root device `size=<disk_gb>GiB`; device `home` (`disk`, `pool=agnes`, `source=<name>-home`, `path=/home/agent`); one `disk` device per share (`shift=true` for containers, `io.bus=virtiofs` default for VMs); for `container` the three `security.*` keys from Global Constraints.
- Produces: `incus.Incus` async wrapper: `info()`, `list(label_filter)`, `launch(name, image, config, devices, vm: bool)`, `start/stop/delete(name, force)`, `volume_create(pool, name, size_gb)`, `volume_exists`, `file_push(name, path, data: bytes, uid, mode)`, `file_pull(name, path) -> bytes`, `exec(name, cmd, env, cwd, user) -> asyncio.subprocess.Process`; every call shells out to the `incus` CLI with `--format json` where it exists and raises `IncusError(code, stderr)`.

- [ ] **Step 1: Write failing tests** in `tests/test_computers_runner_api.py` with `Incus` replaced by a recording fake: `test_up_creates_volume_launches_and_starts` (calls in order: `volume_exists→False`, `volume_create`, `launch` with `vm=True`, config contains `limits.memory=4096MiB`, device `home` path `/home/agent`, share device `shift` absent for vm); `test_up_container_kind_sets_nesting_never_privileged`; `test_token_required` (401 without the header); `test_name_must_match_prefix` (`agnes-c-` and 12 hex, else 400); `test_rm_keep_home_leaves_volume`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_computers_runner_api.py -q` → FAIL.
- [ ] **Step 3: Implement** `incus.py`, `spec.py`, `api.py` (FastAPI app, `_docker_errors`-style decorator turning `IncusError` into 502 with its code), `__main__.py` (uvicorn on `COMPUTERS_RUNNER_LISTEN`, default `0.0.0.0:8791`), the compose service.
- [ ] **Step 4: Run** the tests → PASS.
- [ ] **Step 5: Live in the lab**: `docker compose … --profile computers up -d computers-runner`, `curl -H "X-Runner-Token: $APPS_RUNNER_TOKEN" localhost:8791/probe` shows `"kvm": true` and the image alias; `curl -X POST … /computers/agnes-c-000000000001/up -d '<a spec>'` returns `running` with an IPv4; `incus list` shows it; `…/rm` with `keep_home` leaves `incus storage volume list agnes` with the home volume.
- [ ] **Step 6: Commit** `feat(computers-runner): Incus-backed computer lifecycle sidecar`.

### Task 5: computers-runner sidecar, sessions, files and the view relay

**Files:**
- Modify: `services/computers_runner/api.py`, `services/computers_runner/incus.py`
- Create: `services/computers_runner/sessions.py`, `services/computers_runner/relay.py`
- Test: `tests/test_computers_runner_sessions.py`

**Interfaces:**
- Produces (same framing as `services/apps_runner/sandbox_api.py` so `SandboxRunnerClient` logic can be reused):
  - `POST /computers/{name}/sessions/{session_id}/up` body `{"cmd": [...], "env": {...}, "cwd": "/work/<session_id>", "user": "agent"}` → starts `incus exec --cwd … --env K=V … <name> -- <cmd>` as a subprocess; `{"pid": <host-side pid>, "state": "running"}`; at most one live process per session id, else 409 `session_exists`.
  - `GET /computers/{name}/sessions/{session_id}/stream?replay=1` → chunked response of `(stream, bytes)` frames in the byte format `sandbox_stream` emits (`_demuxed_frames`), replaying the buffered output since start when `replay=1`; the per-session ring buffer holds 4 MiB.
  - `POST …/stdin` body `{"data": "<base64>"}`; `POST …/signal` body `{"signal": "STOP"|"CONT"|"TERM"|"KILL"}` (delivered with `incus exec <name> -- kill -<sig> <guest pid>`; the guest pid is read from the process's own `echo $$` preamble, see Step 3); `GET …/status` → `{"state": "running"|"exited", "exit_code": int|None}`; `GET /computers/{name}/sessions` → the live session ids.
  - `POST /computers/{name}/files` body `{"path", "data": "<base64>", "mode": "0644"}` and `GET /computers/{name}/files?path=` (a file → bytes; a directory → `[{"name","size","mtime","type"}]` via `incus exec -- python3 -c <listing>`); paths must be absolute under `/work/` or `/home/agent/`, with no `..` segment, and the resolved target (`realpath` inside the guest) must stay under the same root.
  - `GET|WS /computers/{name}/proxy/{port}/{path:path}` → relays HTTP and WebSocket to `http://<ipv4>:<port>/<path>` for `port` in `{6080, 8931}` only (noVNC now, Playwright MCP in Plan 2), adding no credentials of its own.
- Produces: `sessions.SessionProcess` (`pid`, `guest_pid`, `buffer`, `subscribers`, `exit_code`) and `relay.proxy_http(request, target)` / `relay.proxy_ws(websocket, target)`.

- [ ] **Step 1: Write failing tests**: `test_session_up_streams_stdout_and_replays` (fake `Incus.exec` returns a process that prints two lines; the stream yields both as `stdout` frames; a second stream with `replay=1` yields them again); `test_stdin_reaches_process`; `test_files_refuse_traversal` (`/work/../etc/passwd`, `/etc/passwd`, `/home/agent/../../root` → 400 `path_refused` and `Incus.file_pull` never called); `test_proxy_port_allowlist` (`/proxy/22/` → 403).
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_computers_runner_sessions.py -q` → FAIL.
- [ ] **Step 3: Implement** `sessions.py` (the exec command is wrapped as `bash -lc 'echo "__AGNES_GUEST_PID__ $$"; exec "$@"' -- <cmd>` so the first stdout line carries the guest pid and is consumed, not relayed), `relay.py` (httpx streaming for HTTP; `websockets` client for WS, bidirectional pump), the routes.
- [ ] **Step 4: Run** the tests → PASS.
- [ ] **Step 5: Live in the lab**: with a running computer, `…/sessions/s1/up` with `cmd: ["bash","-c","for i in 1 2 3; do echo $i; sleep 1; done"]` streams three frames; `…/files?path=/home/agent` lists the home; `curl -u agnes:<token> localhost:8791/computers/<name>/proxy/6080/vnc.html` returns the noVNC page.
- [ ] **Step 6: Commit** `feat(computers-runner): sessions, files and the screen relay`.

### Task 6: Data model and repository

**Files:**
- Create: `migrations/versions/0471_computers.py`, `migrations/shipped/0471_computers`, `src/models/computers.py`, `src/repositories/computers_pg.py`
- Modify: `migrations/HEAD`, `src/repositories/__init__.py` (registry list and `computers_repo()` factory, Postgres-only like `agent_execution_profiles_repo`)
- Test: `tests/db_pg/test_computers_pg.py`

**Interfaces:**
- Produces tables: `computers(id text pk, owner_user_id text not null, name text not null, kind text not null, status text not null default 'stopped', incus_name text not null unique, image text not null, cpus int, memory_mb int, disk_gb int, is_default bool not null default false, access_token_ref text, allowed_origins jsonb not null default '[]', last_used_at timestamptz, created_at timestamptz, updated_at timestamptz)` with a partial unique index `(owner_user_id) where is_default`; `computer_assignments(agent_id text pk, computer_id text not null references computers(id) on delete cascade, assigned_by text, created_at timestamptz)`.
- Produces `ComputersPgRepository`: `create(owner_user_id, name, kind, image, cpus, memory_mb, disk_gb, is_default) -> dict`, `get(computer_id) -> dict|None`, `get_default(owner_user_id) -> dict|None`, `list_for_owner(owner_user_id) -> list[dict]`, `list_all() -> list[dict]`, `update(computer_id, **fields) -> dict`, `touch(computer_id)` (sets `last_used_at = now()`), `delete(computer_id)`, `assign(agent_id, computer_id, assigned_by)`, `unassign(agent_id)`, `assignment(agent_id) -> dict|None`, `assignments_for(computer_id) -> list[dict]`, `idle_since(minutes) -> list[dict]` (running computers with `last_used_at` older than the cutoff).
- Status values: `stopped`, `starting`, `running`, `hibernated`, `error`.

- [ ] **Step 1: Write failing tests** in `tests/db_pg/test_computers_pg.py` (fixture style of `tests/db_pg/test_agent_execution_profiles_pg.py`): `test_one_default_per_owner` (a second `is_default=True` for the same owner raises `IntegrityError`), `test_assignment_is_one_computer_per_agent` (assign twice replaces), `test_delete_cascades_assignments`, `test_idle_since_filters_by_last_used_and_status`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/db_pg/test_computers_pg.py -q` → FAIL.
- [ ] **Step 3: Implement** the migration (`alembic revision`, then `python3 scripts/dev/renumber_migration.py` so it sits on the base head and the `shipped` marker exists), the ORM model, the repository and its factory.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/db_pg/test_computers_pg.py tests/test_alembic_revision_ratchet.py tests/test_backend_split_guard.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(computers): tables and repository for computers and assignments`.

### Task 7: The computers service

**Files:**
- Create: `src/computers/service.py`, `src/computers/runner_client.py`, `src/computers/errors.py`
- Modify: `src/audit_events.py` (append `computer.create`, `computer.start`, `computer.hibernate`, `computer.reset`, `computer.remove`, `computer.assign`, `computer.fallback`), `app/instance_config.py` only if `get_value` needs no change (expected none)
- Test: `tests/test_computers_service.py`

**Interfaces:**
- Produces `ComputersRunnerClient(base_url, token)` (async, httpx) mirroring Task 4 and 5 routes: `probe()`, `up(name, spec)`, `status(name)`, `stop(name)`, `start(name)`, `rm(name, keep_home)`, `reset(name, spec)`, `list_computers()`, `session_up(name, session_id, cmd, env, cwd)`, `session_stream(name, session_id, replay)`, `session_stdin(name, session_id, data)`, `session_signal(name, session_id, signal)`, `session_status(name, session_id)`, `write_file`, `read_file`, `list_files`, `proxy_url(name, port, path)`; raises `ComputersRunnerUnavailable` on connection errors and `ComputersRunnerError(status, detail)` otherwise.
- Produces `errors.ComputerError(status_code, code, message)` with codes `computers_disabled`, `computer_not_found`, `computer_capacity`, `computer_busy`, `computer_kind_unavailable`, `computer_limit_per_owner`, `computers_runner_unavailable`, `agent_not_owned`. The capacity message reads "All <max> computers are running; one starts again when another has been idle for <idle_stop_minutes> minutes."
- Produces the state mapping the service applies to sidecar answers: sidecar `running` → `running`, `stopped` → `hibernated`, `absent` → `stopped`, `error` → `error`; `starting` is set by the service between `up` and the first `running` status.
- Produces `service` functions (sync, called from routes and the worker; async wrappers where the provider needs them):
  - `ensure_default(owner_user_id) -> dict` (creates the row with `is_default=True`, name "My computer", kind from settings and the probe; no Incus call yet)
  - `create(owner_user_id, name, kind) -> dict` (refuses past `max_per_owner`)
  - `start(computer) -> dict` (capacity: count rows with status in `starting|running` < `max_running` else `computer_capacity`; builds the `ComputerSpec` from settings, the owner's email → share `source=path=<DATA_DIR>/users/<email>`, `uid` from the data dir owner, a fresh 43-char `access_token` stored in the vault under `computers/access_token/<id>`; `up`; sets `running`)
  - `hibernate(computer)`, `reset(computer)` and `remove(computer)` (each refuses with `computer_busy` when the sidecar reports live sessions; `reset` passes `keep_home=True` and relaunches with the image `settings().image` names, which is how a newer image reaches an existing computer; `remove` passes `keep_home=False`)
  - `assign(agent_id, computer_id, actor_user_id)`, `unassign(agent_id)`
  - `computer_for_run(agent: dict|None, person_user_id: str) -> dict|None`: the person's assigned computer for that agent when they own the agent, else the person's own default when `enabled()` and they have one, else `None`; never another person's computer
  - `view_url(computer, path) -> str` (the sidecar proxy URL for port 6080)
  - `touch(computer)` and `sweep_idle() -> dict` (hibernate `idle_since(idle_stop_minutes)`, terminate past `terminate_idle_days` when > 0)

- [ ] **Step 1: Write failing tests** with a fake client and the DuckDB-free repo fake: `test_start_refuses_at_capacity` (two running, `max_running=2` → `ComputerError.code == "computer_capacity"`, no `up` call), `test_computer_for_run_never_returns_another_persons_computer` (agent owned by A assigned to A's computer, run for B → B's default or `None`), `test_reset_refused_while_sessions_live` (`computer_busy`), `test_reset_keeps_home` (`rm(keep_home=True)` then `up`), `test_create_refuses_past_per_owner_limit`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_computers_service.py -q` → FAIL.
- [ ] **Step 3: Implement** the three modules; audit through `write_audit` with the new actions.
- [ ] **Step 4: Run** the tests and `.venv/bin/pytest tests/test_audit_catalog.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(computers): lifecycle service, runner client and the runs-as-the-person rule`.

### Task 8: REST, CLI, posture and the OpenAPI snapshot

**Files:**
- Create: `app/api/computers.py`, `cli/commands/computer.py`
- Modify: `app/main.py` (include the router and the view router), `src/audit_posture.py` (one row per route), `cli/main.py` (register the `computer` group), `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` (`make update-openapi-snapshot`), `tests/test_route_auth_guard.py` only for the view WebSocket exemption if the guard needs it
- Test: `tests/test_computers_api.py`

**Interfaces:**
- Produces routes (all behind `require_browser_desk_enabled`-style `require_computers_enabled` → `404 computers_disabled`; `501 requires_postgres_backend` on DuckDB):
  - `GET /api/v1/computers` (mine; `require_session_or_user_pat`), `POST /api/v1/computers` body `{name, kind?}` (interactive session only, `deny_non_human`), `GET /api/v1/computers/{computer_id}` (owner, or admin read), `POST …/start`, `POST …/hibernate`, `POST …/reset`, `DELETE …` (owner, interactive), `PUT /api/v1/computers/{computer_id}/agents` body `{agent_ids: [...]}` (owner's own agents only), `GET …/files?path=` (owner), `GET …/services` (owner; `docker ps --format '{{json .}}'` through a session exec, parsed) and `POST …/services/{container}/stop`, `GET /api/admin/computers` (`require_admin`; every computer with owner email, status, last use, and `capacity: {running, max}`).
  - `GET /computers/{computer_id}/view/{path:path}` and its WebSocket (the desk port's `view_router` shape, `include_in_schema=False`, owner only, `embedded=1` framing exemption as `app/middleware/frame_embedding.py` allows for the desk), relaying to `service.view_url` with basic auth `agnes:<access token>` added upstream.
  - Pydantic: `ComputerOut(id, name, kind, status, is_default, cpus, memory_mb, disk_gb, last_used_at, created_at, view_path, agents: list[{id, name}])`, `ComputerCreate`, `ComputerAgentsBody`, `ServiceOut(name, image, status, ports)`, `FileEntryOut`.
- Produces CLI `agnes computer list|show|create|start|hibernate|reset|remove|assign <agent> --computer <id>|files <id> [path]|services <id>` with one-line help per the command-UX standard.

- [ ] **Step 1: Write failing tests** on `seeded_app`: `test_routes_404_when_switch_off`, `test_owner_sees_only_their_computers`, `test_other_person_gets_404_on_someone_elses_computer`, `test_assign_refuses_agents_the_owner_does_not_own` (422 `agent_not_owned`), `test_admin_list_reports_capacity`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_computers_api.py -q` → FAIL.
- [ ] **Step 3: Implement** the router, the view relay, the posture rows (writes `computer.<verb>`, reads `exempt:self` for own-computer GETs, `admin.read` for the admin list), the CLI group.
- [ ] **Step 4: Regenerate** `make update-openapi-snapshot` and `pnpm --dir web gen:api`; `python scripts/list_untyped_api_routes.py --write` must show no new untyped route.
- [ ] **Step 5: Run** `.venv/bin/pytest tests/test_computers_api.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_openapi_snapshot.py tests/test_cli_help_panels.py -q` → PASS.
- [ ] **Step 6: Commit** `feat(computers): REST, CLI, audit posture and the screen view`.

### Task 9: The computer sandbox provider and the manager

**Files:**
- Create: `app/chat/computer_provider.py`
- Modify: `app/chat/manager.py` (provider selection; every `self._provider.<method>(…handle…)` call goes through a new `_provider_for(live)`), `app/main.py:2689` region (construct `ComputerSandboxProvider` beside the docker one when `computers` is on), `app/chat/types.py` or `LiveSession` (a `provider_kind: str` field, `"docker"|"computer"`), `app/chat/workspace_prompt.py` (one rail line telling the agent it is on its owner's computer with Docker)
- Test: `tests/test_chat_computer_provider.py`, `tests/test_chat_manager_computer_selection.py`

**Interfaces:**
- Produces `ComputerSandboxProvider(client: ComputersRunnerClient, data_dir: Path)` implementing `SandboxProvider`:
  - `spawn(*, workdir, env, argv, sandbox_template=None, computer: dict) -> ComputerSessionHandle`: `service.start(computer)` when not running; stage `runner.py` on the host exactly as `DockerSandboxProvider._stage_runner(workdir)` does (the owner's data-dir share makes it visible inside the computer at the same path, so no sidecar file write is needed); `session_up(name, session_id=env["AGNES_SESSION_ID"], cmd=argv, env=env + {"HOME": "/home/agent", "PATH": "/opt/agnes-runner/.venv/bin:/usr/local/bin:/usr/bin:/bin"}, cwd=str(workdir))`; `touch(computer)`; returns a handle whose `stdin`, `stdout`, `stderr`, `files()`, `wait()`, `kill()` mirror `DockerSandboxHandle` (a writer over `session_stdin`, `_StreamReaderAdapter` over `session_stream`, `files()` over the sidecar files routes).
  - `pause(handle)` → `session_signal("STOP")` and detach; `resume(sandbox_id, runner_pid, env)` → `session_signal("CONT")` and reattach with `replay=False`; `destroy(sandbox_id)` → `session_signal("KILL")` (the computer stays up); `verify_terminated` from `session_status`; `prepare(chat_id, user_email)` → `service.start` of the person's computer in the background (`True` when started); `keepalive` touches the computer.
  - `enforces_action_mode = True` (same runner, same hook).
  - `sandbox_id` format `computer:<computer id>:<session id>` so the manager's sweeps can tell the two providers apart.
- Produces manager behaviour: in `_spawn_runner`, `computer = service.computer_for_run(agent_row, session.user_id)`; when not `None` and the computer provider exists, spawn there with `provider_kind="computer"`; a `ComputersRunnerUnavailable` or `ComputerError` during spawn falls back to the docker provider, writes `computer.fallback` to the audit log, and prepends a one-time notice to the conversation (the `artifact_state_notes` one-time-note path) reading "Your computer is unavailable right now, so this conversation runs in a temporary sandbox without its files and services."; co-drive and channel-seat sessions always use docker.

- [ ] **Step 1: Write failing tests**: `test_spawn_execs_runner_inside_the_computer` (fake client records `session_up` with the session id, cwd = workdir, `HOME=/home/agent`), `test_pause_and_resume_signal_the_guest_process`, `test_destroy_kills_only_the_session`; manager: `test_owner_session_uses_computer_when_assigned`, `test_codrive_session_uses_docker`, `test_runner_unavailable_falls_back_with_notice_and_audit`.
- [ ] **Step 2: Run** both test files → FAIL.
- [ ] **Step 3: Implement** the provider, the manager selection and fallback, the construction in `app/main.py`, the rail line.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_chat_computer_provider.py tests/test_chat_manager_computer_selection.py tests/test_chat_runner.py -q` → PASS.
- [ ] **Step 5: Live in the lab**: switch `computers` on in the overlay `instance.yaml`, `chat.provider: docker`; as `dev@localhost` open a chat, ask the agent to run `docker run -d --name pg -e POSTGRES_PASSWORD=x postgres:16` and then `docker exec pg psql -U postgres -c 'select 1'`; the answer shows `1`; `incus exec agnes-c-… -- sudo -u agent docker ps` on the host lists `pg`; a second chat sees the same container.
- [ ] **Step 6: Commit** `feat(chat): run an owner's conversations inside their computer`.

### Task 10: Idle sweep and last use

**Files:**
- Modify: `app/worker/kinds.py` (job kind `computers-idle-sweep`, every 5 minutes, calls `service.sweep_idle()`), `services/scheduler/__main__.py` only if kinds need registering there (follow the desk port's `browser-desk-idle-sweep` precedent in `origin/hack-port/browser-desk`)
- Test: `tests/test_computers_sweep.py`

**Interfaces:**
- Consumes `service.sweep_idle()` from Task 7 and `touch()` calls from Task 9.
- Produces: the sweep hibernates a running computer whose `last_used_at` is older than `idle_stop_minutes` and that has no live sessions; a computer with live sessions is touched instead; `terminate_idle_days > 0` removes computers hibernated longer than that (home kept, audit `computer.remove` with `reason=idle`).

- [ ] **Step 1: Write failing tests**: `test_sweep_hibernates_idle_without_sessions`, `test_sweep_skips_computer_with_live_sessions`, `test_sweep_terminates_after_days_when_set`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `tests/test_computers_sweep.py tests/test_worker_kinds.py` → PASS.
- [ ] **Step 5: Commit** `feat(computers): idle sweep hibernates and terminates computers`.

### Task 11: The `/computers` page and the agent's Computer tab

**Files:**
- Create: `web/pages/computers.json`, `web/src/routes/computers/index.tsx`, `web/src/features/computers/api.ts`, `web/src/features/computers/model.ts`, `web/src/features/computers/ComputersList.tsx`, `web/src/features/computers/ComputerDetail.tsx`, `web/src/features/computers/ComputerScreen.tsx`, `web/src/features/computers/FilesSection.tsx`, `web/src/features/computers/ServicesSection.tsx`, `web/src/features/computers/NewComputerDialog.tsx`, `web/src/features/computers/model.test.ts`
- Modify: the rail definition (find it with `grep -rn "\"/agents\"\|'/agents'" web/src --include='*.tsx' --include='*.ts' | grep -viE 'test|features/chat'`), `web/src/features/agent-conversation/AgentPanel.tsx` (a **Computer** tab that embeds `ComputerScreen` of the agent's computer and shows "Runs on: <name> · change"), `web/src/features/agents-list/AgentDetail.tsx` (assignment line)
- Test: `web/src/features/computers/model.test.ts`; `pnpm --dir web check`

**Interfaces:**
- Consumes the Task 8 routes through `components['schemas']` types.
- Produces: page record `{path: "/computers", route: {spa: true, title: "Computers", chrome: "app", guard: "computers", app_screen: true, full_width: true, sheet: true}}`; the route renders `SplitView` (D29): `ComputersList` (one `ListRow` per computer: name, `StatusMark` from `computerStatus()`, last use with `Timestamp`, a quiet "Default" badge) and `ComputerDetail` as a `DetailPage` with sections **Screen** (`ComputerScreen`: iframe of `view_path` with `embedded=1`, a Start button when hibernated), **Files** (`IndexBody` table of `FileEntryOut`, breadcrumb navigation, download link), **Services** (`ActivityList` table of running containers with a Stop row action), **Agents** (ResourceChips of assigned agents, "Assign…" picker of the owner's agents), **Settings** (kind, cpus, memory, disk as facts; Reset and Remove in the ⋯ menu behind `ConfirmAction`); header primary action **New computer** (`NewComputerDialog`: name, kind when the probe offers both).
- Produces `model.ts`: `computerStatus(row): {tone, label}` mapping `running → ready "Running"`, `starting → running "Starting"`, `hibernated|stopped → stopped "Asleep"`, `error → failed "Failed"`; `capacityLine(capacity)`.

- [ ] **Step 1: Write the failing test** `model.test.ts`: `computerStatus` for the five statuses and `capacityLine({running: 5, max: 5})` → "5 of 5 running · new starts wait for an idle one".
- [ ] **Step 2: Run** `pnpm --dir web test -- computers` → FAIL.
- [ ] **Step 3: Implement** the files above from the catalogue only (no page CSS, no native elements); run `scripts/dev/ui_review_gate.py` expectations: no new file under `web/src/patterns/`.
- [ ] **Step 4: Run** `pnpm --dir web check` and the archetype guard tests → PASS.
- [ ] **Step 5: Live in the lab**: `http://localhost:8000/computers` lists "My computer", Screen shows the desktop, Files lists `/home/agent`, Services lists `pg` from Task 9 and Stop removes it; the agent panel's Computer tab shows the same screen.
- [ ] **Step 6: Commit** `feat(web): the Computers page and the agent's Computer tab`.

### Task 12: Docs, C4, user docs and the done check

**Files:**
- Create: `app/user_docs/computers.md`, `docs/computers.md`
- Modify: `app/documentation.py` (register the user doc), `docs/README.md` (index line), `docs/c4/l2/containers.dsl` (`computersRunner` container and `computer` container, next to `appsRunner` and `sandbox`), `docs/c4/model/relationships.dsl` (`gateway -> computersRunner "Starts the computer; runs the session; stdin and frame stream" "HTTP"`, `computersRunner -> computer "Creates, starts, hibernates, resets; exec, files, screen relay" "Incus socket"`), `docs/architecture.md` (one paragraph under Services), `docs/on-prem-deployment.md` (Incus host requirements, KVM note, kinds), `changelog.d/computers.md` (final text), `docs/ecosystem-map.md` only if the fleet startup script changes (it does not in C1)
- Test: `python3 scripts/c4.py generate` produces no diff after commit; `python3 scripts/verify_syncmap.py` clean

**Interfaces:** consumes everything above; produces the user-facing words the Plan 2 UI reuses: *Computer*, *Asleep*, *Start*, *Reset keeps your files and logins*.

- [ ] **Step 1: Write** `app/user_docs/computers.md` (what a computer is, the first one, watching the screen, files, services, more computers and assigning agents, what Reset and Remove do, where it runs when the computer is unavailable) and `docs/computers.md` for operators (Incus install on Ubuntu 24.04, `computers.kind` and KVM, the E2 note, capacity and limits, the image build, backups of the home volumes).
- [ ] **Step 2: Update** the C4 DSL and run `python3 scripts/c4.py generate`; commit the regenerated figures.
- [ ] **Step 3: Run** `python3 scripts/verify_syncmap.py` and fix what it names (expected: the user-doc row, the changelog fragment, the CLI↔REST pairing).
- [ ] **Step 4: Done check in the lab** (the spec's 7.10 criterion): from `http://localhost`, an owner opens their computer, watches the agent in it, the agent starts a Postgres with `docker run` and queries it, and a scheduled run of an agent assigned to that computer (`agnes agent schedule` with "run now") executes in the same computer (`incus exec … -- ps aux | grep runner.py` shows the run's session id while it runs). Record the commands and their output in the PR description.
- [ ] **Step 5: Commit** `docs(computers): user and operator docs, C4 model and changelog`; open the draft PR against `rnd` if not yet open; `python3 scripts/dev/pr_next_step.py <N>`.

## Not in this plan

Browser tools, saved logins, allowed sites and the hand request (Plan 2); per-agent screens and the shared login store (C6); snapshots on demand and on a schedule, and the Snapshots section (Plan 2, once the home volume shape has run for a while); a limit on the number of nested containers (Docker inside has no such knob; the memory and CPU limits bound it for now); deleting a person's computers with their account after an export (with the account-deletion work); the fleet startup script installing Incus and the `machine_type` change for KVM (a fleet PR after the lab proves the shape, rule 14); a CI-built Incus image published with the release (the local alias build in Task 3 is the C1 answer; the release pipeline follows once the image is stable); the `computers.setup_script` hook (read in Task 1, applied in a later plan).
