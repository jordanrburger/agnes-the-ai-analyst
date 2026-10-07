from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.remote._config import get_config
from tests.remote.codex._cli_install import CliInstall, CliUnavailable, install_cli
from tests.remote.codex._driver import CodexDriver
from tests.remote.codex._results import PLUGIN_NAME, ResultsPlugin

MIN_CODEX = (0, 159)
ENV_CODEX_BIN = "AGNES_RC_CODEX_BIN"
ENV_CODEX_AUTH = "AGNES_RC_CODEX_AUTH"


def pytest_configure(config: pytest.Config) -> None:
    if not config.pluginmanager.has_plugin(PLUGIN_NAME):
        config.pluginmanager.register(ResultsPlugin({"target": get_config().base_url}), PLUGIN_NAME)


def codex_version(binary: str) -> tuple[int, ...] | None:
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30, check=False).stdout
    except OSError:
        return None
    token = out.strip().split()[-1] if out.strip() else ""
    parts = token.split(".")
    if len(parts) < 2 or not all(p.isdigit() for p in parts[:2]):
        return None
    return tuple(int(p) for p in parts[:3] if p.isdigit())


def find_codex(raw: str | None) -> tuple[Path | None, str]:
    candidate = raw or shutil.which("codex") or ""
    found = shutil.which(candidate) if candidate else None
    if not found:
        return None, f"Codex CLI not found ({ENV_CODEX_BIN}={raw or 'unset'}, no `codex` on PATH)"
    version = codex_version(found)
    if version is None or version[:2] < MIN_CODEX:
        wanted = ".".join(map(str, MIN_CODEX))
        return None, f"Codex CLI at {found} reports {version or 'no version'}; need >= {wanted}"
    return Path(found), ".".join(map(str, version))


@pytest.fixture(scope="session")
def codex_bin() -> Path:
    path, detail = find_codex(os.environ.get(ENV_CODEX_BIN))
    if path is None:
        pytest.skip(detail)
    return path


@pytest.fixture(scope="session")
def agnes_cli(remote_config, tmp_path_factory) -> CliInstall:
    try:
        return install_cli(remote_config.base_url, tmp_path_factory.mktemp("agnes-cli"))
    except CliUnavailable as exc:
        pytest.skip(str(exc))


@pytest.fixture
def driver_for(tmp_path, codex_bin, agnes_cli, remote_config, personas) -> Iterator[Callable[[str], CodexDriver]]:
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
def driver(driver_for) -> CodexDriver:
    return driver_for("analyst_a")


@pytest.fixture
def onboarded(driver) -> tuple[CodexDriver, Path]:
    ws = driver.workspace()
    done = driver.onboard(ws)
    assert done.returncode == 0, (done.stdout + done.stderr)[-2000:]
    return driver, ws


@pytest.fixture
def real_model_auth(driver) -> Iterator[Path]:
    source = Path(os.environ.get(ENV_CODEX_AUTH) or Path.home() / ".codex" / "auth.json")
    if not source.is_file():
        pytest.skip(f"no Codex auth.json at {source} (set {ENV_CODEX_AUTH})")
    target = driver.home / ".codex" / "auth.json"
    shutil.copyfile(source, target)
    target.chmod(0o600)
    yield target
    target.unlink(missing_ok=True)


@pytest.fixture
def evidence(request) -> Callable[..., None]:
    plugin = request.config.pluginmanager.get_plugin(PLUGIN_NAME)
    bucket = plugin.evidence.setdefault(request.node.nodeid, {})
    return bucket.update
