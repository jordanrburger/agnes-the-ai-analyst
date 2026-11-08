from __future__ import annotations

import itertools
import json
import os
import select
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from tests.remote.codex._cli_install import CliInstall
from tests.remote.codex._env import isolated_env, read_invocations, write_logging_launcher
from tests.remote.codex._fake_model import FakeModel

REAL_MODEL = "gpt-6-luna"


@dataclass
class CodexRun:
    returncode: int
    thread_id: str | None
    answer: str
    tool_outputs: list[str]
    events: list[dict]
    usage: dict = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""

    @property
    def text(self) -> str:
        return "\n".join(self.tool_outputs)


class CodexDriver:
    def __init__(self, root: Path, codex_bin: Path, cli: CliInstall, base_url: str):
        self.root = root
        self.codex_bin = codex_bin
        self.base_url = base_url
        self.bin_dir = root / "bin"
        self.log = root / "agnes-calls.jsonl"
        write_logging_launcher(self.bin_dir / "agnes", cli.bin, self.log)
        self.env = isolated_env(root, extra_path=[self.bin_dir, codex_bin.parent])
        self.home = Path(self.env["HOME"])
        self._procs: list[subprocess.Popen] = []
        self._models = itertools.count(1)

    def sign_in(self, pat: str) -> None:
        cfg = self.home / ".config" / "agnes"
        token = cfg / "token.json"
        token.write_text(json.dumps({"access_token": pat, "server": self.base_url}))
        token.chmod(0o600)
        (cfg / "config.yaml").write_text(f"server: {self.base_url}\n")

    def workspace(self, name: str = "ws") -> Path:
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def trust(self, folder: Path) -> None:
        config = self.home / ".codex" / "config.toml"
        existing = config.read_text() if config.exists() else ""
        header = "[projects." + json.dumps(str(folder)) + "]"
        if header not in existing:
            config.write_text(existing + "\n" + header + '\ntrust_level = "trusted"\n')

    def onboard(self, folder: Path, *extra: str) -> subprocess.CompletedProcess:
        done = self.agnes(
            "onboard",
            "--client",
            "codex",
            "--workspace",
            str(folder),
            "--server-url",
            self.base_url,
            "--no-browser",
            "--json",
            *extra,
            cwd=folder,
            timeout=900,
        )
        if done.returncode == 0:
            self.trust(folder)
        return done

    def agnes(
        self, *args: str, cwd: Path | None = None, timeout: int = 300, input: str | None = None
    ) -> subprocess.CompletedProcess:
        return self._run([str(self.bin_dir / "agnes"), *args], cwd=cwd, timeout=timeout, input=input)

    def codex(self, *args: str, cwd: Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
        return self._run([str(self.codex_bin), *args], cwd=cwd, timeout=timeout)

    def invocations(self) -> list[dict]:
        return read_invocations(self.log)

    def turn(
        self,
        steps: list[dict],
        *,
        cwd: Path,
        wait_for_servers: tuple[str, ...] = ("agnes", "agnes_server"),
        prompt: str = "run the checks",
        timeout: int = 240,
    ) -> CodexRun:
        model = FakeModel(self.root / f"model-{next(self._models)}", steps)
        proc = subprocess.Popen(
            [str(self.codex_bin), "app-server", *model.flags()],
            cwd=str(cwd),
            env=self.env,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._procs.append(proc)
        session = _AppServer(proc)
        thread_id = None
        try:
            session.call("initialize", {"clientInfo": {"name": "agnes-acceptance", "version": "0"}})
            session.notify("initialized")
            started = session.call("thread/start", {"cwd": str(cwd)})
            thread_id = ((started or {}).get("result") or {}).get("thread", {}).get("id")
            session.pump(lambda m: set(wait_for_servers) <= session.ready, 90)
            session.call("turn/start", {"threadId": thread_id, "input": [{"type": "text", "text": prompt}]})
            finished = session.pump(lambda m: bool(m) and m.get("method") in ("turn/completed", "turn/failed"), timeout)
        finally:
            _kill(proc)
            outputs = model.tool_outputs()
            model.stop()
        failed = not finished or finished.get("method") == "turn/failed"
        return CodexRun(1 if failed else 0, thread_id, "", outputs, session.messages)

    def exec(
        self,
        prompt: str,
        *,
        cwd: Path,
        steps: list[dict] | None = None,
        model: str | None = None,
        hooks: bool = True,
        timeout: int = 300,
    ) -> CodexRun:
        fake = None if model else FakeModel(self.root / f"model-{next(self._models)}", steps or [])
        args = ["exec", "--json", "--skip-git-repo-check"]
        if hooks:
            args.append("--dangerously-bypass-hook-trust")
        args += fake.flags() if fake else ["-m", model]
        try:
            proc = self._run([str(self.codex_bin), *args, prompt], cwd=cwd, timeout=timeout)
        finally:
            outputs = fake.tool_outputs() if fake else []
            if fake:
                fake.stop()
        return parse_exec(proc, outputs)

    def close(self, grace_s: float = 60.0) -> None:
        for proc in self._procs:
            _kill(proc)
        _reap(self.detached_pids(), grace_s)
        shutil.rmtree(self.root, ignore_errors=True)

    def detached_pids(self) -> list[int]:
        own = {proc.pid for proc in self._procs}
        return [row["pid"] for row in self.invocations() if isinstance(row.get("pid"), int) and row["pid"] not in own]

    def _run(
        self, argv: list[str], *, cwd: Path | None, timeout: int, input: str | None = None
    ) -> subprocess.CompletedProcess:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd or self.root),
            env=self.env,
            stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self._procs.append(proc)
        try:
            out, err = proc.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(proc)
            out, err = proc.communicate()
            return subprocess.CompletedProcess(argv, -9, out, err + "\n[timeout]")
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def parse_exec(proc: subprocess.CompletedProcess, tool_outputs: list[str]) -> CodexRun:
    events: list[dict] = []
    answer, thread, usage = "", None, {}
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        events.append(event)
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "thread.started":
            thread = event.get("thread_id")
        elif kind == "turn.completed":
            usage = event.get("usage") or {}
        elif kind == "item.completed" and item.get("type") == "agent_message":
            answer = item.get("text", "")
        elif kind == "item.completed" and "aggregated_output" in item:
            tool_outputs = [*tool_outputs, str(item["aggregated_output"])]
    return CodexRun(proc.returncode, thread, answer, tool_outputs, events, usage, proc.stdout, proc.stderr)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _reap(pids: list[int], grace_s: float) -> None:
    deadline = time.time() + grace_s
    pending = [pid for pid in pids if _alive(pid)]
    while pending and time.time() < deadline:
        time.sleep(0.5)
        pending = [pid for pid in pending if _alive(pid)]
    for pid in pending:
        for kill in (lambda p: os.killpg(p, signal.SIGKILL), lambda p: os.kill(p, signal.SIGKILL)):
            try:
                kill(pid)
            except (ProcessLookupError, PermissionError):
                pass


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


class _AppServer:
    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.ready: set[str] = set()
        self.messages: list[dict] = []
        self._ids = itertools.count(1)
        self._unread = b""

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def notify(self, method: str) -> None:
        self.send({"jsonrpc": "2.0", "method": method})

    def call(self, method: str, params: dict, seconds: float = 40):
        request_id = next(self._ids)
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return self.pump(lambda m: bool(m) and m.get("id") == request_id and "method" not in m, seconds)

    def _next_line(self, wait: float) -> str | None:
        if b"\n" not in self._unread:
            readable, _, _ = select.select([self.proc.stdout], [], [], wait)
            if not readable:
                return ""
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                rest, self._unread = self._unread, b""
                return rest.decode() or None
            self._unread += chunk
            if b"\n" not in self._unread:
                return ""
        line, self._unread = self._unread.split(b"\n", 1)
        return line.decode() + "\n"

    def pump(self, done, seconds: float):
        deadline = time.time() + seconds
        while time.time() < deadline:
            line = self._next_line(0.3)
            if line is None:
                return None
            if not line:
                if done(None):
                    return True
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            self.messages.append(message)
            if message.get("method") == "mcpServer/startupStatus/updated":
                params = message.get("params") or {}
                if params.get("status") == "ready":
                    self.ready.add(params.get("name"))
            if "method" in message and "id" in message:
                method = message["method"]
                result = (
                    {"action": "accept", "content": {}} if method.startswith("mcpServer") else {"decision": "accept"}
                )
                self.send({"jsonrpc": "2.0", "id": message["id"], "result": result})
            if done(message):
                return message
        return None
