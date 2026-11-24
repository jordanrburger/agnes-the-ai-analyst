from __future__ import annotations

import asyncio

import pytest

from app.chat import computer_provider as module
from app.chat.computer_provider import ComputerSandboxProvider
from src.computers.errors import ComputerError
from src.computers.runner_client import ComputersRunnerError, ComputersRunnerUnavailable

COMPUTER = {"id": "c1", "incus_name": "agnes-c-1", "status": "running", "owner_user_id": "u1"}


class FakeClient:
    def __init__(self, up_errors=0, status=None):
        self.calls = []
        self.up_errors = up_errors
        self.status = status or {"state": "running", "exit_code": None, "pid": 7}
        self.frames = [("stdout", b'{"type":"runner_ready"}\n')]

    def session_up(self, name, session_id, cmd, env=None, cwd=None):
        self.calls.append(("up", name, session_id, cmd, env, cwd))
        if self.up_errors:
            self.up_errors -= 1
            raise ComputersRunnerError(503, "computer_not_ready")
        return {"pid": 7, "operation": "o", "state": "running"}

    def write_file(self, name, path, data, mode="0644"):
        self.calls.append(("write_file", name, path, data))
        return {}

    def read_file(self, name, path):
        self.calls.append(("read_file", name, path))
        return b"guest"

    def list_files(self, name, path):
        self.calls.append(("list_files", name, path))
        return []

    def exec(self, name, cmd, timeout=60):
        self.calls.append(("exec", name, cmd))
        return 0, b"", b""

    def session_signal(self, name, session_id, signal):
        self.calls.append(("signal", name, session_id, signal))
        return {}

    def session_status(self, name, session_id):
        self.calls.append(("status", name, session_id))
        return self.status

    async def session_stdin_async(self, name, session_id, data):
        self.calls.append(("stdin", name, session_id, data))
        return {}

    async def session_stream(self, name, session_id, replay=False, out=None, err=None):
        self.calls.append(("stream", name, session_id, replay))
        for stream, payload in self.frames:
            yield stream, payload, None
        await asyncio.sleep(3600)


@pytest.fixture
def wired(monkeypatch, tmp_path):
    touched = []
    monkeypatch.setattr(module.computers_service, "touch", lambda computer: touched.append(computer["id"]))
    monkeypatch.setattr(module.computers_service, "start", lambda computer: {**computer, "status": "running"})

    class Repo:
        def get(self, computer_id):
            return COMPUTER if computer_id == "c1" else None

    class Users:
        def get_by_id(self, user_id):
            return {"id": user_id, "email": "u@x"}

    monkeypatch.setattr(module, "computers_repo", lambda: Repo())
    monkeypatch.setattr(module, "users_repo", lambda: Users())
    monkeypatch.setattr(module, "user_root_dir", lambda email: tmp_path)
    client = FakeClient()
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    provider = ComputerSandboxProvider(client, tmp_path, sleep=fake_sleep)
    return provider, client, touched, sleeps, tmp_path


async def _spawn(provider, workdir):
    return await provider.spawn(
        workdir=workdir,
        env={"AGNES_SESSION_ID": "s1", "X": "1"},
        argv=["python3", "/work/runner.py", "--session-id", "s1"],
        computer=COMPUTER,
    )


def test_spawn_execs_runner_inside_the_computer(wired):
    provider, client, touched, _, tmp = wired

    async def run():
        handle = await _spawn(provider, tmp)
        line = await asyncio.wait_for(handle.stdout.readline(), 2)
        await handle._detach()
        return handle, line

    handle, line = asyncio.run(run())
    up = next(c for c in client.calls if c[0] == "up")
    clear = ("exec", "agnes-c-1", ["rm", "-rf", "--", "/work/s1/tmp"])
    assert client.calls.index(clear) < client.calls.index(up)
    assert up[1:3] == ("agnes-c-1", "s1")
    assert up[3] == [
        "/bin/sh",
        "-c",
        'cd "$0" && exec "$@"',
        str(tmp),
        "python3",
        str(tmp / "runner.py"),
        "--session-id",
        "s1",
    ]
    assert up[4]["HOME"] == "/home/agent"
    assert up[4]["PATH"].startswith("/opt/agnes-runner/.venv/bin")
    assert up[4]["X"] == "1"
    assert up[5] is None
    assert (tmp / "runner.py").exists()
    assert handle.sandbox_id == "computer:c1:s1"
    assert handle.pid == 7
    assert touched == ["c1"]
    assert b"runner_ready" in line
    assert ("stream", "agnes-c-1", "s1", True) in client.calls


def test_stdin_ships_one_call_per_drain(wired):
    provider, client, _, _, tmp = wired

    async def run():
        handle = await _spawn(provider, tmp)
        handle.stdin.write(b"a\n")
        handle.stdin.write("b\n")
        await handle.stdin.drain()
        await handle._detach()

    asyncio.run(run())
    assert ("stdin", "agnes-c-1", "s1", b"a\nb\n") in client.calls


def test_spawn_retries_while_the_computer_is_not_ready(wired):
    provider, client, _, sleeps, tmp = wired
    client.up_errors = 3

    async def run():
        handle = await _spawn(provider, tmp)
        await handle._detach()

    asyncio.run(run())
    assert sleeps == [2.0, 4.0, 8.0]
    assert len([c for c in client.calls if c[0] == "up"]) == 4


def test_spawn_gives_up_after_the_budget(wired):
    provider, client, _, sleeps, tmp = wired
    client.up_errors = 100
    with pytest.raises(ComputerError) as caught:
        asyncio.run(_spawn(provider, tmp))
    assert caught.value.code == "computer_not_ready"
    assert caught.value.status_code == 503
    assert sum(sleeps) <= 120
    assert sleeps[:4] == [2.0, 4.0, 8.0, 15.0]


def test_other_runner_errors_are_not_retried(wired):
    provider, client, _, sleeps, tmp = wired

    def boom(*a, **k):
        raise ComputersRunnerError(500, "incus_error")

    client.session_up = boom
    with pytest.raises(ComputerError) as caught:
        asyncio.run(_spawn(provider, tmp))
    assert caught.value.code == "computers_runner_error"
    assert sleeps == []


def test_a_runner_left_running_by_a_restart_is_ended_and_the_session_started_again(wired):
    provider, client, _, _, tmp = wired
    exists = {"left": 1}
    real_up = client.session_up

    def up(name, session_id, cmd, env=None, cwd=None):
        if exists["left"]:
            exists["left"] -= 1
            raise ComputersRunnerError(409, "session_exists")
        return real_up(name, session_id, cmd, env, cwd)

    client.session_up = up
    client.status = {"state": "exited", "exit_code": -9, "pid": None}
    handle = asyncio.run(_spawn(provider, tmp))
    assert handle is not None
    signals = [call for call in client.calls if call[0] == "signal"]
    assert signals == [("signal", "agnes-c-1", signals[0][2], "KILL")]


def test_a_stopped_computer_is_started_first(wired, monkeypatch):
    provider, _, _, _, tmp = wired
    started = []
    monkeypatch.setattr(
        module.computers_service,
        "start",
        lambda computer: started.append(computer["id"]) or {**computer, "status": "running"},
    )

    async def run():
        handle = await provider.spawn(
            workdir=tmp,
            env={"AGNES_SESSION_ID": "s1"},
            argv=["python3", "/work/runner.py"],
            computer={**COMPUTER, "status": "hibernated"},
        )
        await handle._detach()

    asyncio.run(run())
    assert started == ["c1"]


@pytest.mark.parametrize(
    "action,signals",
    [("pause", ["STOP"]), ("resume", ["STOP", "CONT"]), ("destroy", ["STOP", "KILL"])],
)
def test_session_control_signals_the_guest_process(wired, action, signals):
    provider, client, *_ = wired
    tmp = wired[4]

    async def run():
        handle = await _spawn(provider, tmp)
        await provider.pause(handle)
        assert await handle.wait() == 0
        if action == "resume":
            resumed = await provider.resume(sandbox_id=handle.sandbox_id, runner_pid=7, env={})
            await asyncio.wait_for(resumed.stdout.readline(), 2)
            await resumed._detach()
        if action == "destroy":
            await provider.destroy(sandbox_id=handle.sandbox_id)

    asyncio.run(run())
    assert [c[3] for c in client.calls if c[0] == "signal"] == signals
    assert (("stream", "agnes-c-1", "s1", False) in client.calls) is (action == "resume")


@pytest.mark.parametrize(
    "row_status,session,raises",
    [
        ("running", {"state": "exited", "exit_code": 0}, True),
        ("running", ComputersRunnerError(404, "session_not_found"), True),
        ("hibernated", {"state": "running"}, True),
        ("running", {"state": "stopped"}, False),
    ],
)
def test_resume_respawns_unless_the_paused_session_still_exists(wired, monkeypatch, row_status, session, raises):
    provider, client, *_ = wired

    class Repo:
        def get(self, computer_id):
            return {**COMPUTER, "status": row_status}

    monkeypatch.setattr(module, "computers_repo", lambda: Repo())

    def status(name, session_id):
        if isinstance(session, Exception):
            raise session
        return session

    client.session_status = status

    async def run():
        resumed = await provider.resume(sandbox_id="computer:c1:s1", runner_pid=7, env={})
        await resumed._detach()

    if raises:
        with pytest.raises(RuntimeError):
            asyncio.run(run())
        assert not [c for c in client.calls if c[0] == "signal"]
    else:
        asyncio.run(run())
        assert [c[3] for c in client.calls if c[0] == "signal"] == ["CONT"]


def test_destroy_never_raises(wired):
    provider, client, *_ = wired
    asyncio.run(provider.destroy(sandbox_id="computer:gone:s1"))
    assert client.calls == []


@pytest.mark.parametrize(
    "state,expected",
    [({"state": "exited"}, True), ({"state": "running"}, False), ({"state": "stopped"}, False)],
)
def test_verify_terminated_reads_session_status(wired, state, expected):
    provider, client, *_ = wired
    client.status = state
    assert asyncio.run(provider.verify_terminated(sandbox_id="computer:c1:s1")) is expected


def test_wait_returns_the_exit_code_when_the_stream_ends(wired):
    provider, client, _, _, tmp = wired
    client.status = {"state": "exited", "exit_code": 3, "pid": 7}

    async def frames(name, session_id, replay=False, out=None, err=None):
        yield ("stdout", b"x\n", 0)

    client.session_stream = frames

    async def run():
        handle = await _spawn(provider, tmp)
        return await asyncio.wait_for(handle.wait(), 2)

    assert asyncio.run(run()) == 3


def test_keepalive_touches_the_computer(wired):
    provider, _, touched, _, tmp = wired

    async def run():
        handle = await _spawn(provider, tmp)
        touched.clear()
        await provider.keepalive(handle, timeout_seconds=60)
        await handle._detach()

    asyncio.run(run())
    assert touched == ["c1"]


def _files_workdir(tmp):
    workdir = tmp / "root" / "sessions" / "s1"
    workdir.mkdir(parents=True)
    return workdir


def test_boot_files_are_remapped_into_the_session_boot_dir(wired):
    provider, client, _, _, tmp = wired

    async def run():
        handle = await _spawn(provider, _files_workdir(tmp))
        await handle.files.write("/tmp/agnes-cli/.ready", b"")
        await handle.files.write("/tmp/agnes-context.md", "ctx")
        await handle._detach()
        return handle

    handle = asyncio.run(run())
    up_env = next(c for c in client.calls if c[0] == "up")[4]
    assert up_env["AGNES_BOOT_DIR"] == "/work/s1/tmp"
    assert ("write_file", "agnes-c-1", "/work/s1/tmp/agnes-cli/.ready", b"") in client.calls
    assert ("write_file", "agnes-c-1", "/work/s1/tmp/agnes-context.md", b"ctx") in client.calls
    assert handle.boot_dir == "/work/s1/tmp"


def test_paths_under_the_share_are_served_from_the_host(wired):
    provider, client, _, _, tmp = wired
    workdir = _files_workdir(tmp)

    async def run():
        handle = await _spawn(provider, workdir)
        target = str(workdir / "out" / "a.txt")
        await handle.files.write(target, "hello")
        data = await handle.files.read(target)
        text = await handle.files.read(target, format="text")
        rows = await handle.files.list(str(workdir / "out"))
        await handle._detach()
        return data, text, rows

    data, text, rows = asyncio.run(run())
    assert (data, text) == (b"hello", "hello")
    assert [(r.name, r.type, r.size) for r in rows] == [("a.txt", "file", 5)]
    assert (workdir / "out" / "a.txt").read_text() == "hello"
    assert not [c for c in client.calls if c[0] in ("write_file", "read_file", "list_files")]


def test_other_paths_go_to_the_sidecar_unchanged(wired):
    provider, client, _, _, tmp = wired

    async def run():
        handle = await _spawn(provider, _files_workdir(tmp))
        data = await handle.files.read("/home/agent/x.txt")
        await handle.files.read(str(tmp / "root" / ".." / "escape.txt"))
        await handle._detach()
        return data

    assert asyncio.run(run()) == b"guest"
    assert ("read_file", "agnes-c-1", "/home/agent/x.txt") in client.calls
    assert len([c for c in client.calls if c[0] == "read_file"]) == 2


def test_a_failed_touch_still_yields_a_working_handle(wired, monkeypatch):
    provider, client, _, _, tmp = wired

    def boom(computer):
        raise RuntimeError("db down")

    monkeypatch.setattr(module.computers_service, "touch", boom)

    async def run():
        handle = await _spawn(provider, tmp)
        line = await asyncio.wait_for(handle.stdout.readline(), 2)
        await handle._detach()
        return line

    assert b"runner_ready" in asyncio.run(run())
    assert not [c for c in client.calls if c[0] == "signal"]


def test_a_failure_after_the_session_started_kills_it(wired, monkeypatch):
    provider, client, _, _, tmp = wired

    def boom(*a, **k):
        raise RuntimeError("attach failed")

    monkeypatch.setattr(provider, "_attach", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(_spawn(provider, tmp))
    assert ("signal", "agnes-c-1", "s1", "KILL") in client.calls


@pytest.mark.parametrize(
    "statuses,frames,second_stream,code",
    [
        ([{"state": "running"}, {"state": "exited", "exit_code": 3}], [b"a\n", b"b\n"], True, 3),
        ([{"state": "exited", "exit_code": 4}], [b"a\n"], False, 4),
        ([{"state": "stopped"}, {"state": "exited", "exit_code": 3}], [b"a\n", b"b\n"], True, 3),
    ],
)
def test_a_stream_drop_reattaches_only_while_the_guest_process_lives(wired, statuses, frames, second_stream, code):
    provider, client, _, sleeps, tmp = wired
    answers = iter(statuses)
    last = {}

    def status(name, session_id):
        last.update(next(answers, last))
        return dict(last)

    client.session_status = status
    opened = []

    async def streams(name, session_id, replay=False, out=None, err=None):
        opened.append((replay, out, err))
        if len(opened) == 1:
            yield ("stdout", frames[0], 0)
            raise ConnectionError("dropped")
        yield ("stdout", frames[1], out)

    client.session_stream = streams

    async def run():
        handle = await _spawn(provider, tmp)
        data = await asyncio.wait_for(handle.stdout.read(), 5)
        return data, await asyncio.wait_for(handle.wait(), 5)

    data, exit_code = asyncio.run(run())
    assert data == b"".join(frames[: 2 if second_stream else 1])
    assert exit_code == code
    assert opened == ([(True, None, None), (False, len(frames[0]), 0)] if second_stream else [(True, None, None)])
    assert sleeps == [2.0]


def test_a_stream_drop_waits_out_a_sidecar_restart_and_resumes_at_the_offsets(wired):
    provider, client, _, sleeps, tmp = wired
    answers = [ComputersRunnerUnavailable("down")] * 3 + [{"state": "running"}, {"state": "exited", "exit_code": 0}]

    def status(name, session_id):
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    client.session_status = status
    opened = []

    async def streams(name, session_id, replay=False, out=None, err=None):
        opened.append((replay, out, err))
        if len(opened) == 1:
            yield ("stdout", b"one\n", 0)
            yield ("stderr", b"warn\n", 0)
            raise ConnectionError("sidecar restarted")
        yield ("stdout", b"two\n", out)

    client.session_stream = streams

    async def run():
        handle = await _spawn(provider, tmp)
        data = await asyncio.wait_for(handle.stdout.read(), 5)
        return data, await asyncio.wait_for(handle.wait(), 5)

    data, exit_code = asyncio.run(run())
    assert data == b"one\ntwo\n" and exit_code == 0
    assert opened == [(True, None, None), (False, 4, 5)]
    assert sleeps == [2.0] * 4


def test_a_symlink_out_of_the_share_is_not_served_from_the_host(wired):
    provider, client, _, _, tmp = wired
    workdir = _files_workdir(tmp)
    outside = tmp / "outside.txt"
    outside.write_text("secret")
    (workdir / "link").symlink_to(outside)

    async def run():
        handle = await _spawn(provider, workdir)
        data = await handle.files.read(str(workdir / "link"))
        await handle._detach()
        return data

    assert asyncio.run(run()) == b"guest"
    assert ("read_file", "agnes-c-1", str(workdir / "link")) in client.calls


def test_a_lookalike_boot_prefix_is_not_remapped(wired):
    provider, client, _, _, tmp = wired

    async def run():
        handle = await _spawn(provider, _files_workdir(tmp))
        await handle.files.write("/tmp/agnes-cli-evil/x", b"x")
        await handle._detach()

    asyncio.run(run())
    assert ("write_file", "agnes-c-1", "/work/s1/tmp/agnes-cli-evil/x", b"x") not in client.calls
    assert ("write_file", "agnes-c-1", "/tmp/agnes-cli-evil/x", b"x") in client.calls


def test_destroy_removes_the_session_directory_as_the_agent(wired):
    provider, client, *_ = wired
    asyncio.run(provider.destroy(sandbox_id="computer:c1:s1"))
    assert ("exec", "agnes-c-1", ["rm", "-rf", "--", "/work/s1"]) in client.calls


def test_kill_removes_the_session_directory_and_a_failure_is_not_raised(wired):
    provider, client, _, _, tmp = wired

    def refuse(name, cmd, timeout=60):
        raise ComputersRunnerError(500, "boom")

    async def run():
        handle = await _spawn(provider, tmp)
        client.exec = refuse
        await handle.kill()

    asyncio.run(run())
    assert ("signal", "agnes-c-1", "s1", "KILL") in client.calls


@pytest.mark.parametrize("status,started", [("hibernated", True), ("running", False)])
def test_prepare_starts_only_a_computer_that_is_not_running(wired, monkeypatch, status, started):
    provider, *_ = wired
    seen = []
    monkeypatch.setattr(
        module.computers_service,
        "start",
        lambda computer: seen.append(computer["id"]) or {**computer, "status": "running"},
    )
    ready = asyncio.run(provider.prepare(chat_id="chat", user_email="u@x", computer={**COMPUTER, "status": status}))
    assert ready is started
    assert seen == (["c1"] if started else [])


def test_a_gone_computer_counts_as_torn_down(wired, monkeypatch, caplog):
    provider, client, *_ = wired

    class Repo:
        def get(self, computer_id):
            return None

    monkeypatch.setattr(module, "computers_repo", lambda: Repo())
    assert asyncio.run(provider.verify_terminated(sandbox_id="computer:c1:s1")) is True
    asyncio.run(provider.destroy(sandbox_id="computer:c1:s1"))
    assert client.calls == []
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_kill_of_a_session_the_sidecar_no_longer_knows_logs_no_warning(wired, caplog):
    provider, client, _, _, tmp = wired

    def gone(name, session_id, signal):
        if signal == "KILL":
            raise ComputersRunnerError(404, "session_not_found")
        return {}

    async def run():
        handle = await _spawn(provider, tmp)
        client.session_signal = gone
        await handle.kill()

    caplog.clear()
    asyncio.run(run())
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


@pytest.mark.parametrize("home_state", ["installed", "empty", "unreadable_settings"])
def test_clearing_plugin_installs_removes_only_agnes_installs_from_the_computer_home(
    wired, tmp_path, monkeypatch, home_state
):
    import contextlib
    import io
    import json
    import sys

    provider, client, *_ = wired
    home = tmp_path / "agent-home"
    plugins = home / ".claude" / "plugins"
    settings = home / ".claude" / "settings.json"
    installed = plugins / "installed_plugins.json"
    known = plugins / "known_marketplaces.json"
    home.mkdir()
    if home_state != "empty":
        for marketplace, name in (("agnes", "alpha"), ("agnes", "revoked"), ("own", "mine")):
            (plugins / "cache" / marketplace / name / "1.0.0").mkdir(parents=True)
        installed.write_text(
            json.dumps(
                {
                    "version": 2,
                    "plugins": {f"{n}": [{"scope": "user"}] for n in ("alpha@agnes", "revoked@agnes", "mine@own")},
                }
            )
        )
        known.write_text(json.dumps({"agnes": {"source": {}}, "own": {"source": {}}}))
        settings.write_text(
            json.dumps(
                {
                    "enabledPlugins": {"alpha@agnes": True, "revoked@agnes": True, "mine@own": True},
                    "extraKnownMarketplaces": {"agnes": {}, "own": {}},
                    "model": "kept",
                }
            )
        )
    if home_state == "unreadable_settings":
        settings.write_text("{not json")
    monkeypatch.setenv("HOME", str(home))

    def run_in_guest(name, cmd, timeout=60):
        client.calls.append(("exec", name, cmd[:2]))
        monkeypatch.setattr(sys, "argv", ["-c", *cmd[3:]])
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                exec(compile(cmd[2], "<plugin-reset>", "exec"), {"__name__": "__main__"})
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
            except Exception:
                code = 1
        return code, out.getvalue().encode(), b""

    client.exec = run_in_guest
    cleared = asyncio.run(provider.clear_plugin_installs({**COMPUTER, "status": "stopped"}))

    assert ("exec", "agnes-c-1", ["python3", "-c"]) in client.calls
    if home_state == "unreadable_settings":
        assert cleared is False
        return
    assert cleared is True
    assert not (plugins / "cache" / "agnes").exists()
    if home_state == "installed":
        assert (plugins / "cache" / "own" / "mine").is_dir()
        assert json.loads(installed.read_text())["plugins"] == {"mine@own": [{"scope": "user"}]}
        assert json.loads(known.read_text()) == {"own": {"source": {}}}
        assert json.loads(settings.read_text()) == {
            "enabledPlugins": {"mine@own": True},
            "extraKnownMarketplaces": {"own": {}},
            "model": "kept",
        }
