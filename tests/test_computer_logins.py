from __future__ import annotations

import contextlib
import itertools

import pytest

from app.coordination.memory import MemoryCoordinationBackend
from src.computers import logins
from src.computers.errors import ComputerError
from tests.test_computers_api import OWNER, make, world  # noqa: F401
from tests.test_computers_service import FakeVault

PASSWORD = "hunter2-correct-horse"


class FakeLogins:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.ids = itertools.count(1)

    def begin(self):
        return contextlib.nullcontext()

    def create(self, computer_id, origin, label, username, created_by, *, conn=None):
        login_id = f"l{next(self.ids)}"
        row = {
            "id": login_id,
            "computer_id": computer_id,
            "origin": origin,
            "label": label,
            "username": username,
            "secret_ref": f"computer_login/{login_id}",
            "created_by": created_by,
            "created_at": "2026-11-07T00:00:00+00:00",
            "last_used_at": None,
        }
        self.rows[login_id] = row
        return dict(row)

    def get(self, login_id):
        row = self.rows.get(login_id)
        return dict(row) if row else None

    def list_for_computer(self, computer_id):
        return [dict(r) for r in self.rows.values() if r["computer_id"] == computer_id]

    def delete(self, login_id, *, conn=None):
        self.rows.pop(login_id, None)

    def touch_used(self, login_id):
        self.rows[login_id]["last_used_at"] = "2026-11-07T01:00:00+00:00"


@pytest.fixture
def vaulted(monkeypatch):
    repo, vault, bus = FakeLogins(), FakeVault(), MemoryCoordinationBackend()
    monkeypatch.setattr(logins, "_logins", lambda: repo)
    monkeypatch.setattr(logins, "_vault", lambda: vault)
    monkeypatch.setattr(logins, "_coordination", lambda: bus)
    monkeypatch.setattr(logins, "_audit_use", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.computers.config.switch_value", lambda name: name in ("computers", "computer_browser", "computer_logins")
    )
    return repo, vault, bus


def test_a_login_round_trips_without_its_password_ever_being_returned(world, vaulted):  # noqa: F811
    _repo, vault, _bus = vaulted
    row = make(world, status="running")
    base = f"/api/v1/computers/{row['id']}/logins"
    added = world.http.post(
        base, json={"origin": "Example.com", "username": "me", "password": PASSWORD}, headers=world.owner
    )
    assert added.status_code == 201
    assert added.json()["origin"] == "https://example.com"
    listed = world.http.get(base, headers=world.owner)
    assert [r["username"] for r in listed.json()] == ["me"]
    assert PASSWORD not in added.text + listed.text
    assert any(PASSWORD in value for value in vault.values.values())
    assert world.http.get(base, headers=world.other).status_code == 404
    removed = world.http.delete(f"{base}/{added.json()['id']}", headers=world.owner)
    assert removed.status_code == 204
    assert world.http.get(base, headers=world.owner).json() == []
    assert not [v for v in vault.values.values() if PASSWORD in v]


def _grant_for(computer, row, bus, token):
    nonce = "n" * 32
    payload = {
        "v": logins.GRANT_VERSION,
        "computer_id": computer,
        "login_id": row["id"],
        "origin": row["origin"],
        "nonce": nonce,
        "exp": 4102444800,
    }
    bus.kv_set(logins._key("grant", nonce), "1", ttl_s=60)
    return logins.sign_grant(token, payload), nonce


def test_the_password_is_released_only_to_a_page_of_the_logins_own_site(vaulted, monkeypatch):
    _repo, _vault, bus = vaulted
    computer = {"id": "c1", "owner_user_id": OWNER, "allowed_origins": []}
    monkeypatch.setattr("src.repositories.computers_repo", lambda: type("R", (), {"get": lambda self, i: computer})())
    row = logins.add_login(computer, OWNER, "example.com", "", "me", PASSWORD)
    token = logins.extension_token("c1")

    grant, nonce = _grant_for("c1", row, bus, token)
    with pytest.raises(ComputerError) as refused:
        logins.redeem("c1", token, grant, "https://evil.example.net")
    assert refused.value.code == "origin_mismatch"
    assert bus.kv_get(logins._key("result", nonce)) == '{"error": "origin_mismatch"}'

    grant, _ = _grant_for("c1", row, bus, token)
    released = logins.redeem("c1", token, grant, "https://example.com")
    assert (released["username"], released["password"]) == ("me", PASSWORD)
    with pytest.raises(ComputerError) as replay:
        logins.redeem("c1", token, grant, "https://example.com")
    assert replay.value.code == "grant_used"


def test_a_saved_password_is_hidden_wherever_it_shows_up(vaulted):
    computer = {"id": "c1", "owner_user_id": OWNER}
    logins.add_login(computer, OWNER, "example.com", "", "me", PASSWORD)
    values = logins.scrub_values("c1")
    frame = {"type": "tool_result", "output": f"textbox: {PASSWORD}", "parts": [{"text": f"p={PASSWORD}"}]}
    scrubbed = logins.scrub_data(frame, values)
    assert PASSWORD not in str(scrubbed)
    assert logins.REDACTED in scrubbed["output"]
