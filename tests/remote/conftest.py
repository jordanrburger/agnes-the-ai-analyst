from __future__ import annotations

import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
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
from tests.remote._fast import EXCLUDED_MARKERS, is_fast
from tests.remote._seed import Seeder, SeedError

REMOTE_DIR = Path(__file__).resolve().parent
KNOWN_ISSUES_PATH = REMOTE_DIR / "known_issues.yaml"
KNOWN_ISSUE_KEYS = ("issue", "note", "match", "intermittent")
TRACKER_ID = re.compile(r"^(?:TEAG-[1-9][0-9]*|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*)$")
_TEARDOWN_KEY = pytest.StashKey[list[str]]()
_KEPT_KEY = pytest.StashKey[list[str]]()
_SEEDER_KEY = pytest.StashKey[Seeder]()
ASSERT_OPERAND_MAX_CHARS = 240


class RemoteSeedTeardownWarning(UserWarning):
    pass


@dataclass(frozen=True)
class KnownIssue:
    issue: str
    note: str
    match: re.Pattern[str] | None = None

    @property
    def reason(self) -> str:
        return f"known: {self.issue}"


_KNOWN_KEY = pytest.StashKey[KnownIssue]()


def _known_issue(source: str, node_id: str, entry: object) -> KnownIssue:
    where = f"{source}: entry {node_id!r}"
    if not isinstance(entry, dict):
        raise pytest.UsageError(f"{where} must map {', '.join(KNOWN_ISSUE_KEYS)}")
    unknown = sorted(str(key) for key in entry if key not in KNOWN_ISSUE_KEYS)
    if unknown:
        raise pytest.UsageError(f"{where} has unknown keys {unknown}; an entry takes {', '.join(KNOWN_ISSUE_KEYS)}")
    issue, note, pattern = entry.get("issue"), entry.get("note"), entry.get("match")
    if not isinstance(issue, str) or not TRACKER_ID.match(issue):
        raise pytest.UsageError(
            f"{where} must name its open tracker in 'issue' (TEAG-<n> or <owner>/<repo>#<n>), got {issue!r}"
        )
    if not isinstance(note, str) or not note.strip():
        raise pytest.UsageError(f"{where} needs a one-line 'note' saying what fails")
    if not isinstance(entry.get("intermittent", False), bool):
        raise pytest.UsageError(f"{where}: 'intermittent' must be true or false")
    if entry.get("intermittent") is True and not (isinstance(pattern, str) and pattern.strip()):
        raise pytest.UsageError(f"{where}: an 'intermittent' entry needs a 'match', so another failure is not hidden")
    if pattern is None:
        return KnownIssue(issue, note)
    if not isinstance(pattern, str) or not pattern:
        raise pytest.UsageError(f"{where}: 'match' must be a non-empty regular expression")
    try:
        return KnownIssue(issue, note, re.compile(pattern))
    except (re.error, OverflowError, RecursionError) as exc:
        raise pytest.UsageError(f"{where}: 'match' is not a valid regular expression ({exc})") from exc


def load_known_issues(path: Path = KNOWN_ISSUES_PATH) -> dict[str, KnownIssue]:
    raw = yaml.safe_load(path.read_text())
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise pytest.UsageError(f"{path.name} must map test node ids to entries")
    return {str(node_id): _known_issue(path.name, str(node_id), entry) for node_id, entry in raw.items()}


def mark_known_issue(item: pytest.Item, entry: KnownIssue) -> None:
    item.stash[_KNOWN_KEY] = entry
    item.add_marker(pytest.mark.xfail(strict=False, reason=entry.reason))


def hold_to_known_issue(report: pytest.TestReport, call: pytest.CallInfo, entry: KnownIssue) -> None:
    if not (report.skipped and hasattr(report, "wasxfail")) or call.excinfo is None:
        return
    if call.excinfo.errisinstance(pytest.xfail.Exception):
        return
    failure = call.excinfo.exconly().strip()
    if entry.match is not None and not entry.match.search(failure):
        report.outcome = "failed"
        del report.wasxfail
        report.sections.append(
            ("known issue", f"{entry.issue} does not cover this failure: it does not match {entry.match.pattern!r}")
        )
        return
    report.wasxfail = f"{entry.reason} | {failure}"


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
        if is_fast(node_id) and not any(item.get_closest_marker(m) for m in EXCLUDED_MARKERS):
            item.add_marker(pytest.mark.remote_fast)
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
        if entry is not None:
            mark_known_issue(item, entry)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    entry = item.stash.get(_KNOWN_KEY, None)
    if entry is not None:
        hold_to_known_issue(outcome.get_result(), call, entry)


def _is_body(value: object) -> bool:
    return isinstance(value, (str, bytes)) and len(value) > ASSERT_OPERAND_MAX_CHARS


def _operand(value: object) -> str:
    if isinstance(value, bytes) and _is_body(value):
        return f"<{len(value)} bytes>"
    if isinstance(value, str) and _is_body(value):
        return f"<text of {len(value)} characters>"
    shown = repr(value)
    if len(shown) > ASSERT_OPERAND_MAX_CHARS:
        return f"<{type(value).__name__} of {len(shown)} characters>"
    return shown


def pytest_assertrepr_compare(config: pytest.Config, op: str, left: object, right: object) -> list[str] | None:
    if not (_is_body(left) or _is_body(right)):
        return None
    return [f"{_operand(left)} {op} {_operand(right)}"]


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
