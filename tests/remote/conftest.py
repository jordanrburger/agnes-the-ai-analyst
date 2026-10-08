from __future__ import annotations

import warnings
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from tests.remote._artifacts import artifacts_flag_effective
from tests.remote._client import RemoteClient
from tests.remote._config import (
    DISPOSABLE_DISABLED_REASON,
    HEAVY_DISABLED_REASON,
    LLM_DISABLED_REASON,
    MISSING_ENV_REASON,
    SADPATH_DISABLED_REASON,
    RemoteConfig,
    get_config,
)
from tests.remote._seed import Seeder, SeedError

REMOTE_DIR = Path(__file__).resolve().parent
KNOWN_ISSUES_PATH = REMOTE_DIR / "known_issues.yaml"
_TEARDOWN_KEY = pytest.StashKey[list[str]]()
_KEPT_KEY = pytest.StashKey[list[str]]()
_SEEDER_KEY = pytest.StashKey[Seeder]()


class RemoteSeedTeardownWarning(UserWarning):
    pass


def load_known_issues(path: Path = KNOWN_ISSUES_PATH) -> dict[str, dict[str, str]]:
    raw = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise pytest.UsageError(f"{path.name} must map test node ids to entries")
    entries: dict[str, dict[str, str]] = {}
    for node_id, entry in raw.items():
        if not isinstance(entry, dict) or not entry.get("finding"):
            raise pytest.UsageError(f"{path.name}: entry {node_id!r} needs a 'finding'")
        entries[str(node_id)] = {k: str(entry.get(k) or "") for k in ("finding", "issue", "note")}
    return entries


def remote_node_id(item: pytest.Item) -> str | None:
    try:
        relative = Path(item.path).resolve().relative_to(REMOTE_DIR)
    except ValueError:
        return None
    _, _, rest = item.nodeid.partition("::")
    return f"{relative.as_posix()}::{rest}" if rest else relative.as_posix()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    cfg = get_config()
    known = load_known_issues()
    for item in items:
        node_id = remote_node_id(item)
        if node_id is None:
            continue
        item.add_marker(pytest.mark.timeout(cfg.test_timeout_s))
        if not cfg.configured:
            item.add_marker(pytest.mark.skip(reason=MISSING_ENV_REASON))
            continue
        if item.get_closest_marker("llm") and not cfg.llm_enabled:
            item.add_marker(pytest.mark.skip(reason=LLM_DISABLED_REASON))
        if item.get_closest_marker("heavy") and not cfg.heavy:
            item.add_marker(pytest.mark.skip(reason=HEAVY_DISABLED_REASON))
        if item.get_closest_marker("sadpath") and not cfg.sadpath_enabled:
            item.add_marker(pytest.mark.skip(reason=SADPATH_DISABLED_REASON))
        if item.get_closest_marker("disposable") and not cfg.disposable:
            item.add_marker(pytest.mark.skip(reason=DISPOSABLE_DISABLED_REASON))
        entry = known.get(node_id)
        if entry:
            reason = f"known: {entry['finding']} {entry['issue']}".strip()
            item.add_marker(pytest.mark.xfail(strict=False, reason=reason))


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    failures = config.stash.get(_TEARDOWN_KEY, [])
    kept = config.stash.get(_KEPT_KEY, [])
    if failures:
        terminalreporter.section("remote seed teardown: NOT removed")
        for line in failures:
            terminalreporter.write_line(line)
    if kept:
        terminalreporter.section("remote seed kept (AGNES_RC_KEEP_SEED=1)")
        for line in kept:
            terminalreporter.write_line(line)


@pytest.fixture(scope="session")
def remote_config() -> RemoteConfig:
    cfg = get_config()
    if not cfg.configured:
        pytest.skip(MISSING_ENV_REASON)
    return cfg


@pytest.fixture(scope="session")
def admin(remote_config: RemoteConfig) -> Iterator[RemoteClient]:
    client = RemoteClient(
        remote_config.base_url, remote_config.admin_token, remote_config.http_timeout_s, label="admin"
    )
    yield client
    client.close()


@pytest.fixture(scope="session")
def anonymous(remote_config: RemoteConfig) -> Iterator[RemoteClient]:
    client = RemoteClient(remote_config.base_url, None, remote_config.http_timeout_s)
    yield client
    client.close()


@pytest.fixture(scope="session")
def seeder(request: pytest.FixtureRequest, remote_config: RemoteConfig, admin: RemoteClient) -> Iterator[Seeder]:
    instance = Seeder(remote_config, admin)
    if not remote_config.keep_seed:
        request.config.stash[_SEEDER_KEY] = instance
    yield instance
    if _SEEDER_KEY in request.config.stash:
        del request.config.stash[_SEEDER_KEY]
    if remote_config.keep_seed:
        request.config.stash[_KEPT_KEY] = instance.kept_resources()
        instance.close()
        return
    failures = instance.teardown()
    if failures:
        request.config.stash[_TEARDOWN_KEY] = request.config.stash.get(_TEARDOWN_KEY, []) + failures
        warnings.warn(
            RemoteSeedTeardownWarning(
                f"{len(failures)} seeded resource(s) could not be removed: " + "; ".join(failures)
            ),
            stacklevel=1,
        )


def last_in_module(item: pytest.Item, nextitem: pytest.Item | None) -> bool:
    return nextitem is None or nextitem.path != item.path


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    yield
    if not last_in_module(item, nextitem):
        return
    instance = item.config.stash.get(_SEEDER_KEY, None)
    if instance is None or not instance.has_personas:
        return
    failures = instance.purge_persona_chats()
    if failures:
        item.config.stash[_TEARDOWN_KEY] = item.config.stash.get(_TEARDOWN_KEY, []) + failures


def _seeded(action):
    try:
        return action()
    except SeedError as exc:
        pytest.fail(f"seeding failed: {exc}", pytrace=False)


@pytest.fixture(scope="session")
def personas(seeder: Seeder):
    return _seeded(seeder.personas)


@pytest.fixture(scope="session")
def seeded_tables(seeder: Seeder, personas):
    return _seeded(seeder.tables)


@pytest.fixture(scope="session")
def analyst_agent(seeder: Seeder, personas):
    agent = _seeded(seeder.agent)
    if agent is None:
        pytest.skip(seeder.agent_unavailable_reason or "no agent could be created")
    return agent


@pytest.fixture(scope="session")
def analyst_a(seeder: Seeder, personas) -> RemoteClient:
    return seeder.client("analyst_a")


@pytest.fixture(scope="session")
def analyst_a_session(seeder: Seeder, personas) -> RemoteClient:
    return seeder.client("analyst_a", "session")


@pytest.fixture(scope="session")
def analyst_b(seeder: Seeder, personas) -> RemoteClient:
    return seeder.client("analyst_b")


@pytest.fixture(scope="session")
def artifacts_on(admin: RemoteClient) -> bool:
    return artifacts_flag_effective(admin)


@pytest.fixture(scope="session")
def persona_clients(seeder: Seeder, personas, admin: RemoteClient) -> dict[str, RemoteClient]:
    return {
        "admin": admin,
        "analyst_a": seeder.client("analyst_a"),
        "analyst_b": seeder.client("analyst_b"),
        "viewer": seeder.client("viewer"),
    }
