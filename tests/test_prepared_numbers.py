from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.artifacts import prepared_numbers

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("artifact_prepared_consents", "artifact_prepared_results")
TABLE_OWNERS = {
    "src/repositories/artifact_prepared_numbers_pg.py",
    "src/models/artifact_prepared_numbers.py",
    "scripts/migrate_duckdb_to_pg/__init__.py",
    "src/accounts/references.py",
}
REPO_USERS = {
    "src/repositories/__init__.py",
    "src/artifacts/prepared_numbers.py",
    "app/api/me_prepared_numbers.py",
}


def _sources() -> list[Path]:
    found: list[Path] = []
    for top in ("app", "src", "services", "cli", "connectors", "scripts"):
        found.extend(path for path in (ROOT / top).rglob("*.py") if "node_modules" not in path.parts)
    return found


def test_only_the_owning_module_names_the_prepared_numbers_tables():
    offenders = []
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="ignore")
        relative = path.relative_to(ROOT).as_posix()
        if any(table in text for table in TABLES) and relative not in TABLE_OWNERS:
            offenders.append(relative)
        if "artifact_prepared_numbers_repo" in text and relative not in REPO_USERS:
            offenders.append(relative)
        if "ArtifactPreparedNumbersPgRepository" in text and relative not in TABLE_OWNERS | REPO_USERS:
            offenders.append(relative)
    assert offenders == []


def test_sealed_numbers_open_only_with_the_same_key_and_binding():
    key = os.urandom(32)
    aad = prepared_numbers._aad("art_1", "user_a", 2, "binding")
    plaintext = b'{"results":{"revenue":{"rows":[[918273645.125]]}}}'
    nonce, ciphertext = prepared_numbers.seal(plaintext, key, aad)

    assert b"918273645" not in ciphertext
    assert prepared_numbers.unseal(nonce, ciphertext, key, aad) == plaintext
    from cryptography.exceptions import InvalidTag

    for wrong in (
        prepared_numbers._aad("art_1", "user_b", 2, "binding"),
        prepared_numbers._aad("art_1", "user_a", 3, "binding"),
        prepared_numbers._aad("art_1", "user_a", 2, "other"),
    ):
        with pytest.raises(InvalidTag):
            prepared_numbers.unseal(nonce, ciphertext, key, wrong)
    with pytest.raises(InvalidTag):
        prepared_numbers.unseal(nonce, ciphertext, os.urandom(32), aad)


def test_a_job_result_keeps_only_counts_codes_and_durations():
    from app.worker.kinds_artifact_prepare import allowed_result

    raw = {
        "status": "prepared",
        "error_code": "budget_exhausted",
        "duration_ms": 1200,
        "calls": 136,
        "queries": 34,
        "rows": [[918273645.125]],
        "message": "upstream said 918273645.125 is wrong",
        "sql": "SELECT 918273645",
        "reason": "value 918273645",
    }
    kept = allowed_result(raw)
    assert kept == {
        "status": "prepared",
        "error_code": "budget_exhausted",
        "duration_ms": 1200,
        "calls": 136,
        "queries": 34,
    }
    assert "918273645" not in repr(kept)


def _consent(user: str, opened: datetime | None, calls: int = 0, state: str = "active") -> dict:
    return {
        "artifact_id": "art_1",
        "user_id": user,
        "generation": 1,
        "state": state,
        "last_open_at": opened,
        "last_call_count": calls,
    }


def test_capacity_prepares_the_most_recent_openers_first_and_skips_the_rest():
    zone = ZoneInfo("Europe/Prague")
    now = datetime(2026, 12, 2, 5, 30, tzinfo=zone)
    consents = [
        _consent("old", now - timedelta(days=1, hours=5), calls=40),
        _consent("newest", now - timedelta(hours=10), calls=40),
        _consent("middle", now - timedelta(hours=20), calls=40),
    ]
    chosen, skipped, inactive = prepared_numbers.plan(
        consents, now=now, zone=zone, inactive_days=3, cap_for=lambda _a: 100, used_for=lambda _a: 10
    )
    assert [c.user_id for c in chosen] == ["newest", "middle"]
    assert [c.user_id for c in skipped] == ["old"]
    assert inactive == []


def test_inactivity_counts_whole_working_days_and_ignores_the_weekend():
    zone = ZoneInfo("UTC")
    monday = datetime(2026, 12, 7, 5, 30, tzinfo=UTC)
    friday_open = datetime(2026, 12, 4, 16, 0, tzinfo=UTC)
    wednesday_open = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
    tuesday_open = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    assert prepared_numbers.working_days_between(friday_open, monday, zone) == 0
    assert prepared_numbers.working_days_between(wednesday_open, monday, zone) == 2
    assert prepared_numbers.working_days_between(tuesday_open, monday, zone) == 3
    chosen, _skipped, inactive = prepared_numbers.plan(
        [
            _consent("friday", friday_open),
            _consent("wednesday", wednesday_open),
            _consent("tuesday", tuesday_open),
            _consent("never", None),
        ],
        now=monday,
        zone=zone,
        inactive_days=3,
        cap_for=lambda _a: 0,
        used_for=lambda _a: 0,
    )
    assert [c.user_id for c in chosen] == ["friday", "wednesday"]
    assert sorted(c["user_id"] for c in inactive) == ["never", "tuesday"]


def test_the_morning_window_is_on_working_days_only(monkeypatch):
    values = {("artifacts", "prepared_numbers", "window_start"): "05:00"}
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: values.get(tuple(keys), default))
    tuesday = datetime(2026, 12, 1, 5, 15, tzinfo=UTC)
    saturday = datetime(2026, 12, 5, 5, 15, tzinfo=UTC)
    assert prepared_numbers.window(tuesday)[:2] == (True, "2026-12-01")
    assert prepared_numbers.window(tuesday.replace(hour=7, minute=1))[0] is False
    assert prepared_numbers.window(saturday)[0] is False


def test_switching_on_without_a_stable_vault_key_is_refused(monkeypatch):
    from src.artifacts.errors import ArtifactError

    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)
    with pytest.raises(ArtifactError) as refused:
        prepared_numbers.give_consent(object(), {"id": "art_1", "data_mode": "viewer"}, {"id": "u"}, surface="test")
    assert refused.value.code == "vault_key_unstable"


def test_only_a_person_session_of_the_reader_counts_as_presence():
    import time

    origin = {"k": "session", "iat": int(time.time()) - 10, "exp": int(time.time()) + 3600, "person": True}
    user = {"id": "reader", "email": "r@example.com"}
    cookie = {"sb": "cookie", "sadm": "reader", "org": origin}
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie}, user) is None
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "sb": "pat"}}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie, "vas": True}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "sadm": "admin"}}, user) is not None
    chat = {**origin}
    chat.pop("person")
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "org": chat}}, user) is not None
    assert prepared_numbers.reader_presence_refusal({}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie}, None) is not None


def test_new_readers_without_a_measured_run_cannot_push_preparation_past_half_the_budget():
    zone = ZoneInfo("UTC")
    now = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)
    consents = [
        {**_consent(f"new-{index}", now - timedelta(hours=index + 1)), "last_call_count": None} for index in range(10)
    ]
    chosen, skipped, _inactive = prepared_numbers.plan(
        consents,
        now=now,
        zone=zone,
        inactive_days=3,
        cap_for=lambda _a: 100,
        used_for=lambda _a: 0,
        unmeasured_for=lambda _a: 40,
    )
    assert [c.user_id for c in chosen] == ["new-0", "new-1"]
    assert len(skipped) == 8
    assert sum(c.reserve for c in chosen) <= 100


def test_a_running_preparation_stops_before_a_call_past_the_allowance(monkeypatch):
    spent = {"calls": 0}
    authority = prepared_numbers.PreparationAuthority(
        "art_1", "reader", 7, "digest", allowance=100, spent=lambda: spent["calls"]
    )
    monkeypatch.setattr(authority, "holds", lambda: True)
    spent["calls"] = 99
    assert authority.admits_call() is True
    spent["calls"] = 100
    assert authority.admits_call() is False
    assert authority.over_capacity is True


def test_a_successful_query_with_no_rows_is_a_usable_preparation():
    assert prepared_numbers._usable({"revenue": {"columns": ["n"], "rows": [], "error": None}}) is True
    assert prepared_numbers._usable({"revenue": {"rows": [], "error": "the warehouse refused"}}) is False


def _code_binding(user: str, purpose: str) -> dict:
    import time

    origin = {"k": "session", "iat": int(time.time()) - 10, "exp": int(time.time()) + 3600, "person": True}
    return {"sb": "code", "cms": 1, "cadm": user, "org": origin, "pur": purpose}


def test_the_viewers_own_view_frame_counts_as_the_reader_and_nothing_else_does():
    user = {"id": "reader", "email": "r@example.com"}
    assert prepared_numbers.reader_presence_refusal({"bnd": _code_binding("reader", "view")}, user) is None
    assert prepared_numbers.reader_presence_refusal({"bnd": _code_binding("reader", "ask")}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": _code_binding("reader", "embed")}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": _code_binding("admin", "view")}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": _code_binding("reader", "view"), "vas": True}, user)
    unbound = {k: v for k, v in _code_binding("reader", "view").items() if k != "pur"}
    assert prepared_numbers.reader_presence_refusal({"bnd": unbound}, user) is not None


def test_the_sandboxed_document_may_read_prepared_numbers_across_origins_but_not_the_consent_page(monkeypatch):
    from app.artifacts import data_cors

    monkeypatch.setattr("app.artifacts.access.artifacts_enabled", lambda: True)

    def scope(path: str) -> dict:
        return {
            "type": "http",
            "agnes_artifacts_host": True,
            "agnes_artifacts_original_path": path,
            "headers": [(b"origin", b"null")],
        }

    assert data_cors.is_sandboxed_data_request(scope("/p/abc/prepared")) is True
    assert data_cors.is_sandboxed_data_request(scope("/p/abc/prepared/state")) is True
    assert data_cors.is_sandboxed_data_request(scope("/p/abc/prepared/consent")) is False


def test_certified_input_calls_count_toward_the_preparation_budget(monkeypatch):
    from types import SimpleNamespace

    from src.artifacts import certified_entries

    with_inputs = SimpleNamespace(name="arr")
    plain = SimpleNamespace(name="sql")
    monkeypatch.setattr(certified_entries, "reads_inputs", lambda query: query is with_inputs)
    monkeypatch.setattr(
        certified_entries, "current", lambda query: SimpleNamespace(definition={"id": "cq_arr", "inputs": [{}]})
    )
    keys = prepared_numbers.budget_keys("art_1", SimpleNamespace(queries=(with_inputs, plain)))
    assert keys[0] == "art_1" and len(keys) == 2 and keys[1].endswith("cq_arr")

    counts = {keys[0]: 3, keys[1]: 40}

    class Repo:
        def read_counter(self, scope, key, bucket):
            return counts[key]

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: Repo())
    assert prepared_numbers._calls_today(keys) == 43


def test_a_one_call_daily_limit_leaves_no_call_for_preparation(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"max_fetch_calls_per_day": 1})
    assert prepared_numbers._call_cap("art_1") == 0
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"max_fetch_calls_per_day": 0})
    assert prepared_numbers._call_cap("art_1") is None

    zone = ZoneInfo("UTC")
    now = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)
    chosen, skipped, _ = prepared_numbers.plan(
        [
            {**_consent("crm", now - timedelta(hours=1)), "last_call_count": 1},
            {**_consent("sql_only", now - timedelta(hours=2)), "last_call_count": 0},
        ],
        now=now,
        zone=zone,
        inactive_days=3,
        cap_for=lambda _a: 0,
        used_for=lambda _a: 0,
        unmeasured_for=lambda _a: 0,
    )
    assert [c.user_id for c in chosen] == ["sql_only"] and [c.user_id for c in skipped] == ["crm"]
    nothing = prepared_numbers.PreparationAuthority("art_1", "crm", 1, "d", allowance=0, spent=lambda: 0)
    assert nothing.within_allowance() is False


def test_a_report_the_person_can_no_longer_open_shows_no_title(monkeypatch):
    from app.api import me_prepared_numbers

    class Repo:
        def get(self, artifact_id):
            return {"id": artifact_id, "status": "final", "title": "Board plan Q4"}

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: Repo())
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: None)
    monkeypatch.setattr("app.artifacts.access.public_link_active", lambda artifact: True)
    row = {"artifact_id": "art_1", "title": "Board plan Q4"}
    assert me_prepared_numbers._shown_title(row, {"id": "u"}) == me_prepared_numbers.NO_LONGER_OPEN
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    assert me_prepared_numbers._shown_title(row, {"id": "u"}) == "Board plan Q4"


def test_a_certified_run_at_exactly_the_cap_keeps_computing_but_makes_no_further_call(monkeypatch):
    from src.artifacts.mcp_fetch import AdmissionRefused, call_gate, while_proceeding

    spent = {"calls": 2}
    authority = prepared_numbers.PreparationAuthority(
        "art_1", "reader", 7, "digest", allowance=2, spent=lambda: spent["calls"]
    )
    monkeypatch.setattr(authority, "holds", lambda: True)

    assert authority.proceed() is True
    assert authority.confirm() is True
    assert authority.over_capacity is False

    admitted: list[dict] = []
    admit = while_proceeding(admitted.append, call_gate(authority))
    with pytest.raises(AdmissionRefused):
        admit({"name": "third_page"})
    assert admitted == []
    assert authority.over_capacity is True


def test_an_ordinary_viewer_run_gates_calls_on_its_own_proceed():
    from types import SimpleNamespace

    from src.artifacts.mcp_fetch import call_gate

    watch = SimpleNamespace(proceed=lambda: True)
    assert call_gate(watch) is watch.proceed
    assert call_gate(None) is None


def test_a_reader_whose_only_access_is_a_public_link_gets_no_consent_page(monkeypatch):
    import time
    from types import SimpleNamespace

    from app.api.artifacts_reader import _prepared_consent_reader
    from src.artifacts.errors import NotFound

    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)

    class Users:
        def get_by_id(self, user_id):
            return {"id": user_id, "email": "r@example.com"}

    monkeypatch.setattr("src.repositories.users_repo", lambda: Users())
    origin = {"k": "session", "iat": int(time.time()) - 10, "exp": int(time.time()) + 3600, "person": True}
    ctx = SimpleNamespace(
        artifact={"id": "art_1", "data_mode": "viewer", "status": "final", "visibility": "public"},
        actor={"id": "reader"},
        read_only=False,
        binding={"sb": "cookie", "sadm": "reader", "org": origin},
    )
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: None)
    monkeypatch.setattr("app.artifacts.access.public_link_active", lambda artifact: True)
    with pytest.raises(NotFound):
        _prepared_consent_reader(ctx)

    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("src.artifacts.code_review.reader_view", lambda artifact, repo=None: artifact)
    artifact, user = _prepared_consent_reader(ctx)
    assert artifact["id"] == "art_1" and user["id"] == "reader"


def test_a_public_link_reader_is_not_offered_consent_and_an_old_consent_points_to_the_list(monkeypatch):
    import time

    origin = {"k": "session", "iat": int(time.time()) - 10, "exp": int(time.time()) + 3600, "person": True}
    claims = {"bnd": {"sb": "cookie", "sadm": "reader", "org": origin}}
    user = {"id": "reader", "email": "r@example.com"}
    artifact = {"id": "art_1", "data_mode": "viewer", "status": "final"}
    consents: dict = {}

    class Repo:
        def get_consent(self, artifact_id, user_id):
            return consents.get((artifact_id, user_id))

    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)
    monkeypatch.setattr(prepared_numbers, "_repo", lambda: Repo())
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr(prepared_numbers, "granted_reader", lambda u, a: False)
    monkeypatch.setattr(prepared_numbers, "manage_url", lambda: "https://agnes.example.com/me/prepared-numbers")

    assert prepared_numbers.manifest_flag(artifact, claims, user) is None
    assert prepared_numbers.reader_host_state(object(), artifact, user, "/p/s/prepared/consent")["available"] is False

    consents[("art_1", "reader")] = {"state": "active"}
    flag = prepared_numbers.manifest_flag(artifact, claims, user)
    assert flag["consent"] is True and flag["manage_url"].endswith("/me/prepared-numbers")
    state = prepared_numbers.reader_host_state(object(), artifact, user, "/p/s/prepared/consent")
    assert state["consent_url"].endswith("/me/prepared-numbers")


def test_a_certified_result_is_kept_with_its_rows_not_as_a_pointer_to_the_page_cache(monkeypatch):
    from types import SimpleNamespace

    from app.coordination.memory import MemoryCoordinationBackend
    from src.artifacts import certified_input_live
    from src.artifacts.live_data import LiveDataService

    artifact = {"id": "art_1", "share_generation": 3, "data_mode": "viewer"}
    viewer = {"id": "reader"}
    manifest = SimpleNamespace(hash="m1", queries=(), fetches=())
    cache = MemoryCoordinationBackend()
    live = LiveDataService(repo=None, data_repo=None, store=None, runner=None, cache=cache, limits={})
    monkeypatch.setattr(live, "manifest", lambda a: manifest)
    key = certified_input_live._key(artifact, manifest, viewer, "c_mrr")
    cache.kv_set(
        certified_input_live._rows_key(key, "run-7"),
        "\n".join(certified_input_live._rows_lines([[918273645]])),
        ttl_s=600,
    )
    meta = {"columns": ["mrr"], "row_count": 1, "refreshed_at": "2026-12-02T06:12:00+00:00", "run_id": "run-7"}
    plain = {"columns": ["n"], "rows": [[1]], "refreshed_at": "2026-12-02T06:12:00+00:00"}
    monkeypatch.setattr(
        live,
        "_viewer_cached",
        lambda a, v: {"refreshed_at": None, "enforcement_mode": "service", "results": {"c_mrr": meta, "f": plain}},
    )

    captured = prepared_numbers.capture(live, artifact, viewer)

    assert captured["results"]["c_mrr"]["rows"] == [[918273645]]
    assert certified_input_live.ROWS_OF not in captured["results"]["c_mrr"]
    assert captured["results"]["c_mrr"]["run_id"] == "run-7"
    assert captured["results"]["f"]["rows"] == [[1]]

    cache.kv_delete(certified_input_live._rows_key(key, "run-7"))
    lost = prepared_numbers.capture(live, artifact, viewer)
    assert "c_mrr" not in lost["results"]
