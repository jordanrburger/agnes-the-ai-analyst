from __future__ import annotations

import dataclasses
import json

import httpx
import pytest

from tests.remote import _inventory, _seed
from tests.remote._config import load_config
from tests.remote._seed import CHAT_SESSIONS, Persona, SeededTables, Seeder, SeedError


class FakeClient:
    def __init__(self, pages: list[httpx.Response], delete_status: int = 204) -> None:
        self.pages = pages
        self.delete_status = delete_status
        self.listed: list[dict] = []
        self.deleted: list[str] = []
        self.log: list[str] = []

    def get(self, path: str, **kwargs) -> httpx.Response:
        assert path == CHAT_SESSIONS
        self.listed.append(dict(kwargs.get("params") or {}))
        self.log.append("list")
        return self.pages.pop(0)

    def delete(self, path: str, **kwargs) -> httpx.Response:
        self.deleted.append(path)
        self.log.append(f"delete {path}")
        return httpx.Response(self.delete_status, request=httpx.Request("DELETE", "https://x" + path))

    def close(self) -> None:
        pass


def _page(ids: list[str], next_cursor: str | None, status: int = 200) -> httpx.Response:
    body = {"sessions": [{"id": i} for i in ids], "next_cursor": next_cursor}
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://x" + CHAT_SESSIONS))


@pytest.fixture
def seeder(monkeypatch: pytest.MonkeyPatch) -> Seeder:
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")
    monkeypatch.setenv("AGNES_RC_CHAT_PURGE_PAGE_SIZE", "2")
    cfg = load_config()
    instance = Seeder(cfg, FakeClient([]))
    instance._personas = {
        "analyst_a": Persona(key="analyst_a", email="a@example.com", user_id="u1", pat="pat-a"),
        "viewer": Persona(key="viewer", email="v@example.com", user_id="u2", pat=None),
    }
    return instance


def _wire(seeder: Seeder, monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    monkeypatch.setattr(seeder, "client", lambda key, credential="pat": client)


def test_every_page_of_chats_is_deleted_permanently(seeder, monkeypatch):
    client = FakeClient([_page(["c1", "c2"], "next"), _page(["c3"], None)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == []
    assert client.deleted == [f"{CHAT_SESSIONS}/{c}/permanent" for c in ("c1", "c2", "c3")]
    assert client.listed == [{"all": "true", "limit": 2}, {"all": "true", "limit": 2, "cursor": "next"}]


@pytest.mark.parametrize("status", [403, 404, 501, 503])
def test_chat_unavailable_is_not_a_failure(seeder, monkeypatch, status):
    client = FakeClient([_page([], None, status=status)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == []
    assert client.deleted == []


def test_a_persona_without_chat_access_is_skipped_and_the_others_are_purged(seeder, monkeypatch):
    seeder._personas["viewer"].pat = "pat-v"
    clients = {"analyst_a": FakeClient([_page(["c1"], None)]), "viewer": FakeClient([_page([], None, status=403)])}
    monkeypatch.setattr(seeder, "client", lambda key, credential="pat": clients[key])
    assert seeder.purge_persona_chats() == []
    assert clients["analyst_a"].deleted == [f"{CHAT_SESSIONS}/c1/permanent"]
    assert clients["viewer"].deleted == []


def test_a_failed_listing_or_delete_is_reported(seeder, monkeypatch):
    client = FakeClient([_page([], None, status=500)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == [f"chats of analyst_a: GET {CHAT_SESSIONS} status=500"]
    client = FakeClient([_page(["c1"], None)], delete_status=409)
    _wire(seeder, monkeypatch, client)
    failures = seeder.purge_persona_chats()
    assert failures == [f"chat c1 of analyst_a: DELETE {CHAT_SESSIONS}/c1/permanent status=409"]


def test_chats_are_purged_after_test_cleanups_and_before_the_personas(seeder, monkeypatch):
    client = FakeClient([_page(["c1"], None)])
    _wire(seeder, monkeypatch, client)
    seeder.register_cleanup("user analyst_a", lambda: client.log.append("delete user"))
    seeder.register_cleanup("persona chats", seeder._purge_chats_action())
    seeder.register_cleanup("chat c0", lambda: client.log.append("test cleanup"))
    assert seeder.teardown() == []
    assert client.log == ["test cleanup", "list", f"delete {CHAT_SESSIONS}/c1/permanent", "delete user"]


def test_purge_failures_surface_as_one_teardown_failure(seeder, monkeypatch):
    client = FakeClient([_page(["c1"], None)], delete_status=409)
    _wire(seeder, monkeypatch, client)
    seeder.register_cleanup("persona chats", seeder._purge_chats_action())
    failures = seeder.teardown()
    assert len(failures) == 1 and failures[0].startswith("persona chats: chat c1 of analyst_a:")


SEED = {
    "users": [{"key": "analyst_a", "id": "u1", "email": "rcqa-r-analyst_a@example.com"}],
    "groups": [{"key": "A", "id": "g1", "name": "rcqa-r-A"}],
    "grants": [{"id": "gr1", "group_id": "g1", "resource_type": "data_package", "resource_id": "p1"}],
    "collections": [{"id": "c1", "name": "rcqa-r-sales"}],
    "packages": [{"id": "p1"}],
    "tables": [{"label": "T1_granted", "id": "t1"}],
}
GRANT_ROW = {
    "id": "gr1",
    "group_id": "g1",
    "resource_type": "data_package",
    "resource_id": "p1",
    "requirement": "available",
    "scope": None,
}


class RecordedApi:
    def __init__(
        self,
        *,
        group_name: str = "rcqa-r-A",
        grants: list[dict] | None = None,
        status: int = 200,
        hidden: tuple[str, ...] = (),
    ) -> None:
        self.status = status
        self.hidden = hidden
        self.routes: dict[str, object] = {
            "/api/users/u1": {
                "email": "rcqa-r-analyst_a@example.com",
                "active": True,
                "is_admin": False,
                "role": "analyst",
                "groups": [{"id": "g1", "name": group_name}],
            },
            "/api/admin/groups/g1": {"id": "g1", "name": group_name, "description": "seed"},
            "/api/admin/groups/g1/members": [{"email": "rcqa-r-analyst_a@example.com"}],
            "/api/admin/grants": [GRANT_ROW] if grants is None else grants,
            "/api/collections/c1": {
                "name": "rcqa-r-sales",
                "slug": "rcqa-r-sales",
                "visibility": "private",
                "files_total": 2,
            },
            "/api/admin/data-packages/p1": {"name": "sales", "tables": [{"id": "t1"}]},
            "/api/v2/catalog": {"tables": [{"id": "t1", "name": "sales"}]},
        }

    def get(self, path: str, **kwargs) -> httpx.Response:
        request = httpx.Request("GET", "https://x" + path)
        if self.status != 200:
            return httpx.Response(self.status, json={}, request=request)
        if path not in self.routes or path in self.hidden:
            return httpx.Response(404, json={}, request=request)
        return httpx.Response(200, json=self.routes[path], request=request)


def test_an_unchanged_instance_has_an_empty_inventory_diff():
    before = _inventory.read_inventory(RecordedApi(), SEED)
    after = _inventory.read_inventory(RecordedApi(), SEED)
    assert before["grants"]["gr1"]["requirement"] == "available"
    assert before["users"]["u1"]["groups"] == ["rcqa-r-A"]
    assert _inventory.diff_inventories(before, after) == []


def test_a_grant_lost_in_the_upgrade_is_reported():
    before = _inventory.read_inventory(RecordedApi(), SEED)
    after = _inventory.read_inventory(RecordedApi(grants=[]), SEED)
    assert _inventory.diff_inventories(before, after) == ["grants gr1: lost"]


def test_a_package_lost_in_the_upgrade_is_reported():
    before = _inventory.read_inventory(RecordedApi(), SEED)
    after = _inventory.read_inventory(RecordedApi(hidden=("/api/admin/data-packages/p1",)), SEED)
    assert _inventory.diff_inventories(before, after) == ["packages p1: lost"]


def test_an_object_missing_from_the_baseline_is_reported():
    before = _inventory.read_inventory(RecordedApi(hidden=("/api/admin/data-packages/p1",)), SEED)
    after = _inventory.read_inventory(RecordedApi(), SEED)
    assert _inventory.diff_inventories(before, after) == ["packages p1: missing before the upgrade"]


def test_a_missing_catalog_is_unreadable_not_data_loss():
    with pytest.raises(_inventory.InventoryError):
        _inventory.read_inventory(RecordedApi(hidden=("/api/v2/catalog",)), SEED)


def test_a_renamed_group_is_reported_everywhere_it_shows():
    before = _inventory.read_inventory(RecordedApi(), SEED)
    after = _inventory.read_inventory(RecordedApi(group_name="rcqa-r-Z"), SEED)
    problems = _inventory.diff_inventories(before, after)
    assert "groups g1: name changed 'rcqa-r-A' -> 'rcqa-r-Z'" in problems
    assert any(line.startswith("users u1: groups changed") for line in problems)


def test_an_unreadable_instance_exits_two(tmp_path, monkeypatch):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps(SEED))
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")

    class Unreadable(RecordedApi):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(status=500)

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

    monkeypatch.setattr(_inventory, "RemoteClient", Unreadable)
    assert _inventory.main(["--seed", str(seed), "--out", str(tmp_path / "inv.json")]) == 2


def test_the_seed_manifest_lists_what_the_seeder_created(seeder):
    seeder._groups = {"A": "g1"}
    seeder._grants = [{"id": "gr1", "group_id": "g1", "resource_type": "chat", "resource_id": "chat"}]
    seeder._collections = [{"id": "c1", "name": f"{seeder.cfg.prefix}sales"}]
    manifest = seeder.manifest()
    assert [u["key"] for u in manifest["users"]] == ["analyst_a", "viewer"]
    assert manifest["groups"] == [{"key": "A", "id": "g1", "name": f"{seeder.cfg.prefix}A"}]
    assert manifest["grants"][0]["id"] == "gr1"
    assert manifest["collections"][0]["id"] == "c1"
    assert manifest["tables"] == []


def test_the_seed_manifest_records_both_package_ids(seeder):
    seeder._tables = SeededTables("t1", "t4", "t2", "t3", "pkg-granted", "pkg-ungranted")
    assert seeder.manifest()["packages"] == [{"id": "pkg-granted"}, {"id": "pkg-ungranted"}]


def test_a_catalog_that_never_lists_the_tables_fails_the_seed(seeder, monkeypatch):
    monkeypatch.setattr(seeder, "cfg", dataclasses.replace(seeder.cfg, catalog_wait_s=0.0))
    with pytest.raises(SeedError):
        seeder._wait_for_catalog(["t1"])


def test_keep_needs_a_purge_compatible_run_id(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")
    monkeypatch.delenv("AGNES_RC_RUN_ID", raising=False)
    assert _seed.main(["--out", str(tmp_path / "seed.json"), "--keep"]) == 2
    assert "purge-compatible" in capsys.readouterr().err
