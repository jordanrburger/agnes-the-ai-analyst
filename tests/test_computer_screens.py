from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.coordination.memory import MemoryCoordinationBackend
from src.computers import login_store, logins, screens
from src.computers.errors import ComputerError
from tests.test_computers_service import FakeVault

ROOT = Path(__file__).resolve().parents[1]
COMPUTER = {"id": "c1", "allowed_origins": ["https://app.example.com"], "incus_name": "agnes-c-c1"}
SECRET = "session-cookie-value-9f3a"


class FakeComputers:
    def __init__(self, row):
        self.row = row

    def get(self, computer_id):
        return self.row if self.row["id"] == computer_id else None


@pytest.fixture
def store(monkeypatch):
    vault, bus, audit = FakeVault(), MemoryCoordinationBackend(), []
    monkeypatch.setattr(logins, "_vault", lambda: vault)
    monkeypatch.setattr(login_store, "_vault", lambda: vault)
    monkeypatch.setattr(login_store, "_coordination", lambda: bus)
    monkeypatch.setattr("src.repositories.computers_repo", lambda: FakeComputers(COMPUTER))
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: audit.append(kw))
    vault.values[logins.TOKEN_PREFIX + "c1"] = "tok"
    return vault, audit


def _sites():
    return [
        {
            "origin": "https://app.example.com",
            "cookies": [{"name": "sid", "value": SECRET, "domain": "app.example.com", "path": "/", "secure": True}],
            "local": {"jwt": "local-value-1"},
        },
        {"origin": "https://other.example.org", "cookies": [{"name": "x", "value": "y"}], "local": {}},
    ]


def test_a_capture_is_answered_and_accepted_only_by_the_profile_it_targets(store):
    nonce = login_store.request_capture("c1", "agent-a")
    assert login_store._pending("c1", "agent-a") == nonce
    assert login_store._pending("c1", "owner") is None and login_store._pending("c1", "agent-b") is None
    assert login_store._pending("c1", "bad profile") is None
    with pytest.raises(ComputerError) as refused:
        login_store.capture("c1", "tok", _sites(), nonce, "agent-b")
    assert refused.value.code == "capture_not_requested"
    assert login_store.capture("c1", "tok", _sites(), nonce, "agent-a")["sites"] == 1
    owner = login_store.request_capture("c1")
    assert login_store._pending("c1", "owner") == owner == login_store._pending("c1", "")
    assert login_store._pending("c1", "agent-a") is None


def test_store_round_trip_lists_sites_without_values_and_injects_only_allowed_sites(store):
    vault, audit = store
    with pytest.raises(ComputerError) as refused:
        login_store.capture("c1", "tok", _sites())
    assert refused.value.code == "capture_not_requested"
    first = login_store.request_capture("c1")
    with pytest.raises(ComputerError):
        login_store.capture("c1", "wrong", _sites(), first)
    assert login_store._pending("c1") == first
    second = login_store.request_capture("c1")
    with pytest.raises(ComputerError) as stale:
        login_store.capture("c1", "tok", _sites(), first)
    assert stale.value.code == "capture_not_requested"
    assert login_store.capture("c1", "tok", _sites(), second)["sites"] == 1
    assert login_store._pending("c1") is None

    listed = login_store.list_sites("c1")
    assert [(s["origin"], s["cookies"], s["local_items"]) for s in listed["sites"]] == [
        ("https://app.example.com", 1, 1)
    ]
    assert SECRET not in json.dumps(listed) and "local-value-1" not in json.dumps(listed)
    assert SECRET in vault.values[login_store.STORE_PREFIX + "c1"]
    assert all(SECRET not in json.dumps(row.get("params", {})) for row in audit)

    given = login_store.values("c1", "tok", "")
    assert [site["origin"] for site in given["sites"]] == ["https://app.example.com"]
    assert given["sites"][0]["cookies"][0]["value"] == SECRET
    assert login_store.values("c1", "tok", given["captured_at"])["unchanged"] is True
    assert [row["action"] for row in audit] == ["computer.login_store_capture", "computer.login_store_inject"]

    assert login_store.clear("c1") is True
    assert login_store.list_sites("c1")["sites"] == []


def test_store_is_capped(store):
    nonce = login_store.request_capture("c1")
    big = {"origin": "https://app.example.com", "cookies": [], "local": {}}
    big["local"] = {f"k{i}": "v" * login_store.MAX_LOCAL_VALUE_CHARS for i in range(login_store.MAX_LOCAL_PER_SITE)}
    assert login_store.capture("c1", "tok", [big], nonce)["dropped"] == 1
    assert login_store.list_sites("c1")["sites"] == []


@pytest.fixture
def guest(monkeypatch):
    spec = importlib.util.spec_from_file_location("computer_agent", ROOT / "app/computer/computer-agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stopped = []

    class Proc:
        def poll(self):
            return None

    manager = module.Screens()
    monkeypatch.setattr(manager, "_launch", lambda index: (f":{99 + index}", [Proc()]))
    monkeypatch.setattr(manager, "_stop", lambda procs, index: stopped.append(index))
    return module, manager, stopped


def test_each_agent_gets_its_own_display_and_releases_it(guest, monkeypatch):
    module, manager, stopped = guest
    one = manager.allocate("agent-a", "s1", 1, "a", "s1")
    two = manager.allocate("agent-b", "s2", 2, "b", "s2")
    again = manager.allocate("agent-a", "s3", 3, "a", "s3")
    assert (one["display"], two["display"], again["display"]) == (":100", ":101", ":100")
    assert one["port"] == 6081 and two["port"] == 6082
    assert [item["key"] for item in manager.listing()] == ["agent-a", "agent-b"]

    manager.release("agent-a", "s1")
    assert stopped == []
    manager.release("agent-a", "s3")
    assert stopped == [1]
    assert manager.allocate("agent-c", "s4", 4, "c", "s4")["display"] == ":100"

    monkeypatch.setattr(module.os.path, "exists", lambda path: path == "/proc/2")
    manager.reap()
    assert [item["key"] for item in manager.listing()] == ["agent-b"]


def test_view_paths_pick_the_agents_screen():
    assert screens.view_port_index("screen-3/vnc.html") == (3, "vnc.html")
    assert screens.view_port_index("vnc.html") == (None, "vnc.html")
    assert screens.profile_key("a/b c") == "agent-a_b_c" and screens.profile_key(None) == "default"


def test_the_reaper_drops_a_screen_whose_relay_died(guest, monkeypatch):
    module, manager, stopped = guest

    class Dead:
        def poll(self):
            return 1

    class Live:
        def poll(self):
            return None

    manager.allocate("agent-a", "s1", 1, "a", "s1")
    manager.items["agent-a"]["procs"] = [Live(), Live(), Live(), Dead()]
    monkeypatch.setattr(module.os.path, "exists", lambda path: True)
    manager.reap()
    assert manager.listing() == [] and stopped == [1]


class _Guest:
    def __init__(self, code):
        self.code = code
        self.calls = 0

    def exec(self, name, cmd, timeout=60):
        self.calls += 1
        return self.code, b"", b""


def test_a_computer_whose_agent_is_not_answering_yet_is_unknown_and_checked_again(monkeypatch):
    guest = _Guest(screens.AGENT_NOT_ANSWERING)
    monkeypatch.setattr(screens, "_browser_checks", {})
    monkeypatch.setattr("src.computers.config.browser_enabled", lambda: True)
    monkeypatch.setattr("src.computers.runner_client.runner_client", lambda: guest)
    computer = {**COMPUTER, "status": "running", "image": "agnes-computer/new"}
    assert screens.image_has_browser(computer) is None
    guest.code = 0
    assert screens.image_has_browser(computer) is True
    assert guest.calls == 2


@pytest.mark.parametrize(("code", "expected"), [(0, True), (1, False)])
def test_an_image_without_the_browser_is_reported_and_checked_once_per_image(monkeypatch, code, expected):
    guest = _Guest(code)
    monkeypatch.setattr(screens, "_browser_checks", {})
    monkeypatch.setattr("src.computers.config.browser_enabled", lambda: True)
    monkeypatch.setattr("src.computers.runner_client.runner_client", lambda: guest)
    computer = {**COMPUTER, "status": "running", "image": "agnes-computer/old"}
    assert screens.image_has_browser(computer) is expected
    assert screens.image_has_browser(computer) is expected
    assert guest.calls == 1
    assert screens.image_has_browser({**computer, "status": "hibernated"}) is None
    monkeypatch.setattr("src.computers.config.logins_enabled", lambda: True)
    assert screens.image_has_browser(computer) is expected
    assert guest.calls == 2
    screens.forget_browser_check("c1")
    assert screens.image_has_browser(computer) is expected
    assert guest.calls == 3
