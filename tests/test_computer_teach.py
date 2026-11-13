from __future__ import annotations

import itertools
import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest

from src.computers import hand, logins, teach
from tests.test_computer_logins import FakeLogins, vaulted  # noqa: F401
from tests.test_computers_api import OWNER, make, world  # noqa: F401

PASSWORD = "hunter2-correct-horse"


class FakeRecordings:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.ids = itertools.count(1)

    def create(self, computer_id, owner_user_id):
        row = {
            "id": f"r{next(self.ids)}",
            "computer_id": computer_id,
            "owner_user_id": owner_user_id,
            "status": "recording",
            "stop_reason": None,
            "steps": [],
            "skill_name": None,
            "skill_entity_id": None,
            "test_status": "none",
            "test_report": [],
            "started_at": datetime.now(UTC).isoformat(),
            "stopped_at": None,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        self.rows[row["id"]] = row
        return dict(row)

    def get(self, recording_id):
        row = self.rows.get(recording_id)
        return dict(row) if row else None

    def open_for_computer(self, computer_id):
        for row in self.rows.values():
            if row["computer_id"] == computer_id and row["status"] == "recording":
                return dict(row)
        return None

    def latest_unsaved(self, computer_id):
        rows = [r for r in self.list_for_computer(computer_id) if r["status"] == "stopped" and r["steps"]]
        return rows[0] if rows else None

    def list_for_computer(self, computer_id, limit=50):
        return [dict(r) for r in reversed(list(self.rows.values())) if r["computer_id"] == computer_id]

    def _update(self, recording_id, only, **fields):
        row = self.rows.get(recording_id)
        if row is None or (only and row["status"] != only):
            return None
        row.update(fields)
        return dict(row)

    def mutate_steps(self, recording_id, mutate, max_steps):
        row = self.rows.get(recording_id)
        if row is None or row["status"] != "recording":
            return None
        row["steps"] = list(mutate(list(row["steps"])))[:max_steps]
        return dict(row)

    def stop(self, recording_id, reason):
        return self._update(recording_id, "recording", status="stopped", stop_reason=reason)

    def set_draft(self, recording_id, skill_name, entity_id):
        return self._update(recording_id, "stopped", status="drafted", skill_name=skill_name, skill_entity_id=entity_id)

    def set_test(self, recording_id, status, report):
        return self._update(recording_id, None, test_status=status, test_report=report)


@pytest.fixture
def taught(world, vaulted, monkeypatch):  # noqa: F811
    repo, _vault, bus = vaulted
    recordings = FakeRecordings()
    monkeypatch.setattr(teach, "_recordings", lambda: recordings)
    monkeypatch.setattr(teach, "_coordination", lambda: bus)
    monkeypatch.setattr(teach, "saved_login_origins", lambda cid: {r["origin"] for r in repo.list_for_computer(cid)})
    monkeypatch.setattr(hand, "computers_repo", lambda: world.repo)
    monkeypatch.setattr("src.repositories.computers_repo", lambda: world.repo)
    monkeypatch.setattr(hand, "write_audit", lambda **kw: None)
    monkeypatch.setattr(hand, "_resolve", lambda row, word: None)
    monkeypatch.setattr(
        "src.computers.config.switch_value",
        lambda name: name in ("computers", "computer_browser", "computer_logins", "computer_teach"),
    )
    world.recordings, world.bus = recordings, bus
    return world


def _step(kind, url="https://shop.example.com/cart", **extra):
    return {"kind": kind, "url": url, "title": "Cart", "snapshot": '- heading "Cart"', **extra}


def _token(computer_id):
    return logins.extension_token(computer_id)


def _ingest(w, computer_id, steps, key=None):
    rid = next(iter(w.recordings.rows))
    key = w.bus.kv_get(teach._key("ingest_key", rid)) if key is None else key
    return teach.ingest(computer_id, _token(computer_id), key, steps)


def _begin(w):
    row = make(w, status="running")
    base = f"/api/v1/computers/{row['id']}"
    assert w.http.post(f"{base}/teach/start", headers=w.owner).json()["detail"]["code"] == "screen_not_held"
    assert w.http.post(f"{base}/take-control", headers=w.owner).status_code == 200
    started = w.http.post(f"{base}/teach/start", headers=w.owner)
    assert started.status_code == 201
    return row, base, started.json()


def test_a_password_is_never_recorded_and_the_sign_in_keeps_only_the_site(taught):
    row, _base, _started = _begin(taught)
    computer = {"id": row["id"], "owner_user_id": OWNER}
    logins.add_login(computer, OWNER, "shop.example.com", "", "me", PASSWORD)
    answer = _ingest(
        taught,
        row["id"],
        [
            _step("navigate"),
            _step("type", role="textbox", name="Email", css="#email", text="me"),
            _step("sign_in", text=PASSWORD, snapshot=PASSWORD),
            _step("type", role="textbox", name="Note", css="#note", text=f"pw {PASSWORD}"),
        ],
    )
    assert answer == {"recording": True, "accepted": 4}
    stored = taught.recordings.rows[_started_id(taught)]["steps"]
    assert [s["kind"] for s in stored] == ["navigate", "sign_in", "type"]
    assert PASSWORD not in json.dumps(stored)
    assert "text" not in stored[1] and "snapshot" not in stored[1]


def _started_id(w):
    return next(iter(w.recordings.rows))


def test_the_recording_stops_at_200_steps_and_at_15_minutes(taught):
    row, _base, _started = _begin(taught)
    for _ in range(5):
        answer = _ingest(taught, row["id"], [_step("navigate", f"https://a.example.com/{i}") for i in range(50)])
    recording = taught.recordings.rows[_started_id(taught)]
    assert (len(recording["steps"]), recording["status"], recording["stop_reason"]) == (200, "stopped", "step_cap")
    assert answer["recording"] is False

    other = make(taught, status="running")
    taught.repo.update(other["id"], held_by_user_id=OWNER)
    old = taught.recordings.create(other["id"], OWNER)
    taught.recordings.rows[old["id"]]["started_at"] = (datetime.now(UTC) - timedelta(minutes=16)).isoformat()
    assert teach.current(other["id"]) is None
    assert taught.recordings.rows[old["id"]]["stop_reason"] == "time_cap"


def test_a_taught_task_becomes_a_private_draft_skill_that_is_tested_step_by_step(taught, monkeypatch):
    import asyncio

    row, base, started = _begin(taught)
    computer = {"id": row["id"], "owner_user_id": OWNER}
    logins.add_login(computer, OWNER, "shop.example.com", "", "me", PASSWORD)
    token = _token(row["id"])
    _ingest(
        taught,
        row["id"],
        [
            _step("navigate"),
            _step("sign_in"),
            _step("click", role="button", name="Buy", css="#buy"),
            _step("navigate", "https://pay.example.net/done"),
        ],
    )
    back = taught.http.post(f"{base}/hand-back", headers=taught.owner)
    assert back.status_code == 200
    assert taught.recordings.rows[started["id"]]["stop_reason"] == "hand_back"

    unnamed = taught.http.post(f"{base}/teach/stop", json={"name": "buy-the-cart"}, headers=taught.owner)
    assert (unnamed.status_code, unnamed.json()["detail"]["code"]) == (409, "recording_required")
    stopped = taught.http.post(
        f"{base}/teach/stop", json={"name": "buy-the-cart", "recording_id": started["id"]}, headers=taught.owner
    )
    assert stopped.status_code == 201, stopped.text
    body = stopped.json()
    assert body["boundaries"] == ["https://shop.example.com", "https://pay.example.net"]
    assert body["needs_logins"] == [{"origin": "https://shop.example.com", "saved": True}]
    assert body["recording"]["status"] == "drafted"

    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(body["skill_id"])
    assert entity["visibility_status"] == "hidden" and entity["owner_user_id"] == OWNER

    skill_md, steps = teach.build_bundle(taught.recordings.rows[started["id"]], "buy-the-cart", "d", row["id"]), None
    assert "boundaries:" in skill_md["skill_md"] and "needs_logins:" in skill_md["skill_md"]
    with zipfile.ZipFile(__import__("io").BytesIO(skill_md["zip"])) as zf:
        steps = json.loads(zf.read("buy-the-cart/steps.json"))
    assert len(steps["steps"]) == 4 and steps["steps"][0]["snapshot"]

    async def fill(computer_row, user_id, session_id, site, login_id):
        return {"filled": True}

    monkeypatch.setattr(logins, "fill", fill)
    taught.http.post(f"{base}/take-control", headers=taught.owner)
    taught.http.post(f"{base}/hand-back", headers=taught.owner)
    taught.bus.kv_set(teach._key("seen", row["id"]), "1", ttl_s=60)
    started_test, nonce = teach.begin_test(row, taught.recordings.rows[started["id"]])
    assert started_test["test_status"] == "running"

    async def answer_steps():
        for index in (0, 2):
            while taught.bus.kv_get(teach._key("command", row["id"])) is None:
                await asyncio.sleep(0)
            ok = index != 2
            teach.report_result(row["id"], token, started["id"], nonce, index, ok, None if ok else "element_not_found")

    async def run():
        await asyncio.gather(teach.run_test(row, taught.recordings.rows[started["id"]], OWNER, nonce), answer_steps())

    monkeypatch.setattr(teach, "STEP_WAIT_SECONDS", 5.0)
    monkeypatch.setattr(teach, "TICK_SECONDS", 0.05)
    asyncio.run(run())
    finished = taught.recordings.rows[started["id"]]
    assert finished["test_status"] == "failed"
    assert [e["status"] for e in finished["test_report"]] == ["passed", "passed", "failed", "skipped"]


def test_a_batch_without_the_key_is_refused_and_two_batches_both_stay(taught):
    row, _base, _started = _begin(taught)
    with pytest.raises(teach.ComputerError) as refused:
        _ingest(taught, row["id"], [_step("navigate")], key="forged")
    assert refused.value.status_code == 403
    _ingest(taught, row["id"], [_step("navigate")])
    _ingest(taught, row["id"], [_step("navigate", "https://b.example.com/")])
    assert len(taught.recordings.rows[_started_id(taught)]["steps"]) == 2
    taught.repo.update(row["id"], held_by_user_id=None)
    with pytest.raises(teach.ComputerError) as released:
        _ingest(taught, row["id"], [_step("navigate")])
    assert released.value.code == "screen_not_held"


def test_an_empty_save_keeps_the_recording_open_and_a_refused_save_stays_retryable(taught):
    row, base, started = _begin(taught)
    empty = taught.http.post(f"{base}/teach/stop", json={"name": "empty-task"}, headers=taught.owner)
    assert (empty.status_code, empty.json()["detail"]["code"]) == (409, "nothing_recorded")
    assert taught.recordings.rows[started["id"]]["status"] == "recording"

    _ingest(taught, row["id"], [_step("navigate")])
    refused = taught.http.post(
        f"{base}/teach/stop", json={"name": "short-one", "description": "too short"}, headers=taught.owner
    )
    assert refused.status_code == 422
    assert taught.recordings.rows[started["id"]]["status"] == "stopped"
    shown = taught.http.get(f"/api/v1/computers/{row['id']}", headers=taught.owner).json()
    assert shown["teach"]["unsaved_recording_id"] == started["id"]
    retried = taught.http.post(
        f"{base}/teach/stop", json={"name": "short-one", "recording_id": started["id"]}, headers=taught.owner
    )
    assert retried.status_code == 201
