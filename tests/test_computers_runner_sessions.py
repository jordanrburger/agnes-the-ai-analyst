from __future__ import annotations

import asyncio
import base64
import http.server
import json
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import InvalidHandshake
from websockets.sync.server import serve

from services.computers_runner import api, relay, sessions
from services.computers_runner.incus import IncusError
from tests.test_computers_runner_api import NAME, TOKEN, FakeIncus

H = {"X-Runner-Token": TOKEN}


class FakeExec:
    def __init__(self, chunks=()):
        self.operation = "/1.0/operations/abc"
        self.queue = asyncio.Queue()
        self.closed = False
        for chunk in chunks:
            self.queue.put_nowait(chunk)
        self.queue.put_nowait(None)

    async def output(self):
        while True:
            item = await self.queue.get()
            if item is None:
                return
            yield item

    async def close_stdin(self):
        return None

    async def aclose(self):
        self.closed = True


class GuestSession:
    def __init__(self, pid):
        self.pid = pid
        self.out = bytearray()
        self.err = bytearray()
        self.exit = None
        self.stopped = False
        self.stdin = []


class SessionFake(FakeIncus):
    def __init__(self):
        super().__init__()
        self.instances[NAME] = {"status": "Running", "config": {}}
        self.runs = []
        self.run_kw = []
        self.execs = []
        self.launches = []
        self.follows = []
        self.guest = {}
        self.next_pid = 4242
        self.tree_times_out = False
        self.pulls = []
        self.pushes = []
        self.files = {}
        self.dirs = {"/home/agent"}
        self.realpaths = {}
        self.mkdir_code = 0
        self.agent_down = False
        self.firstboot_active = True
        self.guest_uid = 1001

    def _rows(self, only):
        rows = []
        for sid, item in sorted(self.guest.items()):
            if only is not None and sid != only:
                continue
            state = "exited" if item.exit is not None else "stopped" if item.stopped else "running"
            rows.append(
                {
                    "session_id": sid,
                    "state": state,
                    "pid": item.pid,
                    "exit_code": item.exit,
                    "out": len(item.out),
                    "err": len(item.err),
                }
            )
        return rows

    def _launch(self, cmd, kw):
        sid, cwd, agent_path = cmd[5], cmd[8], cmd[9]
        if self.mkdir_code:
            return sessions.LAUNCH_CWD_FAILED, b"", b""
        existing = self.guest.get(sid)
        if existing is not None and existing.exit is None:
            return sessions.LAUNCH_EXISTS, b"", b""
        self.guest[sid] = GuestSession(self.next_pid)
        self.launches.append(
            {"sid": sid, "cwd": cwd, "uid": cmd[6], "gid": cmd[7], "path": agent_path, "cmd": cmd[10:], **kw}
        )
        return 0, f"{self.next_pid}\n".encode(), b""

    def _kill(self, signum, pid):
        for item in self.guest.values():
            if item.pid == pid and item.exit is None:
                if signum == 19:
                    item.stopped = True
                elif signum == 18:
                    item.stopped = False
                elif signum == 9 or not item.stopped:
                    item.exit = 128 + signum
                return 0, b"", b""
        return 1, b"", b"no such process"

    async def run(self, name, cmd, **kw):
        self.runs.append(cmd)
        self.run_kw.append(kw)
        if cmd[:3] == [sessions.SH, "-c", sessions.LAUNCH_SCRIPT]:
            return self._launch(cmd, kw)
        if cmd[:3] == [sessions.PYTHON, "-c", sessions.STATE_SCRIPT]:
            return (
                0,
                json.dumps(self._rows(cmd[5] if len(cmd) > 5 else None)).encode(),
                b"",
            )
        if cmd[:1] == [sessions.TIMEOUT] and cmd[-1].endswith("/in"):
            item = self.guest.get(cmd[-1].split("/")[-2])
            if item is None or item.exit is not None:
                return 124, b"", b""
            item.stdin.append(kw["stdin"])
            return 0, b"", b""
        if cmd[0] == sessions.KILL:
            return self._kill(int(cmd[1].lstrip("-")), int(cmd[2]))
        if cmd[:3] == [sessions.PYTHON, "-c", sessions.TREE_SIGNAL_SCRIPT]:
            if self.tree_times_out:
                return sessions.TREE_SIGNAL_TIMEOUT, b"", b""
            return self._kill({"stop": 19, "cont": 18, "kill": 9}[cmd[3]], int(cmd[4]))
        if cmd[0] == sessions.SETPRIV and cmd[cmd.index("--") + 1] == "mkdir":
            return self.mkdir_code, b"", b""
        if cmd[:2] == [sessions.SH, "-c"] and self.agent_down:
            raise InvalidHandshake("server rejected WebSocket connection: HTTP 500")
        if cmd[:2] == [sessions.SH, "-c"]:
            if self.firstboot_active is False:
                return 3, b"", b""
            return 0, f"{self.guest_uid}\n1002\n".encode(), b""
        if cmd[:2] == ["realpath", "-m"]:
            return 0, self.realpaths.get(cmd[2], cmd[2]).encode() + b"\n", b""
        if cmd[0] == "python3":
            rows = [{"name": "a.txt", "size": 3, "mtime": 1.0, "type": "file"}]
            return 0, json.dumps(rows).encode(), b""
        return 0, b"", b""

    async def exec(self, name, cmd, **kw):
        self.execs.append((cmd, kw))
        if cmd[:3] == [sessions.PYTHON, "-c", sessions.FOLLOW_SCRIPT]:
            item = self.guest[cmd[3].rsplit("/", 1)[-1]]
            out, err = int(cmd[4]), int(cmd[5])
            self.follows.append((out, err))
            chunks = [
                ("stdout", bytes(item.out[out:])),
                ("stderr", bytes(item.err[err:])),
            ]
            return FakeExec([chunk for chunk in chunks if chunk[1]])
        raise AssertionError(f"unexpected exec {cmd}")

    async def file_pull(self, name, path):
        self.pulls.append(path)
        if path in self.dirs:
            return b'["a.txt"]', {"type": "directory"}
        if path not in self.files:
            raise IncusError(404, "not found")
        return self.files[path], {"type": "file"}

    async def file_push(self, name, path, data, uid, gid, mode):
        self.pushes.append((path, data, uid, gid, mode))
        self.files[path] = data


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("APPS_RUNNER_TOKEN", TOKEN)
    inc = SessionFake()
    monkeypatch.setattr(api.app.state, "incus", inc, raising=False)
    monkeypatch.setattr(api.app.state, "sessions", None, raising=False)
    return inc


@pytest.fixture
def client(fake):
    with TestClient(api.app) as c:
        yield c


def frames(response):
    return [
        (row["stream"], base64.b64decode(row["data"]), row["offset"])
        for row in (json.loads(line) for line in response.text.splitlines())
    ]


def up(client, sid="s1", **body):
    payload = {"cmd": ["echo", "hi"], **body}
    return client.post(f"/computers/{NAME}/sessions/{sid}/up", json=payload, headers=H)


def status(client, sid="s1"):
    return client.get(f"/computers/{NAME}/sessions/{sid}/status", headers=H)


def stdin(client, data, sid="s1"):
    body = {"data": base64.b64encode(data).decode()}
    return client.post(f"/computers/{NAME}/sessions/{sid}/stdin", json=body, headers=H)


def signal(client, name, sid="s1"):
    return client.post(f"/computers/{NAME}/sessions/{sid}/signal", json={"signal": name}, headers=H)


def test_a_session_is_launched_detached_and_streams_from_offsets(client, fake):
    r = up(client, env={"A": "b", "PATH": "/opt/agnes-runner/.venv/bin:/usr/bin"})
    assert r.status_code == 200, r.text
    assert r.json() == {"pid": 4242, "state": "running"}
    launch = fake.launches[0]
    assert launch == {
        "sid": "s1",
        "cwd": "/work/s1",
        "uid": "1001",
        "gid": "1002",
        "path": "/opt/agnes-runner/.venv/bin:/usr/bin",
        "cmd": ["echo", "hi"],
        "env": {"A": "b", "PATH": sessions.SYSTEM_PATH},
        "timeout": sessions.LAUNCH_TIMEOUT_SECONDS,
    }
    item = fake.guest["s1"]
    item.out += b"one\ntwo\n"
    item.err += b"warn\n"
    replayed = client.get(f"/computers/{NAME}/sessions/s1/stream?replay=1", headers=H)
    assert replayed.headers["content-type"].startswith("application/x-ndjson")
    assert frames(replayed) == [("stdout", b"one\ntwo\n", 0), ("stderr", b"warn\n", 0)]
    resumed = client.get(f"/computers/{NAME}/sessions/s1/stream?out=4&err=5", headers=H)
    assert frames(resumed) == [("stdout", b"two\n", 4)]
    assert frames(client.get(f"/computers/{NAME}/sessions/s1/stream", headers=H)) == []
    assert fake.follows[-1] == (8, 5)
    assert status(client).json() == {"state": "running", "exit_code": None, "pid": 4242}
    assert client.get(f"/computers/{NAME}/sessions", headers=H).json() == ["s1"]
    item.exit = 0
    assert status(client).json() == {"state": "exited", "exit_code": 0, "pid": 4242}
    assert client.get(f"/computers/{NAME}/sessions", headers=H).json() == []


def test_a_session_outlives_the_sidecar(client, fake):
    assert up(client).status_code == 200
    api.app.state.sessions = None
    assert status(client).json()["state"] == "running"
    assert stdin(client, b"ping\n").status_code == 200
    assert fake.guest["s1"].stdin == [b"ping\n"]
    fake.guest["s1"].out += b"pong\n"
    assert frames(client.get(f"/computers/{NAME}/sessions/s1/stream?out=0&err=0", headers=H)) == [
        ("stdout", b"pong\n", 0)
    ]


def test_stdin_reaches_the_session_and_one_live_session_per_id(client, fake):
    assert up(client).status_code == 200
    assert stdin(client, b"ping\n").json() == {"status": "ok", "bytes": 5}
    assert fake.guest["s1"].stdin == [b"ping\n"]
    again = up(client)
    assert again.status_code == 409 and again.json()["detail"] == "session_exists"
    assert client.post(f"/computers/{NAME}/sessions/s1/stdin", json={"data": "!!"}, headers=H).status_code == 400
    fake.guest["s1"].exit = 0
    gone = stdin(client, b"late\n")
    assert gone.status_code == 409 and gone.json()["detail"] == "session_exited"
    assert up(client).status_code == 200


def test_signals_reach_the_guest_process_and_a_kill_reports_minus_one(client, fake):
    up(client)
    assert signal(client, "KILL").status_code == 200
    assert [sessions.PYTHON, "-c", sessions.TREE_SIGNAL_SCRIPT, "kill", "4242", "s1"] in fake.runs
    assert status(client).json() == {"state": "exited", "exit_code": -1, "pid": 4242}
    assert signal(client, "HUP").status_code == 422
    assert signal(client, "TERM").status_code == 409


def test_a_tree_that_does_not_settle_is_a_timeout_not_an_exit(client, fake):
    up(client)
    fake.tree_times_out = True
    for name in ("STOP", "KILL"):
        response = signal(client, name)
        assert (response.status_code, response.json()["detail"]) == (504, "signal_timeout")
    assert status(client).json()["state"] == "running"


def test_unknown_session_and_bad_cwd(client, fake):
    assert status(client, "nope").status_code == 404
    assert up(client, cwd="/etc").status_code == 400
    assert fake.launches == []


def test_sessions_of_a_stopped_computer_are_gone(client, fake):
    up(client)
    fake.instances[NAME] = {"status": "Stopped", "config": {}}
    assert status(client).status_code == 404
    assert client.get(f"/computers/{NAME}/sessions", headers=H).json() == []


def test_stopped_session_is_not_busy_until_continued(client, fake):
    up(client)

    def listed():
        return client.get(f"/computers/{NAME}/sessions", headers=H).json()

    def count():
        return client.get(f"/computers/{NAME}/status", headers=H).json()["sessions"]

    assert listed() == ["s1"] and count() == 1 and status(client).json()["state"] == "running"
    assert signal(client, "STOP").status_code == 200
    assert [sessions.PYTHON, "-c", sessions.TREE_SIGNAL_SCRIPT, "stop", "4242", "s1"] in fake.runs
    assert listed() == [] and count() == 0 and status(client).json()["state"] == "stopped"
    held = client.get(f"/computers/{NAME}/sessions", params={"include_stopped": "true"}, headers=H).json()
    assert held == ["s1"], "the cleanup sweep still sees a stopped runner that holds memory"
    assert signal(client, "CONT").status_code == 200
    assert [sessions.PYTHON, "-c", sessions.TREE_SIGNAL_SCRIPT, "cont", "4242", "s1"] in fake.runs
    assert listed() == ["s1"] and count() == 1 and status(client).json()["state"] == "running"


@pytest.mark.parametrize(
    "path",
    [
        "/work/../etc/passwd",
        "/etc/passwd",
        "/home/agent/../../root",
        "work/x",
        "//work/x",
    ],
)
def test_files_refuse_traversal(client, fake, path):
    r = client.get(f"/computers/{NAME}/files", params={"path": path}, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "path_refused"
    body = {"path": path, "data": base64.b64encode(b"x").decode()}
    assert client.post(f"/computers/{NAME}/files", json=body, headers=H).status_code == 400
    assert fake.pulls == [] and fake.pushes == [] and fake.runs == []


def test_files_refuse_a_symlink_that_leaves_the_root(client, fake):
    fake.realpaths["/work/link/secret"] = "/etc/secret"
    r = client.get(f"/computers/{NAME}/files", params={"path": "/work/link/secret"}, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "path_refused"
    assert fake.pulls == []


def test_files_round_trip_and_listing(client, fake):
    data = base64.b64encode(b"hello").decode()
    r = client.post(
        f"/computers/{NAME}/files",
        json={"path": "/work/s1/a.txt", "data": data},
        headers=H,
    )
    assert r.status_code == 200, r.text
    assert fake.pushes == [("/work/s1/a.txt", b"hello", 1001, 1002, "0644")]
    assert sessions.as_agent(1001, 1002, ["mkdir", "-p", "/work/s1"]) in fake.runs
    got = client.get(f"/computers/{NAME}/files", params={"path": "/work/s1/a.txt"}, headers=H)
    assert got.content == b"hello" and got.headers["content-type"] == "application/octet-stream"
    listing = client.get(f"/computers/{NAME}/files", params={"path": "/home/agent"}, headers=H)
    assert listing.json() == [{"name": "a.txt", "size": 3, "mtime": 1.0, "type": "file"}]
    missing = client.get(f"/computers/{NAME}/files", params={"path": "/work/none"}, headers=H)
    assert missing.status_code == 404
    for mode in ("rwx", "05755", "0644\n"):
        bad = client.post(
            f"/computers/{NAME}/files",
            json={"path": "/work/x", "data": data, "mode": mode},
            headers=H,
        )
        assert bad.status_code == 400


def test_created_directories_are_made_as_the_agent_and_failure_is_an_error(client, fake):
    assert up(client, cwd="/work/s1/deep/er").status_code == 200
    assert fake.launches[0]["cwd"] == "/work/s1/deep/er"
    data = base64.b64encode(b"x").decode()
    written = client.post(
        f"/computers/{NAME}/files",
        json={"path": "/home/agent/a/b/c.txt", "data": data},
        headers=H,
    )
    assert written.status_code == 200
    index = fake.runs.index(sessions.as_agent(1001, 1002, ["mkdir", "-p", "/home/agent/a/b"]))
    assert fake.run_kw[index] == {"env": sessions.AGENT_ENV}
    fake.mkdir_code = 1
    failed = up(client, sid="s9")
    assert failed.status_code == 500 and failed.json()["detail"] == "cwd_failed"
    pushes = len(fake.pushes)
    failed = client.post(f"/computers/{NAME}/files", json={"path": "/work/q/f", "data": data}, headers=H)
    assert failed.status_code == 500 and failed.json()["detail"] == "path_failed"
    assert len(fake.pushes) == pushes


def test_new_routes_need_the_runner_token(client):
    assert client.get(f"/computers/{NAME}/sessions").status_code == 401
    assert client.get(f"/computers/{NAME}/files", params={"path": "/work/x"}).status_code == 401
    assert client.get(f"/computers/{NAME}/proxy/6080/vnc.html").status_code == 401
    with (
        pytest.raises(WebSocketDisconnect) as info,
        client.websocket_connect(f"/computers/{NAME}/proxy/6080/websockify"),
    ):
        pass
    assert info.value.code == 1008


def test_proxy_port_allowlist_and_missing_address(client, fake):
    assert client.get(f"/computers/{NAME}/proxy/22/", headers=H).status_code == 403
    assert client.get(f"/computers/{NAME}/proxy/6080/vnc.html", headers=H).status_code == 503
    fake.instances[NAME] = {"status": "Stopped", "config": {}}
    assert client.get(f"/computers/{NAME}/proxy/6080/", headers=H).status_code == 503
    with (
        pytest.raises(WebSocketDisconnect) as info,
        client.websocket_connect(f"/computers/{NAME}/proxy/22/x", headers=H),
    ):
        pass
    assert info.value.code == 1008


class Upstream(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen = {key.lower(): value for key, value in self.headers.items()}
        body = json.dumps({"path": self.path, "auth": self.headers.get("Authorization"), "headers": seen}).encode()
        self.send_response(200)
        self.send_header("Set-Cookie", "a=1")
        self.send_header("Set-Cookie", "b=2")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Upstream", "yes")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(201)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def echo(connection):
    for message in connection:
        connection.send(message)


@pytest.fixture
def upstream(fake, monkeypatch):
    http_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    ws_server = serve(echo, "127.0.0.1", 0, subprotocols=["binary"])
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    threading.Thread(target=ws_server.serve_forever, daemon=True).start()
    fake.instances[NAME] = {
        "status": "Running",
        "config": {},
        "state": {
            "network": {"enp5s0": {"addresses": [{"family": "inet", "scope": "global", "address": "127.0.0.1"}]}}
        },
    }
    ports = (http_server.server_address[1], ws_server.socket.getsockname()[1])
    monkeypatch.setattr(relay, "ALLOWED_PORTS", frozenset(ports))
    yield ports
    http_server.shutdown()
    http_server.server_close()
    ws_server.shutdown()


def test_http_relay_forwards_path_query_headers_and_body(client, upstream):
    port = upstream[0]
    r = client.get(
        f"/computers/{NAME}/proxy/{port}/vnc.html?autoconnect=1", headers={**H, "Authorization": "Basic YTpi"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["path"] == "/vnc.html?autoconnect=1" and body["auth"] == "Basic YTpi"
    assert "x-runner-token" not in body["headers"]
    encoded = client.get(f"/computers/{NAME}/proxy/{port}/a%2Fb%3Fc?x=%2F", headers=H)
    assert encoded.json()["path"] == "/a%2Fb%3Fc?x=%2F"
    assert r.headers["x-upstream"] == "yes"
    posted = client.post(f"/computers/{NAME}/proxy/{port}/x", content=b"payload", headers=H)
    assert posted.status_code == 201 and posted.content == b"payload"


def test_http_relay_reports_an_unreachable_upstream(client, upstream, monkeypatch):
    monkeypatch.setattr(relay, "ALLOWED_PORTS", frozenset({1}))
    assert client.get(f"/computers/{NAME}/proxy/1/", headers=H).status_code == 503


def test_ws_relay_pumps_both_ways_and_keeps_the_subprotocol(client, upstream):
    port = upstream[1]
    with client.websocket_connect(
        f"/computers/{NAME}/proxy/{port}/websockify", headers=H, subprotocols=["binary"]
    ) as ws:
        ws.send_bytes(b"\x01\x02")
        assert ws.receive_bytes() == b"\x01\x02"
        ws.send_text("hello")
        assert ws.receive_text() == "hello"


def test_session_up_on_booting_computer_is_503(client, fake):
    fake.agent_down = True
    r = up(client)
    assert r.status_code == 503 and r.json()["detail"] == "computer_not_ready"
    data = base64.b64encode(b"x").decode()
    written = client.post(f"/computers/{NAME}/files", json={"path": "/work/a", "data": data}, headers=H)
    assert written.status_code == 503 and written.json()["detail"] == "computer_not_ready"
    read = client.get(f"/computers/{NAME}/files", params={"path": "/work/a"}, headers=H)
    assert read.status_code == 503
    assert fake.launches == [] and fake.pushes == []
    fake.agent_down = False
    assert up(client).status_code == 200


def test_proxy_connect_refused_is_503(client, upstream, monkeypatch):
    monkeypatch.setattr(relay, "ALLOWED_PORTS", frozenset({1}))
    r = client.get(f"/computers/{NAME}/proxy/1/", headers=H)
    assert r.status_code == 503 and r.json()["detail"] == "computer_not_ready"


def test_readiness_waits_for_the_configured_uid_and_firstboot(fake):
    fake.instances[NAME] = {"status": "Running", "config": {"user.agnes.uid": "999"}}
    registry = sessions.SessionRegistry()

    async def scenario():
        fake.guest_uid = 1000
        assert await sessions.ready(fake, NAME) is False
        with pytest.raises(sessions.ComputerNotReady):
            await registry.agent_ids(fake, NAME)
        assert registry._ids == {}
        fake.guest_uid = 999
        fake.firstboot_active = False
        assert await sessions.ready(fake, NAME) is False
        fake.firstboot_active = True
        assert await sessions.ready(fake, NAME) is True
        assert await registry.agent_ids(fake, NAME) == (999, 1002)
        assert registry._ids == {NAME: (999, 1002)}

    asyncio.run(scenario())


def test_relay_drops_set_cookie_from_the_guest(client, upstream):
    r = client.get(f"/computers/{NAME}/proxy/{upstream[0]}/vnc.html", headers=H)
    assert r.status_code == 200 and "set-cookie" not in r.headers
