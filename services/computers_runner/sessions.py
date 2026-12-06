from __future__ import annotations

import asyncio
import base64
import json
import posixpath
from collections.abc import AsyncIterator
from dataclasses import dataclass

from websockets.exceptions import WebSocketException

from services.computers_runner.incus import Incus, IncusError

SESSIONS_ROOT = "/var/lib/agnes-sessions"
EXITED_RETENTION_MINUTES = 60
SIGNALS = {"STOP": 19, "CONT": 18, "TERM": 15, "KILL": 9}
AGENT_ENV = {"HOME": "/home/agent", "USER": "agent", "LOGNAME": "agent"}
SYSTEM_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
DEFAULT_AGENT_PATH = "/usr/local/bin:/usr/bin:/bin"
SH = "/bin/sh"
PYTHON = "/usr/bin/python3"
SETPRIV = "/usr/bin/setpriv"
KILL = "/usr/bin/kill"
TIMEOUT = "/usr/bin/timeout"
LAUNCH_TIMEOUT_SECONDS = 30.0
STATE_TIMEOUT_SECONDS = 15.0
STDIN_TIMEOUT_SECONDS = 10
LAUNCH_EXISTS = 17
LAUNCH_CWD_FAILED = 3
READINESS_TIMEOUT_SECONDS = 5.0
PROBE_SCRIPT = "systemctl is-active --quiet agnes-computer-firstboot && id -u agent && id -g agent"

LAUNCH_SCRIPT = r"""
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
root=$1; d=$1/$2; uid=$3; gid=$4; cwd=$5; agent_path=$6; shift 6
umask 077
mkdir -p "$root" && chmod 0711 "$root" || exit 4
exec 9>"$root/.lock" || exit 4
flock 9 || exit 4
if [ -d "$d" ]; then
    if [ ! -e "$d/exit" ] && [ -s "$d/pid" ] && [ -s "$d/start" ] \
        && [ "$(sed 's/.*) //' "/proc/$(cat "$d/pid")/stat" 2>/dev/null | cut -d' ' -f20)" = "$(cat "$d/start")" ]; then
        exit 17
    fi
    rm -rf "$d"
fi
mkdir "$d" || exit 17
setpriv --reuid="$uid" --regid="$gid" --init-groups -- mkdir -p "$cwd" || { rm -rf "$d"; exit 3; }
mkfifo "$d/in" && : > "$d/out" && : > "$d/err" || { rm -rf "$d"; exit 4; }
setsid sh -c '
    d=$1; uid=$2; gid=$3; cwd=$4; agent_path=$5; shift 5
    sed "s/.*) //" "/proc/$$/stat" | cut -d" " -f20 > "$d/lstart"
    echo "$$" > "$d/lpid"
    exec 3<>"$d/in"
    if ! cd "$cwd"; then echo 126 > "$d/exit"; exit 0; fi
    setpriv --reuid="$uid" --regid="$gid" --init-groups -- env PATH="$agent_path" AGNES_COMPUTER_SESSION="${d##*/}" \
        bash -lc "exec \"\$@\"" \
        agnes-session "$@" <&3 3<&- >>"$d/out" 2>>"$d/err" &
    child=$!
    sed "s/.*) //" "/proc/$child/stat" | cut -d" " -f20 > "$d/start"
    echo "$child" > "$d/pid.tmp" && mv "$d/pid.tmp" "$d/pid"
    wait "$child"
    echo $? > "$d/exit.tmp" && mv "$d/exit.tmp" "$d/exit"
' agnes-session "$d" "$uid" "$gid" "$cwd" "$agent_path" "$@" </dev/null >/dev/null 2>&1 9>&- &
i=0
while [ ! -s "$d/pid" ] && [ ! -e "$d/exit" ] && [ "$i" -lt 200 ]; do
    sleep 0.05
    i=$((i + 1))
done
cat "$d/pid" 2>/dev/null
"""

STATE_SCRIPT = r"""
import fcntl, json, os, shutil, sys, time
root, keep = sys.argv[1], float(sys.argv[2]) * 60
only = sys.argv[3] if len(sys.argv) > 3 else None

def read(path):
    try:
        with open(path) as handle:
            return handle.read().strip()
    except OSError:
        return ""

def size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0

def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except OSError:
        return 0

def proc_state(pid, start):
    if not pid.isdigit():
        return None
    stat = read("/proc/%s/stat" % pid)
    fields = stat.rsplit(")", 1)[-1].split() if stat else []
    if len(fields) <= 19 or (start and fields[19] != start) or fields[0] in ("Z", "X", "x"):
        return None
    return fields[0]

def mark_exited(d):
    try:
        fd = os.open(os.path.join(d, "exit"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w") as handle:
        handle.write("-1\n")

rows = []
if os.path.isdir(root):
    lock = open(os.path.join(root, ".lock"), "a")
    fcntl.flock(lock, fcntl.LOCK_SH)
    names = [only] if only else sorted(os.listdir(root))
    for sid in names:
        d = os.path.join(root, sid)
        if not os.path.isdir(d):
            continue
        pid, code, start = read(os.path.join(d, "pid")), read(os.path.join(d, "exit")), read(os.path.join(d, "start"))
        state = "exited"
        if not code:
            runner = proc_state(pid, start)
            if runner is not None:
                state = "stopped" if runner in ("T", "t") else "running"
            elif proc_state(read(os.path.join(d, "lpid")), read(os.path.join(d, "lstart"))) is not None:
                state = "running"
            else:
                mark_exited(d)
                code = read(os.path.join(d, "exit"))
        if state == "exited" and only is None and age(os.path.join(d, "exit")) > keep:
            shutil.rmtree(d, ignore_errors=True)
            continue
        rows.append({
            "session_id": sid,
            "state": state,
            "pid": int(pid) if pid.isdigit() else None,
            "exit_code": int(code) if code.lstrip("-").isdigit() else None,
            "out": size(os.path.join(d, "out")),
            "err": size(os.path.join(d, "err")),
        })
print(json.dumps(rows))
"""

TREE_SIGNAL_SCRIPT = r"""
import os, signal, sys, time

QUIESCE_SECONDS = 5
KILL_WAIT_SECONDS = 5

mode = sys.argv[1]
root = int(sys.argv[2])
marker = ("AGNES_COMPUTER_SESSION=%s" % sys.argv[3]).encode() if len(sys.argv) > 3 else None
if not os.path.exists("/proc/%d" % root):
    sys.exit(1)


def marked(pid):
    try:
        with open("/proc/%d/environ" % pid, "rb") as handle:
            return marker in handle.read().split(b"\0")
    except OSError:
        return False


def tree():
    children = {}
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % entry, "rb") as handle:
                parent = int(handle.read().rsplit(b")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(parent, []).append(int(entry))
        pids.append(int(entry))
    todo = [root] + ([pid for pid in pids if marked(pid)] if marker else [])
    found = []
    while todo:
        pid = todo.pop()
        if pid in found:
            continue
        found.append(pid)
        todo.extend(children.get(pid, []))
    return found


def task_state(path):
    try:
        with open(path, "rb") as handle:
            return handle.read().rsplit(b")", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


def every_task(pid, states):
    try:
        tasks = os.listdir("/proc/%d/task" % pid)
    except OSError:
        return True
    for tid in tasks:
        state = task_state("/proc/%d/task/%s/stat" % (pid, tid))
        if state is not None and state not in states:
            return False
    return True


def halted(pid):
    return every_task(pid, (b"T", b"t", b"Z", b"X"))


def dead(pid):
    return every_task(pid, (b"Z", b"X"))


def send(pids, signum):
    for pid in pids:
        try:
            os.kill(pid, signum)
        except OSError:
            pass


if mode == "cont":
    send(tree(), signal.SIGCONT)
    sys.exit(0)
seen = set()
quiet = False
deadline = time.monotonic() + QUIESCE_SECONDS
while True:
    pids = [pid for pid in tree() if pid not in seen]
    if pids:
        send(pids, signal.SIGSTOP)
        seen.update(pids)
        continue
    if mode == "kill" or all(halted(pid) for pid in seen):
        if not [pid for pid in tree() if pid not in seen]:
            quiet = True
            break
        continue
    if time.monotonic() > deadline:
        break
    time.sleep(0.01)
if mode == "kill":
    deadline = time.monotonic() + KILL_WAIT_SECONDS
    while True:
        seen.update(pid for pid in tree() if not dead(pid))
        alive = [pid for pid in seen if not dead(pid)]
        if not alive:
            sys.exit(0)
        if time.monotonic() > deadline:
            sys.exit(2)
        send(alive, signal.SIGKILL)
        time.sleep(0.05)
sys.exit(0 if quiet else 2)
"""
TREE_SIGNAL_TIMEOUT = 2
TREE_SIGNAL_MODES = {SIGNALS["STOP"]: "stop", SIGNALS["CONT"]: "cont", SIGNALS["KILL"]: "kill"}

FOLLOW_SCRIPT = r"""
import os, sys, time
d = sys.argv[1]
handles = [open(os.path.join(d, "out"), "rb"), open(os.path.join(d, "err"), "rb")]
handles[0].seek(int(sys.argv[2]))
handles[1].seek(int(sys.argv[3]))
sinks = [sys.stdout.buffer, sys.stderr.buffer]
final = False
while True:
    moved = False
    for handle, sink in zip(handles, sinks):
        chunk = handle.read(65536)
        if chunk:
            sink.write(chunk)
            sink.flush()
            moved = True
    if moved:
        continue
    if final or not os.path.isdir(d):
        break
    if os.path.exists(os.path.join(d, "exit")):
        final = True
        continue
    time.sleep(0.1)
"""


class SessionExists(Exception):
    pass


class CwdFailed(Exception):
    pass


class ComputerNotReady(Exception):
    pass


class SessionExited(Exception):
    pass


class SignalTimeout(Exception):
    pass


@dataclass(frozen=True)
class SessionState:
    session_id: str
    state: str
    pid: int | None
    exit_code: int | None
    out_size: int
    err_size: int

    @property
    def running(self) -> bool:
        return self.state != "exited"

    @property
    def reported_exit_code(self) -> int | None:
        if self.running:
            return None
        if self.exit_code is None or self.exit_code >= 128:
            return -1
        return self.exit_code


def as_agent(uid: int, gid: int, cmd: list[str]) -> list[str]:
    return [SETPRIV, f"--reuid={uid}", f"--regid={gid}", "--init-groups", "--", *cmd]


def session_dir(session_id: str) -> str:
    return posixpath.join(SESSIONS_ROOT, session_id)


async def probe_agent_ids(incus: Incus, name: str, meta: dict | None = None) -> tuple[int, int]:
    try:
        if meta is None:
            meta = await incus.get(name)
        code, out, _ = await incus.run(name, [SH, "-c", PROBE_SCRIPT], timeout=READINESS_TIMEOUT_SECONDS)
    except (IncusError, OSError, WebSocketException):
        raise ComputerNotReady(name) from None
    parts = out.decode(errors="replace").split()
    if code != 0 or len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ComputerNotReady(name)
    expected = ((meta or {}).get("config") or {}).get("user.agnes.uid")
    if expected is not None and str(expected).strip() != parts[0]:
        raise ComputerNotReady(name)
    return int(parts[0]), int(parts[1])


async def ready(incus: Incus, name: str, meta: dict | None = None) -> bool:
    try:
        await probe_agent_ids(incus, name, meta)
    except ComputerNotReady:
        return False
    return True


def frame_line(stream: str, data: bytes, offset: int) -> str:
    return json.dumps({"stream": stream, "data": base64.b64encode(data).decode(), "offset": offset}) + "\n"


def _state(row: dict) -> SessionState:
    return SessionState(
        session_id=str(row["session_id"]),
        state=str(row["state"]),
        pid=row.get("pid"),
        exit_code=row.get("exit_code"),
        out_size=int(row.get("out") or 0),
        err_size=int(row.get("err") or 0),
    )


class SessionRegistry:
    def __init__(self) -> None:
        self._ids: dict[str, tuple[int, int]] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    async def agent_ids(self, incus: Incus, name: str) -> tuple[int, int]:
        cached = self._ids.get(name)
        if cached is not None:
            return cached
        ids = await probe_agent_ids(incus, name)
        self._ids[name] = ids
        return ids

    async def start(
        self, incus: Incus, name: str, session_id: str, cmd: list[str], env: dict[str, str], cwd: str
    ) -> SessionState:
        uid, gid = await self.agent_ids(incus, name)
        agent_path = env.get("PATH") or DEFAULT_AGENT_PATH
        argv = [SH, "-c", LAUNCH_SCRIPT, "agnes-launch", SESSIONS_ROOT, session_id, str(uid), str(gid), cwd]
        argv += [agent_path, *cmd]
        launch_env = {**env, "PATH": SYSTEM_PATH}
        code, _, err = await incus.run(name, argv, env=launch_env, timeout=LAUNCH_TIMEOUT_SECONDS)
        if code == LAUNCH_EXISTS:
            raise SessionExists(session_id)
        if code == LAUNCH_CWD_FAILED:
            raise CwdFailed(cwd)
        if code != 0:
            raise IncusError(500, f"session launch failed ({code}): {err.decode(errors='replace').strip()}")
        state = await self.state(incus, name, session_id)
        if state is None:
            raise IncusError(500, "session launch left no session behind")
        return state

    async def states(self, incus: Incus, name: str, session_id: str | None = None) -> list[SessionState]:
        argv = [PYTHON, "-c", STATE_SCRIPT, SESSIONS_ROOT, str(EXITED_RETENTION_MINUTES)]
        if session_id is not None:
            argv.append(session_id)
        code, out, err = await incus.run(name, argv, timeout=STATE_TIMEOUT_SECONDS)
        if code != 0:
            raise IncusError(500, f"session state failed ({code}): {err.decode(errors='replace').strip()}")
        return [_state(row) for row in json.loads(out.decode() or "[]")]

    async def state(self, incus: Incus, name: str, session_id: str) -> SessionState | None:
        rows = await self.states(incus, name, session_id)
        return rows[0] if rows else None

    async def live_ids(self, incus: Incus, name: str) -> list[str]:
        return sorted(row.session_id for row in await self.states(incus, name) if row.state == "running")

    async def write(self, incus: Incus, name: str, session_id: str, data: bytes) -> None:
        lock = self._locks.setdefault((name, session_id), asyncio.Lock())
        fifo = posixpath.join(session_dir(session_id), "in")
        argv = [TIMEOUT, str(STDIN_TIMEOUT_SECONDS), SH, "-c", 'exec cat > "$1"', "agnes-stdin", fifo]
        async with lock:
            code, _, _ = await incus.run(name, argv, stdin=data, timeout=STDIN_TIMEOUT_SECONDS + 5)
        if code != 0:
            raise SessionExited(session_id)

    async def signal(self, incus: Incus, name: str, state: SessionState, signum: int) -> None:
        if state.pid is None:
            raise SessionExited(state.session_id)
        if signum in TREE_SIGNAL_MODES:
            argv = [PYTHON, "-c", TREE_SIGNAL_SCRIPT, TREE_SIGNAL_MODES[signum], str(state.pid), state.session_id]
        else:
            argv = [KILL, f"-{signum}", str(state.pid)]
        code, _, _ = await incus.run(name, argv)
        if code == TREE_SIGNAL_TIMEOUT and signum in TREE_SIGNAL_MODES:
            raise SignalTimeout(state.session_id)
        if code != 0:
            raise SessionExited(state.session_id)

    async def held_ids(self, incus: Incus, name: str) -> list[str]:
        return sorted(row.session_id for row in await self.states(incus, name) if row.state in ("running", "stopped"))

    async def frames(self, incus: Incus, name: str, session_id: str, out: int, err: int) -> AsyncIterator[str]:
        argv = [PYTHON, "-c", FOLLOW_SCRIPT, session_dir(session_id), str(out), str(err)]
        handle = await incus.exec(name, argv)
        positions = {"stdout": out, "stderr": err}
        try:
            await handle.close_stdin()
            async for stream, chunk in handle.output():
                yield frame_line(stream, chunk, positions[stream])
                positions[stream] += len(chunk)
        finally:
            await handle.aclose()

    async def drop(self, name: str) -> None:
        self._ids.pop(name, None)
        for key in [key for key in self._locks if key[0] == name]:
            self._locks.pop(key, None)
