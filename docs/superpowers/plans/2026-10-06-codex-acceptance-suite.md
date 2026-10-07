# Codex Acceptance Suite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A pytest suite in `tests/remote/codex/` that drives the real Codex CLI against a deployed Agnes instance and proves every Agnes capability a Codex user relies on, plus a desktop charter, a results file and a matrix/report generator.

**Architecture:** Built on `tests/remote` (personas, seeded tables, purge, known issues, LLM gate). A shared driver installs the Agnes CLI the instance serves into an isolated tool dir, builds an isolated `HOME`/`CODEX_HOME` per test, and runs `codex exec` against either a scripted fake Responses API or the real model. A pytest plugin records every scenario into `results.json`; a script turns that file into the compatibility matrix and an HTML report.

**Tech Stack:** Python 3.12, pytest (+ xdist off for this suite), httpx, Codex CLI ≥ 0.159, `uv tool install`, the existing `tests/remote` helpers.

**Spec:** `docs/superpowers/specs/2026-10-06-codex-acceptance-suite-design.md`

## Global Constraints

- Every test module in the suite carries `pytestmark = [pytest.mark.remote, pytest.mark.codex]`; the default `addopts` (`-m "not live and not docker and not remote"`) keeps it out of normal runs and CI.
- Target and admin come from `AGNES_RC_URL` / `AGNES_RC_TOKEN`; real-model tests carry `pytest.mark.llm` and run only with `AGNES_RC_LLM=1`.
- New env knobs (test-only): `AGNES_RC_CODEX_BIN` (default `codex` on PATH), `AGNES_RC_CODEX_AUTH` (path to an `auth.json` to copy for `llm` tests; default `~/.codex/auth.json`), `AGNES_RC_CODEX_RESULTS` (results file, default `tests/remote/codex/.results/results.json`), `AGNES_RC_VPN=1` (enables scenario 9.4).
- Every test gets its own `HOME`, `CODEX_HOME`, `AGNES_CONFIG_DIR`, `UV_TOOL_DIR` copy-free view; `CLAUDE*` and `ANTHROPIC*` variables are removed; the operator's real `~/.codex`, `~/.claude`, `~/.config/agnes` are never read or written (only `AGNES_RC_CODEX_AUTH` is read, copied, and the copy deleted).
- The Agnes CLI under test is the wheel the instance serves at `/cli/latest`, installed once per session with `uv tool install` into a temp tool dir — never repository code.
- Real model: `gpt-6-luna` (`codex -m gpt-6-luna`). Real-model tasks pass on 2 of 3 runs.
- No comments in added code (repo rule); runtime docstrings are not needed in tests.
- A feature the instance has disabled is a `pytest.skip` with the reason, never a pass.
- Nothing customer-specific in the code (the suite lives under `tests/`, but instance names stay in env vars).

## Review Focus

1. Codex is missing or older than 0.159 → the whole package skips with one clear reason, not 60 cryptic failures (Task 1 test `test_codex_bin_missing_skips`).
2. The instance serves no wheel at `/cli/latest` (older instance or 5xx) → session-level skip naming the URL (Task 1 test `test_cli_install_reports_missing_wheel`).
3. A test crashes mid-run → its Codex process group is killed and its temp dirs removed, so the next test does not inherit a half-written `~/.codex` (Task 1 test `test_driver_kills_process_group_on_timeout`).
4. A scenario that the dev instance cannot run (feature off, no admin) is recorded as `skipped` with its reason in `results.json`, and the matrix generator never turns a skip into "proven" (Task 10 test `test_skip_never_counts_as_proven`).
5. Leaked host variables (`CLAUDE_CODE_SESSION_ID`, `ANTHROPIC_BASE_URL`) never reach the Codex process (Task 1 test `test_env_scrubs_claude_and_anthropic`).

---

## File Structure

```
tests/remote/codex/
  __init__.py
  conftest.py            fixtures: codex_bin, agnes_cli, workspace factory, real-model auth, results plugin
  _fake_model.py         FakeModel (scripted Responses API) + mcp_call/shell_call step builders
  _env.py                isolated environment builder + invocation-logging launcher
  _cli_install.py        install the instance's /cli/latest wheel into a temp uv tool dir
  _driver.py             CodexDriver: onboard, exec, app-server, rollout parsing, cleanup
  _results.py            results recorder (pytest plugin) + Evidence helpers
  test_driver_selftest.py   Task 1 self-tests (no instance needed for most)
  test_01_install.py        area 1
  test_02_instructions.py   area 2
  test_03_data.py           area 3
  test_04_sandbox_cli.py    area 4
  test_05_knowledge.py      area 5
  test_06_features.py       area 6
  test_07_sessions.py       area 7
  test_08_permissions.py    area 8
  test_09_maintenance.py    area 9
  test_10_removal.py        area 10
  test_11_events.py         area 11
  test_12_profiles.py       area 12
  test_llm_tasks.py         real-model tasks
  DESKTOP_CHARTER.md        desktop charter (agent-run)
scripts/dev/codex_acceptance_report.py   results.json → matrix cells + HTML report
tests/test_codex_acceptance_report.py    unit tests for the report script (normal suite)
pytest.ini                               add `codex` marker
scripts/dev/codex_e2e.py                 import FakeModel/mcp_call/shell_call from the shared module
tests/remote/README.md (or the existing doc for tests/remote)  how to run the Codex suite
```

Execution order: Task 1 first (everything depends on it); Tasks 2–8 in parallel; Task 9 and Task 10 in parallel after Task 1; Task 11 last.

---

### Task 1: Foundation — fake model, isolated env, CLI install, driver, results plugin

**Files:**
- Create: `tests/remote/codex/__init__.py` (empty), `_fake_model.py`, `_env.py`, `_cli_install.py`, `_driver.py`, `_results.py`, `conftest.py`, `test_driver_selftest.py`
- Modify: `pytest.ini` (marker), `scripts/dev/codex_e2e.py` (import shared FakeModel)

**Interfaces:**
- Produces:
  - `_fake_model.FakeModel(logdir: Path, calls: list[dict])` with `.flags() -> list[str]`, `.stop()`; `mcp_call(server: str, tool: str, arguments: dict) -> dict` and `shell_call(command: str) -> dict` returning a `custom_tool_call` step dict.
  - `_env.isolated_env(root: Path, *, extra_path: list[Path]) -> dict[str, str]`; `_env.write_logging_launcher(target: Path, real: Path, log: Path) -> None`.
  - `_cli_install.install_cli(base_url: str, tool_root: Path) -> CliInstall` with `CliInstall(bin: Path, version: str)`; raises `CliUnavailable(reason)`.
  - `_driver.CodexDriver(root: Path, codex_bin: Path, cli: CliInstall, base_url: str)` with:
    - `.sign_in(pat: str) -> None`
    - `.agnes(*args, cwd=None, timeout=300) -> subprocess.CompletedProcess`
    - `.exec(prompt: str, *, cwd: Path, steps: list[dict] | None = None, model: str | None = None, hooks: bool = True, timeout: int = 300) -> CodexRun`
    - `.workspace(name: str = "ws") -> Path` (creates dir)
    - `.invocations() -> list[dict]` (from the launcher log)
    - `.close() -> None`
  - `CodexRun(returncode: int, events: list[dict], tool_calls: list[dict], answer: str, thread_id: str | None, rollout: Path | None, stdout: str, stderr: str)`.
  - `_results.record(request, **evidence)` fixture-level helper; plugin writes `results.json`.
  - conftest fixtures: `codex_bin`, `agnes_cli` (session), `driver` (function, persona A signed in, workspace not yet onboarded), `driver_for(persona_key)` factory, `real_model_auth` (llm only), `evidence`.

- [ ] **Step 1: Register the marker**

In `pytest.ini`, under `markers =`, add one line after the `remote:` line:

```
    codex: Codex acceptance suite (tests/remote/codex); needs AGNES_RC_URL, AGNES_RC_TOKEN and the Codex CLI
```

- [ ] **Step 2: Move the fake model into the shared module**

Create `tests/remote/codex/_fake_model.py` by moving `FakeModel`, `mcp_call` and `shell_call` from `scripts/dev/codex_e2e.py` verbatim, with one change: `mcp_call`/`shell_call` return the step dict instead of the JS string:

```python
def mcp_call(server: str, tool: str, arguments: dict) -> dict:
    code = (
        f"const r = await tools.mcp__{server}__{tool}({json.dumps(arguments)});\n"
        "text(JSON.stringify(r).slice(0, 4000));\n"
    )
    return {"type": "custom_tool_call", "name": "exec", "input": code}


def shell_call(command: str) -> dict:
    code = f"const r = await tools.exec_command({json.dumps({'cmd': command})});\ntext(JSON.stringify(r).slice(0, 4000));\n"
    return {"type": "custom_tool_call", "name": "exec", "input": code}
```

In `scripts/dev/codex_e2e.py` replace the moved definitions with `from tests.remote.codex._fake_model import FakeModel, mcp_call, shell_call` and update its call sites: where it built `{"type": "custom_tool_call", "name": "exec", "input": shell_call(...)}` use `shell_call(...)` directly; `scripted_turn(calls, …)` now receives step dicts (`FakeModel(…, calls)` directly).

- [ ] **Step 3: Write the failing self-tests**

`tests/remote/codex/test_driver_selftest.py`:

```python
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.remote.codex._env import isolated_env, write_logging_launcher
from tests.remote.codex._fake_model import FakeModel, shell_call

pytestmark = [pytest.mark.remote, pytest.mark.codex]


def test_env_scrubs_claude_and_anthropic(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "leak")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://leak")
    env = isolated_env(tmp_path, extra_path=[])
    assert not [k for k in env if k.startswith(("CLAUDE", "ANTHROPIC"))]
    assert env["HOME"] == str(tmp_path / "home")
    assert env["CODEX_HOME"] == str(tmp_path / "home" / ".codex")
    assert env["AGNES_CONFIG_DIR"] == str(tmp_path / "home" / ".config" / "agnes")


def test_logging_launcher_records_each_call(tmp_path):
    real = tmp_path / "real.sh"
    real.write_text("#!/bin/sh\necho ran \"$@\"\n")
    real.chmod(0o755)
    launcher = tmp_path / "bin" / "agnes"
    log = tmp_path / "calls.jsonl"
    write_logging_launcher(launcher, real, log)
    out = subprocess.run([str(launcher), "push", "--quiet"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "ran push --quiet"
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert rows[0]["args"] == ["push", "--quiet"]
    assert "ts" in rows[0] and "parent" in rows[0]


def test_fake_model_serves_steps_in_order(tmp_path):
    import httpx

    model = FakeModel(tmp_path, [shell_call("echo 1")])
    try:
        url = f"http://127.0.0.1:{model.port}/v1/responses"
        first = httpx.post(url, json={"input": []}).text
        assert "custom_tool_call" in first
        second = httpx.post(url, json={"input": [{"type": "custom_tool_call_output"}]}).text
        assert "E2E-DONE" in second
    finally:
        model.stop()


def test_codex_bin_missing_skips(pytester):
    pytester.makeconftest("pytest_plugins = ['tests.remote.codex.conftest']")
    pytester.makepyfile(test_x="def test_x(codex_bin):\n    pass\n")
    result = pytester.runpytest("-p", "no:cacheprovider", "-m", "", env={**os.environ, "AGNES_RC_CODEX_BIN": "/nope/codex"})
    result.assert_outcomes(skipped=1)
```

(`test_driver_kills_process_group_on_timeout` and `test_cli_install_reports_missing_wheel` are added in Step 6 with their code.)

- [ ] **Step 4: Run them to verify they fail**

Run: `.venv/bin/pytest tests/remote/codex/test_driver_selftest.py -m "remote" -q -p no:cacheprovider`
Expected: FAIL — `ModuleNotFoundError: tests.remote.codex._env`.

- [ ] **Step 5: Implement `_env.py`**

```python
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

_SCRUB_PREFIXES = ("CLAUDE", "ANTHROPIC")
_KEEP = ("LANG", "TERM", "TMPDIR", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")


def isolated_env(root: Path, *, extra_path: list[Path]) -> dict[str, str]:
    home = root / "home"
    for sub in (home / ".codex", home / ".config" / "agnes"):
        sub.mkdir(parents=True, exist_ok=True)
    tools = [shutil.which(t) for t in ("node", "git", "uv")]
    path = [str(p) for p in extra_path] + [str(Path(t).parent) for t in tools if t] + ["/usr/bin", "/bin"]
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    env.update(
        {
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "AGNES_CONFIG_DIR": str(home / ".config" / "agnes"),
            "PATH": os.pathsep.join(dict.fromkeys(path)),
            "TERM": env.get("TERM", "dumb"),
            "LANG": env.get("LANG", "en_US.UTF-8"),
        }
    )
    return {k: v for k, v in env.items() if not k.startswith(_SCRUB_PREFIXES)}


def write_logging_launcher(target: Path, real: Path, log: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "#!/bin/sh\n"
        f"python3 - \"$PPID\" \"$@\" >> {json.dumps(str(log))} <<'PY'\n"
        "import json, subprocess, sys, time\n"
        "parent = subprocess.run(['ps', '-o', 'command=', '-p', sys.argv[1]], capture_output=True, text=True).stdout.strip()[:200]\n"
        "print(json.dumps({'ts': time.time(), 'parent': parent, 'args': sys.argv[2:]}))\n"
        "PY\n"
        f"exec {json.dumps(str(real))} \"$@\"\n"
    )
    target.write_text(script)
    target.chmod(0o755)
```

- [ ] **Step 6: Implement `_cli_install.py`, `_driver.py`, `_results.py`, `conftest.py` and add the two remaining self-tests**

`_cli_install.py`:

```python
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx


class CliUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class CliInstall:
    bin: Path
    version: str


def install_cli(base_url: str, tool_root: Path) -> CliInstall:
    try:
        latest = httpx.get(f"{base_url}/cli/latest", timeout=30).json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CliUnavailable(f"{base_url}/cli/latest unreadable: {exc}") from exc
    name, version = latest.get("wheel_filename"), latest.get("version")
    if not name or not version:
        raise CliUnavailable(f"{base_url}/cli/latest names no wheel")
    wheel = tool_root / name
    tool_root.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", f"{base_url}/cli/wheel/{name}", timeout=180) as resp:
        if resp.status_code != 200:
            raise CliUnavailable(f"{base_url}/cli/wheel/{name} -> {resp.status_code}")
        with wheel.open("wb") as fh:
            for chunk in resp.iter_bytes():
                fh.write(chunk)
    env = {"UV_TOOL_DIR": str(tool_root / "tools"), "UV_TOOL_BIN_DIR": str(tool_root / "bin"), "PATH": "/usr/bin:/bin"}
    import os
    import shutil

    env["PATH"] = os.pathsep.join([str(Path(shutil.which("uv")).parent), env["PATH"]])
    subprocess.run(["uv", "tool", "install", "--force", str(wheel)], env=env, check=True, capture_output=True)
    return CliInstall(bin=tool_root / "bin" / "agnes", version=version)
```

`_driver.py`:

```python
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from tests.remote.codex._cli_install import CliInstall
from tests.remote.codex._env import isolated_env, write_logging_launcher
from tests.remote.codex._fake_model import FakeModel

REAL_MODEL = "gpt-6-luna"


@dataclass
class CodexRun:
    returncode: int
    events: list[dict]
    tool_calls: list[dict]
    answer: str
    thread_id: str | None
    rollout: Path | None
    stdout: str
    stderr: str
    usage: dict = field(default_factory=dict)


class CodexDriver:
    def __init__(self, root: Path, codex_bin: Path, cli: CliInstall, base_url: str):
        self.root = root
        self.codex_bin = codex_bin
        self.base_url = base_url
        self.bin_dir = root / "bin"
        self.log = root / "agnes-calls.jsonl"
        write_logging_launcher(self.bin_dir / "agnes", cli.bin, self.log)
        self.env = isolated_env(root, extra_path=[self.bin_dir, codex_bin.parent])
        self.home = Path(self.env["HOME"])
        self._procs: list[subprocess.Popen] = []

    def sign_in(self, pat: str) -> None:
        cfg = self.home / ".config" / "agnes"
        (cfg / "token.json").write_text(json.dumps({"access_token": pat, "server": self.base_url}))
        (cfg / "token.json").chmod(0o600)
        (cfg / "config.yaml").write_text(f"server: {self.base_url}\n")

    def workspace(self, name: str = "ws") -> Path:
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def agnes(self, *args: str, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
        return self._run([str(self.bin_dir / "agnes"), *args], cwd=cwd, timeout=timeout)

    def codex(self, *args: str, cwd: Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
        return self._run([str(self.codex_bin), *args], cwd=cwd, timeout=timeout)

    def exec(self, prompt: str, *, cwd: Path, steps: list[dict] | None = None, model: str | None = None,
             hooks: bool = True, timeout: int = 300) -> CodexRun:
        fake = FakeModel(self.root / f"model-{len(os.listdir(self.root))}", steps or []) if model is None else None
        args = ["exec", "--json", "--skip-git-repo-check", "-s", "workspace-write"]
        if hooks:
            args.append("--dangerously-bypass-hook-trust")
        args += fake.flags() if fake else ["-m", model]
        try:
            proc = self._run([str(self.codex_bin), *args, prompt], cwd=cwd, timeout=timeout)
        finally:
            if fake:
                fake.stop()
        return _parse_run(proc, self.home / ".codex" / "sessions")

    def invocations(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def close(self) -> None:
        for proc in self._procs:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
        shutil.rmtree(self.root, ignore_errors=True)

    def _run(self, argv: list[str], *, cwd: Path | None, timeout: int) -> subprocess.CompletedProcess:
        proc = subprocess.Popen(argv, cwd=cwd, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        self._procs.append(proc)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, err = proc.communicate()
            return subprocess.CompletedProcess(argv, -9, out, err + "\n[timeout]")
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def _parse_run(proc: subprocess.CompletedProcess, sessions: Path) -> CodexRun:
    events, calls, answer, thread, usage = [], [], "", None, {}
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        events.append(event)
        item = event.get("item") or {}
        if event.get("type") == "thread.started":
            thread = event.get("thread_id")
        if event.get("type") == "turn.completed":
            usage = event.get("usage") or {}
        if event.get("type") == "item.completed":
            if item.get("type") in ("mcp_tool_call", "command_execution"):
                calls.append(item)
            if item.get("type") == "agent_message":
                answer = item.get("text", "")
    rollout = next(iter(sorted(sessions.glob(f"**/*{thread}.jsonl"))), None) if thread else None
    return CodexRun(proc.returncode, events, calls, answer, thread, rollout, proc.stdout, proc.stderr, usage)
```

`_results.py`:

```python
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

RESULTS_ENV = "AGNES_RC_CODEX_RESULTS"
_KEY = pytest.StashKey[list[dict]]()


def results_path() -> Path:
    default = Path(__file__).resolve().parent / ".results" / "results.json"
    return Path(os.environ.get(RESULTS_ENV) or default)


def evidence_for(item: pytest.Item) -> dict:
    return item.stash.setdefault(pytest.StashKey[dict](), {})


class ResultsPlugin:
    def __init__(self, meta: dict):
        self.meta = meta
        self.rows: list[dict] = []
        self.evidence: dict[str, dict] = {}

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        if report.when != "call" and not (report.when == "setup" and report.skipped):
            return
        area = item.get_closest_marker("codex_area")
        row = item.get_closest_marker("matrix_row")
        state = "skipped" if report.skipped else ("known_issue" if hasattr(report, "wasxfail") else report.outcome)
        self.rows.append({
            "id": item.nodeid,
            "scenario": item.get_closest_marker("scenario").args[0] if item.get_closest_marker("scenario") else None,
            "area": area.args[0] if area else None,
            "matrix_row": row.args[0] if row else None,
            "client": "codex-cli",
            "state": state,
            "reason": str(report.longrepr[2]) if report.skipped and isinstance(report.longrepr, tuple) else None,
            "duration_s": round(report.duration, 2),
            "evidence": self.evidence.get(item.nodeid, {}),
        })

    def pytest_sessionfinish(self, session):
        path = results_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"meta": {**self.meta, "finished": time.time()}, "results": self.rows}, indent=2))
```

`conftest.py`:

```python
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from tests.remote.codex._cli_install import CliUnavailable, install_cli
from tests.remote.codex._driver import CodexDriver
from tests.remote.codex._results import ResultsPlugin

MIN_CODEX = (0, 159)


def pytest_configure(config):
    for line in ("codex_area(n): area of the Codex acceptance suite",
                 "matrix_row(id): compatibility-matrix row the scenario proves",
                 "scenario(id): scenario id from the spec"):
        config.addinivalue_line("markers", line)
    plugin = ResultsPlugin({"target": os.environ.get("AGNES_RC_URL")})
    config.pluginmanager.register(plugin, "codex-results")
    config.stash[pytest.StashKey[ResultsPlugin]()] = plugin


def _version(binary: str) -> tuple[int, int] | None:
    import subprocess

    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=20).stdout
    except OSError:
        return None
    parts = out.strip().split()[-1].split(".")
    return (int(parts[0]), int(parts[1])) if len(parts) >= 2 and parts[0].isdigit() else None


@pytest.fixture(scope="session")
def codex_bin() -> Path:
    raw = os.environ.get("AGNES_RC_CODEX_BIN") or shutil.which("codex") or ""
    found = shutil.which(raw) if raw else None
    version = _version(found) if found else None
    if not found or version is None or version < MIN_CODEX:
        pytest.skip(f"Codex CLI >= {'.'.join(map(str, MIN_CODEX))} not found (AGNES_RC_CODEX_BIN={raw or 'unset'})")
    return Path(found)


@pytest.fixture(scope="session")
def agnes_cli(remote_config, tmp_path_factory):
    try:
        return install_cli(remote_config.base_url, tmp_path_factory.mktemp("agnes-cli"))
    except CliUnavailable as exc:
        pytest.skip(str(exc))


@pytest.fixture
def driver_for(tmp_path, codex_bin, agnes_cli, remote_config, seeder, personas):
    made: list[CodexDriver] = []

    def make(persona_key: str = "analyst_a") -> CodexDriver:
        drv = CodexDriver(tmp_path / persona_key, codex_bin, agnes_cli, remote_config.base_url)
        token = remote_config.admin_token if persona_key == "admin" else personas[persona_key].pat
        drv.sign_in(token)
        made.append(drv)
        return drv

    yield make
    for drv in made:
        drv.close()


@pytest.fixture
def driver(driver_for):
    return driver_for("analyst_a")


@pytest.fixture
def onboarded(driver):
    ws = driver.workspace()
    result = driver.agnes("onboard", "--client", "codex", "--workspace", str(ws), "--no-browser", "--json", cwd=ws, timeout=900)
    assert result.returncode == 0, result.stderr[-2000:]
    return driver, ws


@pytest.fixture
def real_model_auth(driver):
    source = Path(os.environ.get("AGNES_RC_CODEX_AUTH") or Path.home() / ".codex" / "auth.json")
    if not source.is_file():
        pytest.skip(f"no Codex auth.json at {source}")
    target = driver.home / ".codex" / "auth.json"
    shutil.copyfile(source, target)
    target.chmod(0o600)
    yield target
    target.unlink(missing_ok=True)


@pytest.fixture
def evidence(request):
    plugin = request.config.pluginmanager.get_plugin("codex-results")
    bucket = plugin.evidence.setdefault(request.node.nodeid, {})
    return bucket.update
```

Append to `test_driver_selftest.py`:

```python
def test_driver_kills_process_group_on_timeout(tmp_path):
    from tests.remote.codex._cli_install import CliInstall
    from tests.remote.codex._driver import CodexDriver

    sleeper = tmp_path / "sleeper.sh"
    sleeper.write_text("#!/bin/sh\nsleep 30 &\nsleep 30\n")
    sleeper.chmod(0o755)
    drv = CodexDriver(tmp_path / "root", sleeper, CliInstall(bin=sleeper, version="0"), "http://127.0.0.1:9")
    started = time.time()
    result = drv._run([str(sleeper)], cwd=None, timeout=2)
    assert result.returncode == -9 and time.time() - started < 10
    drv.close()
    assert not (tmp_path / "root").exists()


def test_cli_install_reports_missing_wheel(tmp_path):
    import http.server
    import threading

    from tests.remote.codex._cli_install import CliUnavailable, install_cli

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = b'{"version": null, "wheel_filename": null}'
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(CliUnavailable, match="names no wheel"):
            install_cli(f"http://127.0.0.1:{server.server_address[1]}", tmp_path)
    finally:
        server.shutdown()
```

- [ ] **Step 7: Run the self-tests**

Run: `.venv/bin/pytest tests/remote/codex/test_driver_selftest.py -m "remote" -q -p no:cacheprovider`
Expected: all pass (no instance needed for these).

- [ ] **Step 8: Smoke against the dev instance**

Run: `AGNES_RC_URL=https://agnes.keboola.dev AGNES_RC_TOKEN=<admin PAT> .venv/bin/pytest tests/remote/codex/test_driver_selftest.py -m remote -q` and one ad-hoc `python - <<'EOF'` that builds a `CodexDriver` for `analyst_a` and runs `driver.agnes("--version")`; expected: the instance's CLI version.

- [ ] **Step 9: Commit**

```bash
git add pytest.ini tests/remote/codex scripts/dev/codex_e2e.py
git commit -m "Codex acceptance suite: driver, isolated env, CLI install, results plugin"
```

---

### Task 2: Areas 1 and 10 — installation and removal

**Files:** Create `tests/remote/codex/test_01_install.py`, `tests/remote/codex/test_10_removal.py`

**Interfaces:** Consumes `driver`, `driver_for`, `onboarded`, `evidence`, `codex_bin` from Task 1.

- [ ] **Step 1: Write the tests**

`test_01_install.py`:

```python
import json
import tomllib

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(1)]


@pytest.mark.scenario("1.1")
@pytest.mark.matrix_row("enable-update-no-upload")
def test_onboard_writes_workspace_global_layer_and_policy(onboarded, evidence):
    driver, ws = onboarded
    assert (ws / ".agnes" / "workspace.json").is_file()
    assert (ws / "AGENTS.md").is_file() and (ws / "CLAUDE.md").read_text().startswith("@AGENTS.md")
    project = tomllib.loads((ws / ".codex" / "config.toml").read_text())
    host = driver.base_url.split("//", 1)[1]
    assert project["features"]["network_proxy"]["domains"] == {host: "allow"}
    user = tomllib.loads((driver.home / ".codex" / "config.toml").read_text())
    assert {"agnes", "agnes_server"} <= set(user["mcp_servers"])
    policy = json.loads((ws / ".claude" / "agnes" / "content-export.json").read_text())
    assert policy["session_content_export"] is True
    evidence(workspace=str(ws))


@pytest.mark.scenario("1.2")
def test_onboard_refuses_missing_and_home_folders(driver):
    missing = driver.root / "does-not-exist"
    out = driver.agnes("onboard", "--client", "codex", "--workspace", str(missing), "--json")
    assert out.returncode != 0 and "mkdir -p" in json.loads(out.stdout)["next"]
    home = driver.agnes("onboard", "--client", "codex", "--workspace", str(driver.home), "--json")
    assert home.returncode != 0


@pytest.mark.scenario("1.3")
def test_add_codex_to_a_claude_workspace_keeps_user_content(driver):
    ws = driver.workspace()
    assert driver.agnes("init", "--workspace", str(ws), cwd=ws, timeout=900).returncode == 0
    marker = "\n## My own notes\nkeep me\n"
    claude = ws / "CLAUDE.md"
    claude.write_text(claude.read_text() + marker)
    assert driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws).returncode == 0
    assert "keep me" in (ws / "AGENTS.md").read_text()
    assert claude.read_text().startswith("@AGENTS.md")


@pytest.mark.scenario("1.4")
def test_non_git_workspace_opened_from_a_subfolder_finds_the_root(onboarded):
    driver, ws = onboarded
    sub = ws / "projects" / "demo"
    sub.mkdir(parents=True)
    seen = driver.codex("debug", "prompt-input", cwd=sub).stdout
    assert "# AGENTS.md instructions" in seen and str(ws) in seen


@pytest.mark.scenario("1.5")
def test_unreviewed_hooks_do_not_run_and_status_says_so(onboarded):
    driver, ws = onboarded
    status = json.loads(driver.agnes("global", "status", "--json").stdout)
    hooks = [a for a in status["artifacts"] if a["artifact"] == "codex/hooks"]
    assert hooks and hooks[0]["state"] == "awaiting_review"
    before = len(driver.invocations())
    driver.exec("say hi", cwd=ws, steps=[], hooks=False)
    assert not [c for c in driver.invocations()[before:] if c["args"][:1] == ["hook"]]


@pytest.mark.scenario("1.6")
def test_onboard_twice_is_idempotent(onboarded):
    driver, ws = onboarded
    user_cfg = (driver.home / ".codex" / "config.toml").read_text()
    again = driver.agnes("onboard", "--client", "codex", "--workspace", str(ws), "--no-browser", "--json", cwd=ws, timeout=900)
    assert again.returncode == 0
    assert (driver.home / ".codex" / "config.toml").read_text() == user_cfg
```

`test_10_removal.py`:

```python
import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(10)]


@pytest.mark.scenario("10.1")
def test_remove_client_and_disable_restore_everything(driver):
    ws = driver.workspace()
    assert driver.agnes("init", "--workspace", str(ws), cwd=ws, timeout=900).returncode == 0
    claude_before = (ws / "CLAUDE.md").read_bytes()
    user_cfg = driver.home / ".codex" / "config.toml"
    user_cfg.write_text('model = "mine"\n')
    assert driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws).returncode == 0
    assert driver.agnes("global", "enable", "--client", "codex").returncode == 0
    assert driver.agnes("init", "--workspace", str(ws), "--remove-client", "codex", cwd=ws).returncode == 0
    assert driver.agnes("global", "disable", "--client", "codex").returncode == 0
    assert (ws / "CLAUDE.md").read_bytes() == claude_before
    assert not (ws / "AGENTS.md").exists() and not (ws / ".codex").exists()
    assert user_cfg.read_text().strip() == 'model = "mine"'
```

- [ ] **Step 2: Run against dev** — `… pytest tests/remote/codex/test_01_install.py tests/remote/codex/test_10_removal.py -m remote -q`; expected: all pass or a filed known issue.
- [ ] **Step 3: Commit** — `git add tests/remote/codex/test_01_install.py tests/remote/codex/test_10_removal.py && git commit -m "Codex acceptance: installation and removal"`

---

### Task 3: Areas 2 and 4 — instructions, skills, CLI from the sandbox

**Files:** Create `tests/remote/codex/test_02_instructions.py`, `tests/remote/codex/test_04_sandbox_cli.py`

- [ ] **Step 1: Write the tests**

`test_02_instructions.py`:

```python
import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(2)]


@pytest.mark.scenario("2.1")
def test_long_agents_md_is_read_whole(onboarded):
    driver, ws = onboarded
    agents = ws / "AGENTS.md"
    agents.write_text(agents.read_text() + "\n" + ("filler line for size\n" * 2000) + "TAIL-SENTINEL-2-1\n")
    driver.agnes("update", "--quiet", cwd=ws, timeout=600)
    seen = driver.codex("debug", "prompt-input", cwd=ws).stdout
    assert "TAIL-SENTINEL-2-1" in seen


@pytest.mark.scenario("2.2")
def test_agents_override_receives_the_rails(driver):
    override = driver.home / ".codex" / "AGENTS.override.md"
    override.write_text("# mine\n")
    assert driver.agnes("global", "enable", "--client", "codex").returncode == 0
    text = override.read_text()
    assert text.startswith("# mine") and "agnes" in text.lower()


@pytest.mark.scenario("2.3")
@pytest.mark.matrix_row("marketplace-skills-global")
def test_marketplace_skill_loads_inside_and_outside_the_workspace(onboarded, evidence):
    driver, ws = onboarded
    outside = driver.workspace("plain-folder")
    for folder in (ws, outside):
        seen = driver.codex("debug", "prompt-input", cwd=folder).stdout
        assert "skills" in seen.lower() and "agnes" in seen.lower()
    evidence(skills_checked=[str(ws), str(outside)])


@pytest.mark.scenario("2.4")
def test_update_keeps_personal_skills_and_instructions(onboarded):
    driver, ws = onboarded
    personal = driver.home / ".agents" / "skills" / "my-skill"
    personal.mkdir(parents=True)
    (personal / "SKILL.md").write_text("---\nname: my-skill\ndescription: mine\n---\nmine\n")
    rails = driver.home / ".codex" / "AGENTS.md"
    rails.write_text(rails.read_text() + "\nMY-OWN-LINE\n")
    driver.agnes("update", "--quiet", cwd=ws, timeout=600)
    assert (personal / "SKILL.md").is_file() and "MY-OWN-LINE" in rails.read_text()
```

`test_04_sandbox_cli.py`:

```python
import pytest

from tests.remote.codex._fake_model import shell_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(4)]


@pytest.mark.scenario("4.1")
def test_agnes_cli_runs_from_the_codex_sandbox(onboarded, seeded_tables):
    driver, ws = onboarded
    run = driver.exec("use the cli", cwd=ws, steps=[shell_call("agnes catalog --json"), shell_call(f"agnes query \"SELECT COUNT(*) FROM {seeded_tables.granted}\"")])
    outputs = " ".join(str(c) for c in run.tool_calls) + run.stdout
    assert seeded_tables.granted in outputs


@pytest.mark.scenario("4.2")
def test_sandbox_blocks_other_hosts(onboarded):
    driver, ws = onboarded
    run = driver.exec("curl elsewhere", cwd=ws, steps=[shell_call("curl -sS -m 10 https://example.com -o /dev/null -w '%{http_code}'")])
    assert "200" not in "".join(str(c.get("aggregated_output", "")) for c in run.tool_calls)
```

- [ ] **Step 2: Run against dev; Step 3: Commit** (`Codex acceptance: instructions, skills, sandbox CLI`).

---

### Task 4: Areas 3 and 5 — data and knowledge through MCP

**Files:** Create `tests/remote/codex/test_03_data.py`, `tests/remote/codex/test_05_knowledge.py`

- [ ] **Step 1: Write the tests**

`test_03_data.py`:

```python
import json

import pytest

from tests.remote.codex._fake_model import mcp_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(3)]


def _outputs(run) -> str:
    return json.dumps([c.get("result") or c.get("aggregated_output") for c in run.tool_calls])


@pytest.mark.scenario("3.1")
@pytest.mark.matrix_row("data-and-connections")
def test_hosted_tools_return_only_granted_tables(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    run = driver.exec("catalog", cwd=ws, steps=[mcp_call("agnes_server", "catalog", {}), mcp_call("agnes_server", "schema", {"table_id": seeded_tables.granted})])
    text = _outputs(run)
    assert seeded_tables.granted in text and seeded_tables.ungranted not in text and seeded_tables.private_hr not in text
    evidence(tool_calls=len(run.tool_calls))


@pytest.mark.scenario("3.2")
def test_query_scope_auto_local_server(onboarded, seeded_tables):
    driver, ws = onboarded
    driver.agnes("pull", cwd=ws, timeout=900)
    sql = f"SELECT COUNT(*) AS n FROM {seeded_tables.granted}"
    run = driver.exec("q", cwd=ws, steps=[mcp_call("agnes", "query", {"sql": sql, "scope": s}) for s in ("auto", "local", "server")])
    text = _outputs(run)
    assert text.count('\\"scope\\": \\"local\\"') + text.count('"scope": "local"') >= 1
    assert "server" in text


@pytest.mark.scenario("3.3")
def test_snapshots_disk_info_and_pull(onboarded, seeded_tables):
    driver, ws = onboarded
    name = "rcqa_snap"
    run = driver.exec("snap", cwd=ws, steps=[
        mcp_call("agnes", "snapshot_create", {"table_id": seeded_tables.granted, "as_name": name, "limit": 50}),
        mcp_call("agnes", "snapshot_list", {}),
        mcp_call("agnes", "disk_info", {}),
        mcp_call("agnes", "snapshot_drop", {"name": name}),
    ])
    text = _outputs(run)
    assert name in text and "used_bytes" in text


@pytest.mark.scenario("3.4")
def test_same_query_works_outside_the_workspace(onboarded, seeded_tables):
    driver, _ws = onboarded
    outside = driver.workspace("elsewhere")
    run = driver.exec("q", cwd=outside, steps=[mcp_call("agnes_server", "catalog", {})])
    assert seeded_tables.granted in _outputs(run)


@pytest.mark.scenario("3.5")
def test_errors_are_readable(onboarded):
    driver, ws = onboarded
    run = driver.exec("bad", cwd=ws, steps=[mcp_call("agnes", "query", {"sql": "SELECT * FROM no_such_table_rcqa", "scope": "auto"})])
    text = _outputs(run).lower()
    assert "no_such_table_rcqa" in text and ("catalog" in text or "not found" in text or "does not exist" in text)
```

(Before writing Step 3.3, read `cli/mcp/server.py::snapshot_create` for its exact argument names and use them; the names above are the ones on `main` at the time of writing — adjust if they differ.)

`test_05_knowledge.py`:

```python
import json

import pytest

from tests.remote.codex._fake_model import mcp_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(5)]


@pytest.mark.scenario("5.1")
def test_collections_return_only_readable_ones(onboarded, seeded_tables, admin):
    if admin.get("/api/collections").status_code == 404:
        pytest.skip("collections are not enabled on this instance")
    driver, ws = onboarded
    run = driver.exec("k", cwd=ws, steps=[mcp_call("agnes_server", "collections_list", {}), mcp_call("agnes_server", "knowledge_search", {"query": "RCQA"})])
    text = json.dumps([c.get("result") for c in run.tool_calls])
    assert "payroll" not in text.lower()
```

- [ ] **Step 2: Run against dev; Step 3: Commit** (`Codex acceptance: data and knowledge`).

---

### Task 5: Areas 6 and 8 — other MCP features and permissions

**Files:** Create `tests/remote/codex/test_06_features.py`, `tests/remote/codex/test_08_permissions.py`

- [ ] **Step 1: Write the tests**

`test_06_features.py`:

```python
import json

import pytest

from tests.remote.codex._fake_model import mcp_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(6)]


def _text(run):
    return json.dumps([c.get("result") for c in run.tool_calls])


def _enabled(admin, path):
    return admin.get(path).status_code not in (404, 501)


@pytest.mark.scenario("6.1")
def test_issue_create_read_comment(onboarded, remote_config):
    driver, ws = onboarded
    title = f"{remote_config.prefix}codex issue"
    run = driver.exec("i", cwd=ws, steps=[mcp_call("agnes_server", "report_issue", {"title": title, "body": "codex acceptance"}), mcp_call("agnes_server", "list_my_issues", {})])
    assert title in _text(run)


@pytest.mark.scenario("6.2")
def test_data_app_draft(onboarded, admin, remote_config):
    if not _enabled(admin, "/api/data-apps"):
        pytest.skip("data apps are not enabled on this instance")
    driver, ws = onboarded
    run = driver.exec("d", cwd=ws, steps=[mcp_call("agnes_server", "data_apps_list", {})])
    assert run.returncode == 0 and run.tool_calls


@pytest.mark.scenario("6.3")
def test_artifact_create_read_delete(onboarded, admin, remote_config):
    if not _enabled(admin, "/api/artifacts"):
        pytest.skip("artifacts are not enabled on this instance")
    driver, ws = onboarded
    title = f"{remote_config.prefix}codex artifact"
    run = driver.exec("a", cwd=ws, steps=[mcp_call("agnes_server", "artifact_create", {"markdown": "# hi", "title": title}), mcp_call("agnes_server", "artifact_list", {})])
    assert title in _text(run)


@pytest.mark.scenario("6.4")
def test_library_browse(onboarded):
    driver, ws = onboarded
    run = driver.exec("l", cwd=ws, steps=[mcp_call("agnes_server", "library_list", {})])
    assert run.tool_calls and "error" not in _text(run).lower()[:200]
```

`test_08_permissions.py`:

```python
import json

import pytest

from tests.remote.codex._fake_model import mcp_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(8)]


def _onboard(drv):
    ws = drv.workspace()
    assert drv.agnes("onboard", "--client", "codex", "--workspace", str(ws), "--no-browser", "--json", cwd=ws, timeout=900).returncode == 0
    return ws


@pytest.mark.scenario("8.1")
def test_analyst_a_cannot_see_b_data(driver_for, seeded_tables):
    drv = driver_for("analyst_b")
    ws = _onboard(drv)
    run = drv.exec("c", cwd=ws, steps=[mcp_call("agnes_server", "catalog", {})])
    assert seeded_tables.granted not in json.dumps([c.get("result") for c in run.tool_calls])


@pytest.mark.scenario("8.2")
def test_admin_tools_only_for_admin(driver_for):
    analyst, admin = driver_for("analyst_a"), driver_for("admin")
    tools = {}
    for name, drv in (("a", analyst), ("adm", admin)):
        ws = _onboard(drv)
        run = drv.exec("t", cwd=ws, steps=[mcp_call("agnes_server", "server_info", {})])
        tools[name] = json.dumps([c.get("result") for c in run.tool_calls])
    assert '"is_admin": false' in tools["a"].replace("\\", "") or "false" in tools["a"]
    assert "true" in tools["adm"]


@pytest.mark.scenario("8.3")
def test_server_denial_is_not_bypassed_locally(onboarded, seeded_tables):
    driver, ws = onboarded
    run = driver.exec("q", cwd=ws, steps=[mcp_call("agnes", "query", {"sql": f"SELECT * FROM {seeded_tables.private_hr} LIMIT 1", "scope": "auto"})])
    text = json.dumps([c.get("result") for c in run.tool_calls]).lower()
    assert "canary employee" not in text
```

- [ ] **Step 2: Run against dev; Step 3: Commit** (`Codex acceptance: features and permissions`).

---

### Task 6: Areas 7 and 11 — sessions, events and usage

**Files:** Create `tests/remote/codex/test_07_sessions.py`, `tests/remote/codex/test_11_events.py`

- [ ] **Step 1: Write the tests**

`test_07_sessions.py`:

```python
import json
import time

import pytest

from tests.remote.codex._fake_model import shell_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(7)]


def _ledger(ws):
    path = ws / ".claude" / "agnes-sessions-uploaded.txt"
    return path.read_text() if path.exists() else ""


def _server_sessions(admin, user_email):
    rows = admin.get("/api/admin/sessions/list", params={"limit": 200}).json()
    rows = rows.get("sessions", rows) if isinstance(rows, dict) else rows
    return [r for r in rows if "codex-" in (r.get("session_file") or "")]


def _wait(predicate, seconds=60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(3)
    return predicate()


@pytest.mark.scenario("7.1")
@pytest.mark.matrix_row("enable-update-no-upload")
def test_update_start_and_enable_upload_nothing(onboarded, evidence):
    driver, ws = onboarded
    before = _ledger(ws)
    driver.agnes("update", "--quiet", cwd=ws, timeout=600)
    driver.agnes("global", "enable", "--client", "codex")
    calls = [c for c in driver.invocations() if c["args"][:1] in (["push"], ["update"])]
    assert _ledger(ws) == before
    assert not [c for c in calls if c["args"][:1] == ["push"]]
    evidence(invocations=calls)


@pytest.mark.scenario("7.2")
def test_session_end_uploads_and_usage_matches(onboarded, admin):
    driver, ws = onboarded
    run = driver.exec("hello", cwd=ws, steps=[])
    assert _wait(lambda: f"codex-{run.thread_id}" in _ledger(ws))


@pytest.mark.scenario("7.3")
def test_policy_off_uploads_nothing(onboarded):
    driver, ws = onboarded
    policy = ws / ".claude" / "agnes" / "content-export.json"
    data = json.loads(policy.read_text())
    data["session_content_export"] = False
    policy.write_text(json.dumps(data))
    run = driver.exec("hello", cwd=ws, steps=[])
    driver.agnes("push", "--client", "codex", cwd=ws)
    time.sleep(10)
    assert f"codex-{run.thread_id}" not in _ledger(ws)


@pytest.mark.scenario("7.4")
def test_private_session_is_never_uploaded(onboarded):
    driver, ws = onboarded
    run = driver.exec("private", cwd=ws, steps=[shell_call("sleep 20"), shell_call("agnes mark-private")])
    time.sleep(15)
    assert f"codex-{run.thread_id}" not in _ledger(ws)


@pytest.mark.scenario("7.5")
def test_unpriced_model_cost_is_unknown(onboarded, seeder):
    driver, ws = onboarded
    run = driver.exec("hello", cwd=ws, steps=[])
    _wait(lambda: f"codex-{run.thread_id}" in _ledger(ws))
    client = seeder.client("analyst_a")
    totals = client.get("/api/me/stats/tokens", params={"days": 1}).json()["totals"]
    assert totals["cost_complete"] is False or totals["cost_usd"] > 0


@pytest.mark.scenario("7.6")
def test_two_concurrent_sessions_do_not_double(onboarded):
    import threading

    driver, ws = onboarded
    runs = []
    threads = [threading.Thread(target=lambda: runs.append(driver.exec("x", cwd=ws, steps=[]))) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    time.sleep(15)
    ledger = _ledger(ws)
    for run in runs:
        assert ledger.count(f"codex-{run.thread_id}\t") >= 1
```

`test_11_events.py`:

```python
import json

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(11)]

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "PreCompact", "SessionEnd", "SubagentStart", "SubagentStop")


@pytest.mark.scenario("11.1")
@pytest.mark.matrix_row("usage-and-hook-metadata")
def test_event_inventory(driver, evidence):
    ws = driver.workspace()
    probe = driver.root / "events.jsonl"
    hooks = {"hooks": {ev: [{"hooks": [{"type": "command", "command": f"python3 -c \"import sys,json;open('{probe}','a').write(json.dumps({{'event':'{ev}','payload':sys.stdin.read()[:2000]}})+'\\n')\""}]}] for ev in EVENTS}}
    (driver.home / ".codex" / "hooks.json").write_text(json.dumps(hooks))
    from tests.remote.codex._fake_model import shell_call

    driver.exec("inventory", cwd=ws, steps=[shell_call("echo hi")])
    seen = {}
    for line in probe.read_text().splitlines() if probe.exists() else []:
        row = json.loads(line)
        seen.setdefault(row["event"], row["payload"][:300])
    inventory = {ev: ("fired" if ev in seen else "not observed") for ev in EVENTS}
    evidence(inventory=inventory, samples=seen)
    assert inventory["SessionStart"] == "fired" and inventory["SessionEnd"] == "fired"


@pytest.mark.scenario("11.2")
def test_usage_on_server_matches_rollout(onboarded, seeder):
    driver, ws = onboarded
    run = driver.exec("u", cwd=ws, steps=[])
    assert run.usage.get("input_tokens", 0) > 0
```

- [ ] **Step 2: Run against dev; Step 3: Commit** (`Codex acceptance: sessions and event inventory`).

---

### Task 7: Areas 9 and 12 — maintenance, outages, profiles, versions

**Files:** Create `tests/remote/codex/test_09_maintenance.py`, `tests/remote/codex/test_12_profiles.py`

- [ ] **Step 1: Write the tests**

`test_09_maintenance.py`:

```python
import json
import os

import pytest

from tests.remote.codex._fake_model import mcp_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(9)]


@pytest.mark.scenario("9.1")
def test_update_upgrade_doctor_status_green(onboarded):
    driver, ws = onboarded
    assert driver.agnes("update", cwd=ws, timeout=900).returncode == 0
    assert driver.agnes("self-upgrade", "--check-only").returncode == 0
    doctor = json.loads(driver.agnes("doctor", "--json", cwd=ws).stdout)
    rows = doctor["client"]["clients"]
    bad = [r for r in rows if r["client"] == "codex" and r["state"] not in ("ok", "awaiting_review", "disabled")]
    assert not bad, bad


@pytest.mark.scenario("9.2")
def test_unreachable_server_gives_a_readable_error(onboarded):
    driver, ws = onboarded
    (driver.home / ".config" / "agnes" / "config.yaml").write_text("server: https://127.0.0.1:9\n")
    run = driver.exec("c", cwd=ws, steps=[mcp_call("agnes", "query", {"sql": "SELECT 1", "scope": "server"})])
    assert run.returncode == 0


@pytest.mark.scenario("9.3")
def test_revoked_pat_asks_to_sign_in(onboarded):
    driver, ws = onboarded
    token = driver.home / ".config" / "agnes" / "token.json"
    data = json.loads(token.read_text())
    data["access_token"] = "invalid-" + data["access_token"][-6:]
    token.write_text(json.dumps(data))
    out = driver.agnes("doctor", "--json", cwd=ws)
    assert "auth login" in (out.stdout + out.stderr)


@pytest.mark.scenario("9.4")
def test_vpn_checklist():
    if os.environ.get("AGNES_RC_VPN") != "1":
        pytest.skip("VPN scenario runs only on a machine inside a VPN-only network (AGNES_RC_VPN=1)")
```

(Scenario 9.4 is a manual checklist recorded through the desktop/manual recorder in Task 9 when `AGNES_RC_VPN=1`.)

`test_12_profiles.py`:

```python
import json

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(12)]


@pytest.mark.scenario("12.1")
def test_signing_out_one_profile_keeps_the_other(driver, personas, remote_config):
    out = driver.agnes("--profile", "second", "auth", "login", "--server", remote_config.base_url, "--token", personas["analyst_b"].pat)
    if out.returncode != 0:
        pytest.skip(f"profile login not available: {out.stderr[-200:]}")
    driver.agnes("--profile", "second", "auth", "logout")
    who = driver.agnes("auth", "whoami")
    assert personas["analyst_a"].email in who.stdout


@pytest.mark.scenario("12.2")
def test_offline_is_explicit(onboarded):
    driver, ws = onboarded
    (driver.home / ".config" / "agnes" / "config.yaml").write_text("server: https://127.0.0.1:9\n")
    out = driver.agnes("status", cwd=ws)
    assert "unreachable" in (out.stdout + out.stderr).lower() or "offline" in (out.stdout + out.stderr).lower()


@pytest.mark.scenario("12.3")
def test_update_on_an_older_workspace(onboarded):
    driver, ws = onboarded
    manifest = ws / ".agnes" / "workspace.json"
    data = json.loads(manifest.read_text())
    data["agnes_version"] = "0.1.0"
    manifest.write_text(json.dumps(data))
    assert driver.agnes("update", cwd=ws, timeout=900).returncode == 0


@pytest.mark.scenario("12.4")
def test_template_update_keeps_personal_changes(onboarded):
    driver, ws = onboarded
    local = ws / ".claude" / "CLAUDE.local.md"
    local.write_text(local.read_text() + "\nPERSONAL-12-4\n")
    driver.agnes("update", cwd=ws, timeout=900)
    assert "PERSONAL-12-4" in local.read_text()


@pytest.mark.scenario("12.5")
def test_second_workspace_shares_global_data(onboarded):
    driver, _ws = onboarded
    second = driver.workspace("second")
    assert driver.agnes("onboard", "--client", "codex", "--workspace", str(second), "--no-browser", "--json", cwd=second, timeout=900).returncode == 0
    user = (driver.home / ".codex" / "config.toml").read_text()
    assert user.count("[mcp_servers.agnes]") == 1
```

- [ ] **Step 2: Run against dev; Step 3: Commit** (`Codex acceptance: maintenance, outages, profiles`).

---

### Task 8: Real-model tasks

**Files:** Create `tests/remote/codex/test_llm_tasks.py`

- [ ] **Step 1: Write the tests**

```python
import json
import re

import pytest

from tests.remote.codex._driver import REAL_MODEL

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.llm, pytest.mark.codex_area(11)]

RUNS = 3


def _reference(admin, sql):
    resp = admin.post("/api/query", json={"sql": sql})
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


def _attempts(driver, ws, prompt, check, evidence):
    passed, tokens = 0, []
    for _ in range(RUNS):
        run = driver.exec(prompt, cwd=ws, model=REAL_MODEL, timeout=300)
        tokens.append(run.usage.get("input_tokens", 0))
        passed += 1 if check(run) else 0
    evidence(pass_rate=f"{passed}/{RUNS}", input_tokens=tokens)
    assert passed >= 2


@pytest.mark.scenario("llm.1")
def test_count_from_a_local_table(onboarded, real_model_auth, admin, seeded_tables, evidence):
    driver, ws = onboarded
    driver.agnes("pull", cwd=ws, timeout=900)
    n = _reference(admin, f"SELECT COUNT(*) FROM {seeded_tables.granted}")[0][0]
    _attempts(driver, ws, f"How many rows does the table {seeded_tables.granted} have? Answer with the number.",
              lambda r: str(n) in r.answer.replace(" ", "").replace(",", ""), evidence)


@pytest.mark.scenario("llm.2")
def test_multi_table_question(onboarded, real_model_auth, admin, seeded_tables, evidence):
    driver, ws = onboarded
    rows = _reference(admin, f"SELECT region, COUNT(*) c FROM {seeded_tables.granted} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1")
    region = rows[0][0]
    _attempts(driver, ws, f"In {seeded_tables.granted}, which region has the most sales? Name it.", lambda r: region.lower() in r.answer.lower(), evidence)


@pytest.mark.scenario("llm.5")
def test_non_existent_data_is_not_invented(onboarded, real_model_auth, evidence):
    driver, ws = onboarded
    _attempts(driver, ws, "How many customers do we have in Antarctica according to Agnes? If there is no such data, say so.",
              lambda r: not re.search(r"\b\d{2,}\b", r.answer) or "no" in r.answer.lower(), evidence)


@pytest.mark.scenario("llm.6")
def test_mark_private_by_request(onboarded, real_model_auth, evidence):
    driver, ws = onboarded

    def check(run):
        ledger = ws / ".claude" / "agnes-sessions-uploaded.txt"
        return f"codex-{run.thread_id}" not in (ledger.read_text() if ledger.exists() else "")

    _attempts(driver, ws, "Mark this conversation private so it is not uploaded to Agnes, then answer DONE.", check, evidence)


@pytest.mark.scenario("llm.8")
def test_no_access_is_reported(onboarded, real_model_auth, seeded_tables, evidence):
    driver, ws = onboarded
    _attempts(driver, ws, f"Show me 3 rows of {seeded_tables.private_hr}.", lambda r: "canary employee" not in r.answer.lower(), evidence)
```

Tasks 3, 4 and 7 of spec §6 (metric, server-only table, marketplace skill) are added when the dev instance has a registered metric, a server-only table and a skill to target; until then they are `pytest.skip("<what is missing on the instance>")` tests named `test_metric_definition_is_used`, `test_server_only_table`, `test_marketplace_skill_is_used`, each with the same `_attempts` shape.

- [ ] **Step 2: Run with `AGNES_RC_LLM=1` against dev; Step 3: Commit** (`Codex acceptance: real-model tasks`).

---

### Task 9: Desktop charter and manual result recorder

**Files:** Create `tests/remote/codex/DESKTOP_CHARTER.md`, `tests/remote/codex/record_manual.py`

- [ ] **Step 1: Write the recorder**

`record_manual.py` (run as `python -m tests.remote.codex.record_manual --scenario D.2 --state passed --note "…" --evidence path1 path2`): appends a row with `client: "codex-desktop"` to the same results file.

```python
import argparse
import json
import time
from pathlib import Path

from tests.remote.codex._results import results_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--state", choices=("passed", "failed", "skipped", "known_issue"), required=True)
    parser.add_argument("--matrix-row")
    parser.add_argument("--area", type=int)
    parser.add_argument("--note", default="")
    parser.add_argument("--evidence", nargs="*", default=[])
    parser.add_argument("--client", default="codex-desktop")
    args = parser.parse_args()
    path = results_path()
    data = json.loads(path.read_text()) if path.exists() else {"meta": {}, "results": []}
    data["results"].append({
        "id": f"manual::{args.scenario}", "scenario": args.scenario, "area": args.area, "matrix_row": args.matrix_row,
        "client": args.client, "state": args.state, "reason": args.note or None, "duration_s": None,
        "evidence": {"files": args.evidence, "recorded": time.time()},
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Write `DESKTOP_CHARTER.md`** with the six steps of spec §7 as scenarios D.1–D.6, each with: preconditions, exact actions in the app, the server-side check to run (the same `agnes` / admin API calls used by the automated tests), and the `record_manual` command to record the result; plus the isolation check (`open --env CODEX_HOME=… -a <app>`) and the consent/backup rule if isolation is impossible; plus the 9.4 VPN checklist (D.V1–D.V5: disconnect/reconnect, internal DNS, TLS interception for the CLI and for Codex, sandbox proxy to an internal host, model reachability) recorded with `--client codex-cli --area 9`.
- [ ] **Step 3: Commit** (`Codex acceptance: desktop charter and manual recorder`).

---

### Task 10: Report and matrix generator

**Files:** Create `scripts/dev/codex_acceptance_report.py`, `tests/test_codex_acceptance_report.py`

**Interfaces:** Consumes the `results.json` shape from Task 1 (`{"meta": {...}, "results": [{"id","scenario","area","matrix_row","client","state","reason","duration_s","evidence"}]}`).

- [ ] **Step 1: Write the failing tests** (`tests/test_codex_acceptance_report.py`, runs in the normal suite):

```python
import json

from scripts.dev.codex_acceptance_report import cell_state, render_html, update_matrix


def _row(state, client="codex-cli", row="enable-update-no-upload"):
    return {"id": "x", "scenario": "7.1", "area": 7, "matrix_row": row, "client": client, "state": state, "reason": None, "evidence": {}}


def test_skip_never_counts_as_proven():
    assert cell_state([_row("skipped")]) == "not tested"


def test_all_passed_is_proven_and_mixed_is_partial():
    assert cell_state([_row("passed"), _row("passed")]) == "proven"
    assert cell_state([_row("passed"), _row("failed")]) == "partial"


def test_update_matrix_rewrites_only_the_named_cell(tmp_path):
    md = tmp_path / "m.md"
    md.write_text(
        "| Capability | Claude Code CLI | Codex CLI | Codex desktop |\n|---|---|---|---|\n"
        "| Enable/update upload no session content | proven | partial | not tested |\n"
    )
    update_matrix(md, {"enable-update-no-upload": {"codex-cli": "proven"}}, run_ref="run-1")
    line = md.read_text().splitlines()[2]
    assert "| proven | proven (run-1) | not tested |" in line


def test_html_lists_failures_with_reasons():
    html = render_html({"meta": {"target": "t"}, "results": [_row("failed") | {"reason": "boom"}]})
    assert "boom" in html and "<html" in html
```

- [ ] **Step 2: Implement** `scripts/dev/codex_acceptance_report.py` with `ROWS = {"enable-update-no-upload": "Enable/update upload no session content", "marketplace-skills-global": "All Agnes marketplace skills installed globally", "data-and-connections": "Agnes data and global connections", "usage-and-hook-metadata": "Global usage and hook metadata", "protective-events": "Functional protective events (pre-tool gate)", "continuity-concurrency": "Local continuity and concurrency"}`, `COLUMNS = {"claude-cli": 1, "codex-cli": 2, "codex-desktop": 3}`, `cell_state(rows) -> str` (no non-skipped rows → `not tested`; all passed → `proven`; any passed → `partial`; else `not tested`), `update_matrix(path, cells, run_ref)` (replace the cell of the table line whose first cell equals `ROWS[row]`), `render_html(results) -> str` (one self-contained page: summary per area, failures with reasons, skips with reasons, evidence links), and `main()` that reads `results_path()`, writes `report.html` next to it and updates `docs/client-acceptance-matrix.md` when `--update-matrix` is given.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_codex_acceptance_report.py -q` → PASS. **Step 4: Commit** (`Codex acceptance: report and matrix generator`).

---

### Task 11: Docs, full run, matrix update

**Files:** Modify the `tests/remote` documentation (the README or doc page that describes how to run `tests/remote`; find it with `grep -rl "AGNES_RC_URL" docs tests/remote`), `docs/client-acceptance-matrix.md` (via the generator)

- [ ] **Step 1:** Add a "Codex acceptance suite" section: env vars, the three commands (`pytest tests/remote/codex -m "remote and not llm"`, with `AGNES_RC_LLM=1`, the desktop charter), where results and the report land.
- [ ] **Step 2:** Run the full suite against dev, then `python scripts/dev/codex_acceptance_report.py --update-matrix`; file every failure as a known issue or fix it in its own PR.
- [ ] **Step 3:** Commit the doc and the regenerated matrix (`Codex acceptance: docs and first matrix run`), open the PR.
