from __future__ import annotations

import asyncio
import hashlib
import http.server
import json
import threading
import time
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect
from websockets.sync.server import serve

from app.api import computers as computers_api
from app.api import computers_view
from src.computers import service
from src.computers.errors import ComputerError
from src.computers.runner_client import ComputersRunnerUnavailable
from tests.test_computers_service import FakeClient, FakeRepo, FakeVault, make_settings

OWNER = "analyst1"
OTHER = "viewer1"


class Repo(FakeRepo):
    def assignments_for(self, computer_id):
        return [dict(v) for v in self.links.values() if v["computer_id"] == computer_id]


class Users:
    def get_by_id(self, user_id):
        return {"id": user_id, "email": f"{user_id}@test.com"}


class Agents:
    def __init__(self):
        self.rows = {
            "mine": {"id": "mine", "name": "Mine", "owner_user_id": OWNER},
            "a-a": {"id": "a-a", "name": "Ann", "owner_user_id": OWNER},
            "a-b": {"id": "a-b", "name": "Bee", "owner_user_id": OWNER},
            "theirs": {"id": "theirs", "name": "Theirs", "owner_user_id": OTHER},
        }

    def get_by_id(self, agent_id, include_managed=False):
        return self.rows.get(agent_id)

    def get_by_slug(self, owner_user_id, slug):
        row = self.rows.get(slug)
        return row if row is not None and row["owner_user_id"] == owner_user_id else None


class Client(FakeClient):
    token = "runner-secret"

    def status(self, name):
        return {"state": "running", "ipv4": "10.0.0.2", "ready": True, "sessions": 0}


@pytest.fixture
def world(seeded_app, monkeypatch, tmp_path):
    repo, client, vault, users, agents = Repo(), Client(), FakeVault(), Users(), Agents()
    cfg = make_settings()
    for module in (service, computers_api):
        monkeypatch.setattr(module, "settings", lambda: cfg)
        monkeypatch.setattr(module, "enabled", lambda: True)
        monkeypatch.setattr(module, "computers_repo", lambda: repo)
        monkeypatch.setattr(module, "agents_repo", lambda: agents)
        monkeypatch.setattr(module, "users_repo", lambda: users)
    monkeypatch.setattr(computers_view, "computers_repo", lambda: repo)
    monkeypatch.setattr("app.api.agent_schedules.agents_repo", lambda: agents)
    monkeypatch.setattr(computers_view, "enabled", lambda: True)
    monkeypatch.setattr(service, "system_secrets_repo", lambda: vault)
    monkeypatch.setattr(service, "runner_client", lambda: client)
    monkeypatch.setattr(service, "get_instance_id", lambda: "inst-1")
    monkeypatch.setattr(service, "user_root_dir", lambda email: tmp_path / "users" / email)
    monkeypatch.setattr(service, "write_audit", lambda **kw: None)
    monkeypatch.setattr(computers_api, "write_audit", lambda **kw: None)

    class World:
        pass

    w = World()
    w.app, w.repo, w.client, w.cfg, w.agents = seeded_app, repo, client, cfg, agents
    w.http = seeded_app["client"]
    w.owner = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    w.other = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
    w.admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    return w


def make(w, owner=OWNER, status="stopped", default=False):
    row = w.repo.create(owner, "box", "vm", "agnes-computer/1", 2, 4096, 20, default)
    return w.repo.update(row["id"], status=status)


def test_routes_404_when_switch_off(seeded_app):
    http, headers = seeded_app["client"], {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert http.get("/api/v1/computers").status_code == 401
    response = http.get("/api/v1/computers", headers=headers)
    assert (response.status_code, response.json()["detail"]) == (404, "computers_disabled")
    assert http.post("/api/v1/computers", json={"name": "x"}, headers=headers).status_code == 404


def test_duckdb_backend_answers_501(seeded_app, monkeypatch):
    monkeypatch.setattr(computers_api, "enabled", lambda: True)
    monkeypatch.setattr(service, "enabled", lambda: True)
    response = seeded_app["client"].get(
        "/api/v1/computers", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert response.status_code == 501
    assert response.json()["error"] == "requires_postgres_backend"


def test_first_visit_creates_the_default_computer(world):
    rows = world.http.get("/api/v1/computers", headers=world.owner).json()
    assert [(r["name"], r["is_default"], r["status"]) for r in rows] == [("My computer", True, "stopped")]
    cid = rows[0]["id"]
    assert rows[0]["view_path"] == (f"/computers/{cid}/view/agnes-screen.html?path=computers/{cid}/view/websockify")
    assert len(world.http.get("/api/v1/computers", headers=world.owner).json()) == 1


def test_owner_sees_only_their_computers(world):
    mine, theirs = make(world), make(world, owner=OTHER)
    ids = {r["id"] for r in world.http.get("/api/v1/computers", headers=world.owner).json()}
    assert mine["id"] in ids and theirs["id"] not in ids


def test_other_person_gets_404_on_someone_elses_computer(world):
    row = make(world)
    base = f"/api/v1/computers/{row['id']}"
    for method, path in [("get", ""), ("post", "/start"), ("post", "/hibernate"), ("post", "/reset"), ("delete", "")]:
        response = getattr(world.http, method)(base + path, headers=world.other)
        assert (response.status_code, response.json()["detail"]) == (404, "computer_not_found"), (method, path)
    assert world.client.names() == []


def test_admin_can_read_but_not_change_someone_elses_computer(world):
    row = make(world)
    base = f"/api/v1/computers/{row['id']}"
    assert world.http.get(base, headers=world.admin).status_code == 200
    assert world.http.post(base + "/start", headers=world.admin).status_code == 404


def test_owner_runs_the_lifecycle(world):
    row = make(world)
    base = f"/api/v1/computers/{row['id']}"
    started = world.http.post(base + "/start", headers=world.owner)
    assert started.status_code == 200 and started.json()["status"] == "running"
    shown = world.http.get(base, headers=world.owner).json()
    assert shown["ready"] is True
    hibernated = world.http.post(base + "/hibernate", headers=world.owner)
    assert hibernated.json()["status"] == "hibernated"
    assert world.http.delete(base, headers=world.owner).status_code == 204
    assert world.repo.get(row["id"]) is None


def test_create_maps_service_errors_to_their_code(world):
    for _ in range(world.cfg.max_per_owner - 1):
        assert world.http.post("/api/v1/computers", json={"name": "n"}, headers=world.owner).status_code == 201
    response = world.http.post("/api/v1/computers", json={"name": "n"}, headers=world.owner)
    assert (response.status_code, response.json()["detail"]) == (409, "computer_limit_per_owner")


def test_assign_refuses_agents_the_owner_does_not_own(world):
    row = make(world)
    url = f"/api/v1/computers/{row['id']}/agents"
    refused = world.http.put(url, json={"agent_ids": ["theirs"]}, headers=world.owner)
    assert (refused.status_code, refused.json()["detail"]) == (422, "agent_not_owned")
    assert world.repo.links == {}
    accepted = world.http.put(url, json={"agent_ids": ["mine"]}, headers=world.owner)
    assert accepted.status_code == 200
    assert [a["id"] for a in accepted.json()["agents"]] == ["mine"]
    cleared = world.http.put(url, json={"agent_ids": []}, headers=world.owner)
    assert cleared.json()["agents"] == []


def test_the_owner_sets_allowed_sites_as_origins_behind_the_browser_switch(world, monkeypatch):
    row = make(world)
    url = f"/api/v1/computers/{row['id']}/sites"
    off = world.http.put(url, json={"sites": ["example.com"]}, headers=world.owner)
    assert (off.status_code, off.json()["detail"]) == (404, "computer_browser_disabled")
    monkeypatch.setattr(computers_api, "browser_enabled", lambda: True)
    monkeypatch.setattr(computers_api, "_teach_state", lambda row: None)
    set_ = world.http.put(url, json={"sites": ["Example.com/", "https://app.example.com:8443"]}, headers=world.owner)
    assert set_.status_code == 200, set_.text
    assert set_.json()["allowed_sites"] == ["https://example.com", "https://app.example.com:8443"]
    ipv6 = world.http.put(url, json={"sites": ["https://[::1]:8443"]}, headers=world.owner)
    assert ipv6.json()["allowed_sites"] == ["https://[::1]:8443"]
    for bad in ("https://example.com/path", "ftp://example.com", "user:pw@example.com", "https://example.com:nope"):
        refused = world.http.put(url, json={"sites": [bad]}, headers=world.owner)
        assert (refused.status_code, refused.json()["detail"]) == (422, "invalid_site")
    assert world.http.put(url, json={"sites": []}, headers=world.other).status_code == 404
    assert world.http.put(url, json={"sites": []}, headers=world.owner).json()["allowed_sites"] == []


def test_an_agent_asks_for_the_hand_the_owner_takes_control_and_hands_back(world, monkeypatch):
    from app.api import computers as api
    from src.computers import hand

    published, resolved, pushed, resumed = [], [], [], []
    monkeypatch.setattr(api, "browser_enabled", lambda: True)
    monkeypatch.setattr(api, "_teach_state", lambda row: None)
    monkeypatch.setattr(hand, "computers_repo", lambda: world.repo)
    monkeypatch.setattr(hand, "write_audit", lambda **kw: None)
    monkeypatch.setattr(hand, "_publish", lambda row, reason: published.append(reason))
    monkeypatch.setattr(hand, "_resolve", lambda row, word: resolved.append(word))
    monkeypatch.setattr(hand, "_push", lambda owner, session, computer: pushed.append(session))

    async def resume(request, session_id, text, user):
        resumed.append((session_id, text))

    real_side = api._agent_side
    monkeypatch.setattr(api, "_resume", resume)
    monkeypatch.setattr(api, "_session_of", lambda session_id, user: session_id == "s-1")
    monkeypatch.setattr(api, "_agent_side", lambda request, user: (real_side(request, user)[0], "s-1"))
    row = make(world, status="running")
    base = f"/api/v1/computers/{row['id']}"
    asked = world.http.post(f"{base}/hand-request", json={"reason": "Sign in with the code"}, headers=world.owner)
    assert asked.status_code == 200, asked.text
    assert asked.json()["hand_request"]["reason"] == "Sign in with the code"
    assert (published, pushed) == (["Sign in with the code"], ["s-1"])
    assert len(world.http.get(f"{base}/hold", headers=world.owner).json()["hand_request"]["requested_at"]) > 0
    assert world.http.post(f"{base}/hand-request", json={"reason": "x"}, headers=world.other).status_code == 404
    held = world.http.post(f"{base}/take-control", headers=world.owner)
    assert held.json()["held"] is True
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["held"] is True
    back = world.http.post(f"{base}/hand-back", json={"note": "Done."}, headers=world.owner)
    assert back.status_code == 200, back.text
    assert (back.json()["held"], back.json()["hand_request"]) == (False, None)
    assert resolved == ["Handed back"] and resumed[0][0] == "s-1" and resumed[0][1].endswith("Done.")
    monkeypatch.setattr(hand, "_held_for_request", lambda row: False)
    asked = world.http.post(f"{base}/hand-request", json={"reason": "Tick the check"}, headers=world.owner).json()
    stale = world.http.post(f"{base}/hand-back", json={"reopen": True, "requested_at": "x"}, headers=world.owner)
    assert (stale.status_code, stale.json()["detail"]) == (409, "hand_request_replaced")
    delivered = []

    async def deliver(request, session_id, text, user):
        delivered.append((session_id, text))
        return len(delivered) > 1

    monkeypatch.setattr(api, "_deliver", deliver)
    body = {"reopen": True, "requested_at": asked["hand_request"]["requested_at"]}
    refused = world.http.post(f"{base}/hand-back", json=body, headers=world.owner)
    assert (refused.status_code, refused.json()["detail"]) == (409, "reopen_not_delivered")
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["hand_request"] is not None
    again = world.http.post(f"{base}/hand-back", json=body, headers=world.owner)
    assert (again.status_code, again.json()["hand_request"]) == (200, None)
    assert delivered[-1] == ("s-1", hand.reopen_text())


def _screens_world(world, monkeypatch, request_session):
    from app.chat.types import Surface
    from src.computers import config, hand, logins, screens
    from src.repositories import chat_session_repo

    live = [
        {"index": 2, "agent_id": "a-b", "session_id": "s-b", "display": ":101"},
        {"index": 1, "agent_id": "a-a", "session_id": "s-a", "display": ":100"},
    ]
    guest_calls = []

    def guest(computer, cmd, timeout):
        guest_calls.append(cmd)
        return 0, json.dumps(live).encode(), b""

    monkeypatch.setattr(computers_api, "browser_enabled", lambda: True)
    monkeypatch.setattr(config, "browser_enabled", lambda: True)
    monkeypatch.setattr(computers_api, "_teach_state", lambda row: None)
    monkeypatch.setattr(hand, "computers_repo", lambda: world.repo)
    monkeypatch.setattr(hand, "write_audit", lambda **kw: None)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: world.agents)
    monkeypatch.setattr(logins, "extension_token", lambda computer_id: "tok")
    monkeypatch.setattr(screens, "_guest", guest)
    monkeypatch.setattr(world.client, "write_file", lambda *args: {}, raising=False)
    monkeypatch.setattr("src.computers.runner_client.runner_client", lambda: world.client)
    row = make(world, status="running")
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface("web"), agent_id="a-a", session_id=f"s-a-{uuid.uuid4().hex[:6]}"
    )
    world.session_id = session.id
    live[1]["session_id"] = session.id
    if request_session:
        row = request(world, row, session.id if request_session == "s-a" else request_session)
    world.live, world.guest_calls = live, guest_calls
    return row


def request(world, row, session_id):
    from src.computers import hand

    return world.repo.update(
        row["id"],
        hand_request_reason="Sign in",
        hand_request_session_id=session_id,
        hand_requested_at=hand.datetime.now(hand.UTC).isoformat(),
    )


def owner_browser_started(world):
    from src.computers import screens

    return any(screens.OWNER_BROWSER_SCRIPT in cmd for cmd in world.guest_calls)


def _capture_pending(row, monkeypatch):
    from app.coordination.memory import MemoryCoordinationBackend
    from src.computers import login_store

    bus = MemoryCoordinationBackend()
    monkeypatch.setattr(login_store, "_coordination", lambda: bus)
    return lambda: login_store._pending(row["id"])


def test_a_hand_request_hold_is_the_asking_agents_screen_and_its_sign_ins_are_captured(world, monkeypatch):
    from src.computers import teach
    from src.computers.errors import ComputerError

    row = _screens_world(world, monkeypatch, "s-a")
    monkeypatch.setattr("src.computers.hand._resolve", lambda *a, **k: None)
    monkeypatch.setattr("src.computers.hand._stop_recording", lambda *a, **k: None)
    capture_pending = _capture_pending(row, monkeypatch)
    base = f"/api/v1/computers/{row['id']}"
    held = world.http.post(f"{base}/take-control", headers=world.owner).json()
    assert held["held_screen"]["view_path"].startswith(f"/computers/{row['id']}/view/screen-1/")
    assert held["held_screen"]["agent_id"] == "a-a"
    assert not owner_browser_started(world)
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["held_profile"] == "agent-a-a"
    one = world.http.get(base, headers=world.owner).json()
    assert one["held_screen"]["display"] == ":100"
    assert one["hand_request"]["on_its_screen"] is True
    assert [screen["display"] for screen in one["screens"]] == [":101", ":100"]
    with pytest.raises(ComputerError) as refused:
        teach.start(world.repo.get(row["id"]), {"id": world.repo.get(row["id"])["held_by_user_id"]})
    assert (refused.value.status_code, refused.value.code) == (409, "teach_needs_own_screen")
    assert world.http.post(f"{base}/hand-back", json={}, headers=world.owner).status_code == 200
    assert capture_pending() is None
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["held_profile"] is None
    assert world.repo.get(row["id"])["held_profile"] is None


def test_a_manual_hold_keeps_the_owners_browser_even_when_a_request_opens_later(world, monkeypatch):
    row = _screens_world(world, monkeypatch, None)
    monkeypatch.setattr("src.computers.hand._resolve", lambda *a, **k: None)
    monkeypatch.setattr("src.computers.hand._stop_recording", lambda *a, **k: None)
    capture_pending = _capture_pending(row, monkeypatch)
    base = f"/api/v1/computers/{row['id']}"
    held = world.http.post(f"{base}/take-control", headers=world.owner).json()
    assert (held["held"], held["held_screen"]) == (True, None)
    assert owner_browser_started(world)
    request(world, world.repo.get(row["id"]), world.session_id)
    one = world.http.get(base, headers=world.owner).json()
    assert (one["held"], one["held_screen"]) == (True, None)
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["held_profile"] is None
    assert one["hand_request"]["on_its_screen"] is False
    assert world.http.post(f"{base}/hand-back", json={}, headers=world.owner).status_code == 200
    assert capture_pending()


def test_take_control_takes_the_screen_named_and_hand_back_wakes_the_agent_helped(world, monkeypatch):
    row = _screens_world(world, monkeypatch, "s-a")
    resolved, resumed = [], []
    monkeypatch.setattr("src.computers.hand._resolve", lambda row, word: resolved.append(word))
    monkeypatch.setattr("src.computers.hand._stop_recording", lambda *a, **k: None)
    monkeypatch.setattr(computers_api, "_session_of", lambda session_id, user: True)

    async def resume(request, session_id, text, user):
        resumed.append(session_id)

    monkeypatch.setattr(computers_api, "_resume", resume)
    base = f"/api/v1/computers/{row['id']}"
    taken = world.http.post(f"{base}/take-control", json={"display": ":101"}, headers=world.owner).json()
    assert taken["held_screen"]["agent_id"] == "a-b"
    assert world.http.post(f"{base}/hand-back", json={}, headers=world.owner).status_code == 200
    assert (resumed, resolved) == (["s-b"], [])
    assert world.repo.get(row["id"])["hand_requested_at"] is not None
    own = world.http.post(f"{base}/take-control", json={"display": ":99"}, headers=world.owner).json()
    assert (own["held"], own["held_screen"]) == (True, None)
    assert owner_browser_started(world)
    assert world.http.post(f"{base}/hand-back", json={}, headers=world.owner).status_code == 200
    assert (resumed, resolved) == (["s-b", world.session_id], ["Handed back"])
    assert world.repo.get(row["id"])["hand_requested_at"] is None


def test_a_hand_request_whose_agent_has_no_screen_falls_back_to_the_owners_screen(world, monkeypatch):
    row = _screens_world(world, monkeypatch, "s-a")
    world.live[:] = [item for item in world.live if item["agent_id"] != "a-a"]
    base = f"/api/v1/computers/{row['id']}"
    held = world.http.post(f"{base}/take-control", headers=world.owner).json()
    assert (held["held"], held["held_screen"]) == (True, None)
    assert owner_browser_started(world)
    assert world.http.get(f"{base}/hold", headers=world.owner).json()["held_profile"] is None
    world.live.append({"index": 3, "agent_id": "a-a", "session_id": world.session_id, "display": ":102"})
    assert world.http.get(base, headers=world.owner).json()["held_screen"] is None


def test_an_agent_starts_its_owners_computer_and_shows_its_source(world):
    base = "/api/v1/agents/mine/computer"
    before = world.http.get(base, headers=world.owner).json()
    assert (before["computer"], before["source"]) == (None, "owner_default")
    started = world.http.post(f"{base}/start", headers=world.owner)
    assert started.status_code == 200, started.text
    body = started.json()
    assert (body["computer"]["name"], body["computer"]["status"], body["source"]) == (
        "My computer",
        "running",
        "owner_default",
    )
    assert body["view_path"] == body["computer"]["view_path"]
    shown = world.http.get(base, headers=world.owner).json()
    assert (shown["computer"]["id"], shown["computer"]["ready"]) == (body["computer"]["id"], True)
    assert world.http.post(f"{base}/hibernate", headers=world.owner).json()["computer"]["status"] == "hibernated"
    assert world.http.get(base, headers=world.other).status_code == 404
    assert world.http.get("/api/v1/agents/theirs/computer", headers=world.owner).status_code == 404


def test_services_and_stop(world):
    row = make(world, status="running")
    world.client.exec_result = (0, b'{"Names":"web","Image":"nginx","Status":"Up","Ports":"80/tcp"}\n', b"")
    listed = world.http.get(f"/api/v1/computers/{row['id']}/services", headers=world.owner)
    assert listed.json() == [{"name": "web", "image": "nginx", "status": "Up", "ports": "80/tcp"}]
    stopped = world.http.post(f"/api/v1/computers/{row['id']}/services/web/stop", headers=world.owner)
    assert stopped.status_code == 204
    assert world.client.calls[-1][2] == ["docker", "stop", "web"]


def test_files_lists_a_directory(world, monkeypatch):
    row = make(world, status="running")
    entries = [{"name": "a.txt", "size": 3, "mtime": 1.5, "type": "file"}]
    monkeypatch.setattr(world.client, "list_files", lambda name, path: entries, raising=False)
    response = world.http.get(f"/api/v1/computers/{row['id']}/files", params={"path": "/work"}, headers=world.owner)
    assert response.json() == entries


def test_admin_list_reports_capacity(world):
    make(world, status="running")
    make(world, owner=OTHER, status="hibernated")
    refused = world.http.get("/api/admin/computers", headers=world.owner)
    assert refused.status_code == 403
    body = world.http.get("/api/admin/computers", headers=world.admin).json()
    assert body["capacity"] == {"running": 1, "max": world.cfg.max_running}
    assert {c["owner_email"] for c in body["computers"]} == {f"{OWNER}@test.com", f"{OTHER}@test.com"}


@pytest.fixture
def upstream(world, monkeypatch):
    seen: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    world.cfg = make_settings(runner_url=f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(service, "settings", lambda: world.cfg)
    yield seen
    server.shutdown()
    server.server_close()


def test_view_relay_adds_the_upstream_credentials_and_hides_the_browsers(world, upstream):
    row = make(world, status="running")
    response = world.http.get(
        f"/computers/{row['id']}/view/vnc.html?autoconnect=1",
        headers={**world.owner, "Cookie": "session=browser-cookie"},
    )
    assert response.status_code == 200 and response.json() == {"ok": True}
    sent = upstream[0]
    assert sent["path"] == f"/computers/{row['incus_name']}/proxy/6080/vnc.html?autoconnect=1"
    assert sent["headers"]["x-runner-token"] == "runner-secret"
    assert sent["headers"]["authorization"].startswith("Basic ")
    assert "Bearer" not in sent["headers"]["authorization"]
    assert "cookie" not in sent["headers"]


def test_view_relay_is_owner_only_and_needs_a_running_computer(world, upstream):
    row = make(world, status="running")
    assert world.http.get(f"/computers/{row['id']}/view/vnc.html", headers=world.other).status_code == 404
    stopped = make(world, status="hibernated")
    response = world.http.get(f"/computers/{stopped['id']}/view/vnc.html", headers=world.owner)
    assert (response.status_code, response.json()["detail"]) == (409, "computer_not_running")
    assert upstream == []


@pytest.mark.parametrize(
    "path", ["%2e%2e/%2e%2e/other/files", "a/%2e%2e/b", "a%2Fb", "a%3Fx=1", "a%5Cb", "%2E%2E", "%2e/x"]
)
def test_view_relay_refuses_paths_that_could_leave_the_proxy_prefix(world, upstream, path):
    row = make(world, status="running")
    response = world.http.get(f"/computers/{row['id']}/view/{path}", headers=world.owner)
    assert response.status_code == 400, path
    assert response.json()["detail"] == "bad_view_path"
    assert upstream == []


@pytest.mark.parametrize("path", ["vnc.html", "app/ui.js", "core/rfb.js"])
def test_view_relay_passes_ordinary_paths_unchanged(world, upstream, path):
    row = make(world, status="running")
    assert world.http.get(f"/computers/{row['id']}/view/{path}", headers=world.owner).status_code == 200
    assert upstream[0]["path"] == f"/computers/{row['incus_name']}/proxy/6080/{path}"


@pytest.mark.parametrize("path", ["agnes-screen.html", "screen-2/agnes-screen.html"])
def test_view_serves_its_own_screen_page_without_the_computer(world, upstream, path):
    row = make(world, status="running")
    response = world.http.get(f"/computers/{row['id']}/view/{path}?path=x", headers=world.owner)
    assert response.status_code == 200
    assert "import RFB from './core/rfb.js'" in response.text
    assert upstream == []
    assert world.http.get(f"/computers/{row['id']}/view/{path}", headers=world.other).status_code == 404


@pytest.mark.parametrize("path", ["a/../b", "a?x=1", "a\\b", "%2e%2e/x", "a#b", "a%00"])
def test_view_url_refuses_unsafe_paths(world, path):
    row = make(world, status="running")
    with pytest.raises(ComputerError) as caught:
        service.view_url(row, path)
    assert caught.value.code == "bad_view_path"


def test_view_relay_reports_a_missing_access_token_instead_of_a_500(world, upstream, monkeypatch):
    class EmptyVault(FakeVault):
        def get(self, name):
            return None

    monkeypatch.setattr(service, "system_secrets_repo", lambda: EmptyVault())
    row = make(world, status="running")
    response = world.http.get(f"/computers/{row['id']}/view/vnc.html", headers=world.owner)
    assert (response.status_code, response.json()["detail"]) == (503, "computer_credentials_unavailable")
    assert upstream == []


@pytest.fixture
def ws_upstream(world, monkeypatch):
    received: list[dict] = []

    def handler(connection):
        received.append(
            {"path": connection.request.path, "headers": {k.lower(): v for k, v in connection.request.headers.items()}}
        )
        for message in connection:
            connection.send(message)

    server = serve(handler, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    world.cfg = make_settings(runner_url=f"http://127.0.0.1:{server.socket.getsockname()[1]}")
    monkeypatch.setattr(service, "settings", lambda: world.cfg)
    yield received
    server.shutdown()


def _pat(world):
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=OWNER, email=f"{OWNER}@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=OWNER,
        name="pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return {"Authorization": f"Bearer {token}"}


def _refused(world, url, headers, code):
    with pytest.raises(WebSocketDisconnect) as caught:
        with world.http.websocket_connect(url, headers=headers) as ws:
            ws.receive_text()
    assert caught.value.code == code


def test_ws_relay_pumps_frames_both_ways_with_upstream_credentials(world, ws_upstream):
    row = make(world, status="running")
    headers = {**world.owner, "Cookie": "session=browser-cookie"}
    with world.http.websocket_connect(f"/computers/{row['id']}/view/websockify?token=x", headers=headers) as ws:
        ws.send_text("hello")
        assert ws.receive_text() == "hello"
        ws.send_bytes(b"\x01\x02")
        assert ws.receive_bytes() == b"\x01\x02"
    sent = ws_upstream[0]
    assert sent["path"] == f"/computers/{row['incus_name']}/proxy/6080/websockify?token=x"
    assert sent["headers"]["x-runner-token"] == "runner-secret"
    assert sent["headers"]["authorization"].startswith("Basic ")
    assert "cookie" not in sent["headers"]


def test_ws_refuses_a_pat(world, ws_upstream):
    row = make(world, status="running")
    _refused(world, f"/computers/{row['id']}/view/websockify", _pat(world), 4403)
    assert ws_upstream == []


def test_ws_refuses_a_foreign_origin(world, ws_upstream):
    row = make(world, status="running")
    _refused(world, f"/computers/{row['id']}/view/websockify", {**world.owner, "Origin": "https://evil.example"}, 4403)
    assert ws_upstream == []


def test_ws_refuses_another_persons_computer_and_a_stopped_one(world, ws_upstream):
    theirs = make(world, owner=OTHER, status="running")
    _refused(world, f"/computers/{theirs['id']}/view/websockify", world.owner, 4404)
    stopped = make(world, status="hibernated")
    _refused(world, f"/computers/{stopped['id']}/view/websockify", world.owner, 4404)
    assert ws_upstream == []


def test_ws_refuses_a_path_that_could_leave_the_prefix(world, ws_upstream):
    row = make(world, status="running")
    _refused(world, f"/computers/{row['id']}/view/%2e%2e/x", world.owner, 4400)
    assert ws_upstream == []


def test_a_failing_runner_gives_ready_null_and_the_rows_own_status(world, monkeypatch):
    row = make(world, status="running")

    def broken(name):
        raise ComputersRunnerUnavailable("down")

    monkeypatch.setattr(world.client, "status", broken)
    body = world.http.get(f"/api/v1/computers/{row['id']}", headers=world.owner).json()
    assert body["ready"] is None
    assert body["status"] == "running"


def test_asset_requests_touch_the_computer_at_most_once_a_minute(world, upstream, monkeypatch):
    row = make(world, status="running")
    touches = []
    monkeypatch.setattr(computers_view.service, "touch", lambda r: touches.append(r["id"]))
    now = [1000.0]
    monkeypatch.setattr(computers_view.time, "monotonic", lambda: now[0])
    computers_view._last_http_touch.clear()
    for offset in (0, 5, 30, 61, 70):
        now[0] = 1000.0 + offset
        assert world.http.get(f"/computers/{row['id']}/view/vnc.html", headers=world.owner).status_code == 200
    assert touches == [row["id"], row["id"]]


def test_the_screen_socket_keeps_the_computer_awake_while_it_runs(world, monkeypatch):
    row = make(world, status="running")
    touches = []

    async def relay_for_a_while(websocket, target, headers):
        await websocket.accept()
        deadline = time.monotonic() + 5
        while len(touches) < 3 and time.monotonic() < deadline:
            await asyncio.sleep(0)
        await websocket.close()

    monkeypatch.setattr(computers_view.service, "touch", lambda r: touches.append(r["id"]))
    monkeypatch.setattr(computers_view, "_ws_touch_seconds", lambda: 0.02)
    monkeypatch.setattr(computers_view.relay, "proxy_ws", relay_for_a_while)
    with (
        pytest.raises(WebSocketDisconnect),
        world.http.websocket_connect(f"/computers/{row['id']}/view/websockify", headers=world.owner) as ws,
    ):
        ws.receive_text()
    assert len(touches) >= 3


@pytest.mark.parametrize("idle_minutes,expected", [(60, 1800.0), (1, 60.0)])
def test_the_screen_touch_interval_is_half_the_idle_window_with_a_minute_floor(monkeypatch, idle_minutes, expected):
    monkeypatch.setattr(computers_view, "settings", lambda: make_settings(idle_stop_minutes=idle_minutes))
    assert computers_view._ws_touch_seconds() == expected


def test_login_token_reads_but_cannot_change_a_computer(world):
    import hashlib

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    row = make(world)
    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=OWNER, email=f"{OWNER}@test.com", token_id=token_id, typ="pat", extra_claims={"scope": "cli-login"}
    )
    access_token_repo().create(
        id=token_id,
        user_id=OWNER,
        name="login",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        surface="stack",
    )
    headers = {"Authorization": f"Bearer {token}"}
    listed = world.http.get("/api/v1/computers", headers=headers)
    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()] == [row["id"]]
    assert world.repo.get_default(OWNER) is None
    assert world.http.get(f"/api/v1/computers/{row['id']}", headers=headers).status_code == 200
    refused = world.http.post(f"/api/v1/computers/{row['id']}/start", headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "stack_surface_credential"


def test_the_token_password_login_saves_reads_a_computer(world):
    row = make(world)
    minted = world.http.post(
        "/auth/tokens",
        json={"name": "Agnes CLI (laptop)", "expires_in_days": 30, "surface": "stack"},
        headers=world.owner,
    )
    assert minted.status_code == 201, minted.text
    headers = {"Authorization": f"Bearer {minted.json()['token']}"}
    listed = world.http.get("/api/v1/computers", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [c["id"] for c in listed.json()] == [row["id"]]


@pytest.mark.parametrize("scope", [None, "mcp-headless", "cowork", "cowork-bundle"])
def test_a_stack_surface_token_issued_to_a_connector_cannot_read_a_computer(world, scope):
    import hashlib

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    row = make(world)
    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=OWNER,
        email=f"{OWNER}@test.com",
        token_id=token_id,
        typ="pat",
        extra_claims={"scope": scope} if scope else None,
    )
    access_token_repo().create(
        id=token_id,
        user_id=OWNER,
        name="Agnes Cowork Setup (auto-generated)",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        surface="stack",
    )
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("/api/v1/computers", f"/api/v1/computers/{row['id']}/files"):
        refused = world.http.get(path, headers=headers)
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["detail"]["code"] == "stack_surface_credential"


@pytest.mark.parametrize("kind", ["chat-sandbox", "mcp-oauth"])
def test_stack_surface_non_pat_credentials_cannot_read_a_computer(world, kind):
    import time

    import jwt

    from app.auth.jwt import ALGORITHM, create_access_token, get_signing_secret
    from src.repositories import oauth_clients_repo

    row = make(world)
    email = f"{OWNER}@test.com"
    if kind == "chat-sandbox":
        now = int(time.time())
        payload = {
            "sub": OWNER,
            "iat": now,
            "exp": now + 3600,
            "scope": "chat",
            "chat_session_id": "c1",
            "email": email,
        }
        token = jwt.encode(payload, get_signing_secret(), algorithm=ALGORITHM)
    else:
        token = create_access_token(OWNER, email, extra_claims={"scope": "mcp-oauth"})
        oauth_clients_repo().save_access_token(
            token=token,
            client_id="test-connector",
            scopes=[],
            expires_at=int(time.time()) + 3600,
            subject=OWNER,
        )
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("/api/v1/computers", f"/api/v1/computers/{row['id']}/files"):
        refused = world.http.get(path, headers=headers)
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"
