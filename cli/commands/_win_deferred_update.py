"""Windows-only deferred self-update helper (spawned detached by
``cli/commands/self_upgrade.py``).

On Windows a running executable image and its loaded ``.dll`` / ``.pyd`` files
are held under a mandatory lock, so ``uv tool install --force`` cannot replace
the very venv the running agnes lives in — it fails with ``os error 5`` (Access
is denied) while removing the ``Scripts`` dir, and a half-done in-place swap
CORRUPTS the install. POSIX lets you unlink a running binary; Windows does not.

This helper is the VS-Code-style fix: it runs OUTSIDE the agnes tool venv
(launched by a NON-target Python interpreter, from a temp copy of this file so
it holds no handle inside the venv), waits for the agnes process that spawned it
to exit (releasing the lock), then performs ``uv tool install --force``, verifies
the new binary, and rolls back to the last-known-good cached wheel on failure.
The outcome is written to ``upgrade_status.json`` so it surfaces on the next
non-quiet agnes command.

Two Windows realities this handles beyond the swap itself:
1. HEADLESS — every child process is spawned ``CREATE_NO_WINDOW``. The helper
   has no console, so a console child would otherwise get a fresh one allocated,
   flashing a window per ``tasklist`` poll / ``uv`` retry / verify. (What the
   operator first saw as "blinking".)
2. STATUSLINE CONTENTION — the tool venv is re-locked on every ``agnes
   statusline`` render, which can beat a naive retry. For the duration of
   the swap a ``deferred-update.active`` sentinel tells the statusline to step
   aside.
3. APPLICATION CONTROL — Smart App Control / WDAC can refuse the unsigned
   artifacts of a uv tool install (the generated ``agnes.exe`` trampoline, the
   downloaded interpreter) with ``os error 4551``. Unlike a lock it never
   clears, so it is classified first, never retried, and named in the recorded
   outcome — this console-less helper's only channel to the human (#2342).

Uses ONLY the standard library plus the ``uv`` executable on PATH — it never
imports ``cli``, so it holds no lock on the tool venv it is replacing.

Invocation (all args positional; rollback_wheel optional / may be empty):

    <non-target-python> _win_deferred_update.py <parent_pid> <staged_wheel>
        <expected_version> <config_dir> [<rollback_wheel>]
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import ntpath
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any, NamedTuple

_WAIT_TIMEOUT_S = 1800.0
_STILL_RUNNING = "the agnes command that staged it was still running"
_UNCHECKED = "could not check whether the agnes command that staged it had exited"
_VERIFY_TIMED_OUT = "verify spawn failed: TimeoutExpired"
_MOVE_BUDGET_S = 300.0
_STOP_WAIT_MS = 5000
_INSTALL_BACKOFF_S = 2.0
_INSTALL_BUDGET_S = 60.0
_DEFERRED_RC = 3
_IMAGE_SUFFIXES = (".exe", ".dll", ".pyd")

# Windows: run every child console program WITHOUT popping a console window.
# The helper itself is spawned CREATE_NO_WINDOW, but a windowless parent that
# launches a console child makes Windows allocate a FRESH console for that child
# — that is the flashing the operator saw (`tasklist` polled ~1/s in the wait
# loop, `uv` retried, the verify `agnes --version`). Propagating CREATE_NO_WINDOW
# to every child keeps the whole deferred update headless. The flag exists only
# on Windows; it is 0 elsewhere so this module's unit tests still run on POSIX.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# uv-tool package name — used to locate the venv python we probe for "is the
# tool venv currently in use" before each install attempt.
_TOOL_PKG = "agnes-the-ai-analyst"

# While swapping the venv the helper drops this sentinel in the config dir;
# `agnes statusline` sees it and steps aside so the status bar isn't relaunching
# the very venv `uv tool install --force` is trying to replace on every render.
_UPDATING_SENTINEL = "deferred-update.active"


def _log(config_dir: str, msg: str) -> None:
    try:
        p = os.path.join(config_dir, "deferred-update.log")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _venv_dir() -> str | None:
    try:
        out = subprocess.run(
            ["uv", "tool", "dir"], capture_output=True, text=True,
            timeout=10, creationflags=_NO_WINDOW, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return os.path.join(out.stdout.strip(), _TOOL_PKG)


def _venv_base_python(venv: str) -> str | None:
    cfg = os.path.join(venv, "pyvenv.cfg")
    try:
        with open(cfg, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    values = {}
    for line in lines:
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    base = os.path.join(values.get("home", ""), "python.exe") if values.get("home") else ""
    if base and os.path.isfile(base):
        return base
    parts = values.get("version_info", "").split(".")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        return f"{parts[0]}.{parts[1]}"
    return None


def _images_in_use(venv: str) -> bool:
    for dirpath, _, files in os.walk(venv):
        for name in files:
            path = os.path.join(dirpath, name)
            if name.lower().endswith(_IMAGE_SUFFIXES) and os.access(path, os.W_OK):
                try:
                    with open(path, "r+b"):
                        pass
                except OSError:
                    return True
    return False


class _Proc(NamedTuple):
    pid: int
    ppid: int
    created: int | None
    exe: str | None
    cmdline: str | None


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_TH32CS_SNAPPROCESS = 0x2
_PROCESS_COMMAND_LINE_INFORMATION = 60
_LAUNCHER_NAMES = ("agnes", "agnes.exe", "agnes.cmd")
_VENV_LAUNCHER_NAMES = ("python.exe", "pythonw.exe")
_ERROR_INVALID_PARAMETER = 87
_WAIT_OBJECT_0 = 0


@functools.cache
def _win_api() -> tuple[Any, Any]:
    if sys.platform != "win32":
        raise OSError("not Windows")
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE
    for name, args, res in (
        ("OpenProcess", (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), handle),
        ("CloseHandle", (handle,), wintypes.BOOL),
        ("GetProcessTimes", (handle, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p),
         wintypes.BOOL),
        ("QueryFullProcessImageNameW", (handle, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)),
         wintypes.BOOL),
        ("WaitForSingleObject", (handle, wintypes.DWORD), wintypes.DWORD),
        ("GetCurrentProcess", (), handle),
        ("TerminateProcess", (handle, wintypes.UINT), wintypes.BOOL),
        ("CreateToolhelp32Snapshot", (wintypes.DWORD, wintypes.DWORD), handle),
        ("Process32FirstW", (handle, ctypes.c_void_p), wintypes.BOOL),
        ("Process32NextW", (handle, ctypes.c_void_p), wintypes.BOOL),
    ):
        fn = getattr(k32, name)
        fn.argtypes, fn.restype = args, res
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtQueryInformationProcess.argtypes = (
        handle, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    return k32, ntdll


def _created_at(k32: Any, h: Any) -> int | None:
    import ctypes

    times = [ctypes.c_ulonglong() for _ in range(4)]
    if not k32.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
        return None
    return times[0].value


def _image_path(k32: Any, h: Any) -> str | None:
    import ctypes
    from ctypes import wintypes

    size = wintypes.DWORD(32768)
    buf = ctypes.create_unicode_buffer(size.value)
    return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None


def _command_line(ntdll: Any, h: Any) -> str | None:
    import ctypes

    size = ctypes.c_ulong(0)
    ntdll.NtQueryInformationProcess(h, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size))
    if not size.value:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if ntdll.NtQueryInformationProcess(h, _PROCESS_COMMAND_LINE_INFORMATION, buf, size.value, ctypes.byref(size)):
        return None
    length = ctypes.c_ushort.from_buffer(buf).value
    pointer = ctypes.c_void_p.from_buffer(buf, ctypes.sizeof(ctypes.c_void_p)).value
    return ctypes.wstring_at(pointer, length // 2) if pointer else ""


def _snapshot(k32: Any) -> list[tuple[int, int]]:
    import ctypes
    from ctypes import wintypes

    class _Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
        ]

    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snap in (None, ctypes.c_void_p(-1).value):
        return []
    pairs = []
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(_Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pairs.append((entry.th32ProcessID, entry.th32ParentProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return pairs


def _ancestry(pairs: dict[int, int], pid: int) -> set[int]:
    chain = {pid}
    while (parent := pairs.get(pid)) is not None and parent not in chain:
        chain.add(parent)
        pid = parent
    return chain


def _process_table(ancestors_of: int | None = None) -> dict[int, _Proc]:
    if sys.platform != "win32":
        return {}
    try:
        k32, ntdll = _win_api()
        pairs = dict(_snapshot(k32))
        wanted = _ancestry(pairs, ancestors_of) if ancestors_of is not None else pairs.keys()
        table = {}
        for pid, ppid in pairs.items():
            if pid not in wanted:
                continue
            created = exe = cmdline = None
            h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
            if h:
                try:
                    created, exe, cmdline = _created_at(k32, h), _image_path(k32, h), _command_line(ntdll, h)
                finally:
                    k32.CloseHandle(h)
            table[pid] = _Proc(pid, ppid, created, exe, cmdline)
        return table
    except Exception:  # noqa: BLE001
        return {}


def _open_same(k32: Any, proc: _Proc, access: int) -> Any:
    h = k32.OpenProcess(access | _PROCESS_QUERY_LIMITED_INFORMATION, False, proc.pid)
    if not h:
        return None
    if proc.created is None or _created_at(k32, h) != proc.created:
        k32.CloseHandle(h)
        return None
    return h


def _last_error() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return ctypes.get_last_error()


def _is_launcher(proc: _Proc) -> bool:
    exe = proc.exe or ""
    name = ntpath.basename(exe).lower()
    if name in _LAUNCHER_NAMES:
        return True
    venv = ntpath.dirname(ntpath.dirname(exe))
    return name in _VENV_LAUNCHER_NAMES and bool(venv) and os.path.isfile(os.path.join(venv, "pyvenv.cfg"))


def _staging_chain(pid: int, started: int | None) -> list[_Proc]:
    table = _process_table(ancestors_of=pid)
    root = table.get(pid) or _Proc(pid, 0, None, None, None)
    if started is not None:
        if root.created is not None and root.created != started:
            return []
        root = root._replace(created=started)
    chain = [root]
    seen = {pid}
    while (up := table.get(chain[-1].ppid)) is not None and up.pid not in seen:
        if not (_started_after(chain[-1], up) and _is_launcher(up)):
            break
        seen.add(up.pid)
        chain.append(up)
    return chain


def _open_staging(k32: Any, proc: _Proc) -> tuple[bool, Any]:
    h = k32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, proc.pid)
    if not h:
        return _last_error() == _ERROR_INVALID_PARAMETER, None
    created = _created_at(k32, h)
    if created is not None and proc.created is not None and created != proc.created:
        k32.CloseHandle(h)
        return True, None
    return False, h


def own_start_time() -> int | None:
    try:
        k32, _ = _win_api()
        return _created_at(k32, k32.GetCurrentProcess())
    except (OSError, AttributeError):
        return None


def _wait_for_exit(pid: int, timeout_s: float, started: int | None = None) -> str:
    return _wait_for_chain(_staging_chain(pid, started), timeout_s)


def _wait_for_chain(chain: list[_Proc], timeout_s: float, interval_s: float = 1.0) -> str:
    try:
        k32, _ = _win_api()
    except (OSError, AttributeError):
        return _UNCHECKED
    end = time.monotonic() + timeout_s
    for proc in chain:
        while True:
            gone, h = _open_staging(k32, proc)
            if h:
                try:
                    left_ms = int(max(0.0, end - time.monotonic()) * 1000)
                    gone = k32.WaitForSingleObject(h, left_ms) == _WAIT_OBJECT_0
                finally:
                    k32.CloseHandle(h)
            if gone:
                break
            if time.monotonic() >= end:
                return _STILL_RUNNING if h else _UNCHECKED
            time.sleep(interval_s)
    return ""


def _exit_watch(proc: _Proc) -> Callable[[], bool] | None:
    try:
        k32, _ = _win_api()
        h = _open_same(k32, proc, _SYNCHRONIZE)
    except (OSError, AttributeError):
        return None
    if h is None:
        return None
    return lambda: k32.WaitForSingleObject(h, 0) == _WAIT_OBJECT_0


def _terminate(proc: _Proc) -> bool:
    k32, _ = _win_api()
    h = _open_same(k32, proc, _PROCESS_TERMINATE | _SYNCHRONIZE)
    if h is None:
        still = _open_same(k32, proc, 0)
        if still is not None:
            k32.CloseHandle(still)
        return proc.created is not None and still is None
    try:
        k32.TerminateProcess(h, 1)
        return k32.WaitForSingleObject(h, _STOP_WAIT_MS) == _WAIT_OBJECT_0
    finally:
        k32.CloseHandle(h)


def _server_launcher(proc: _Proc) -> str | None:
    return _launcher_in(proc.cmdline) if proc.cmdline and "agnes" in proc.cmdline.lower() else None


def _launcher_in(cmdline: str, depth: int = 0) -> str | None:
    try:
        raw = shlex.split(cmdline, posix=False)
    except ValueError:
        return None
    tokens = [t.strip('"') for t in raw]
    i = next((i for i, t in enumerate(tokens) if ntpath.basename(t).lower() in _LAUNCHER_NAMES), None)
    if i is None:
        quoted = [t for r, t in zip(raw, tokens) if r.startswith('"') and " " in t]
        return next((x for t in quoted if depth < 2 and (x := _launcher_in(t, depth + 1))), None)
    rest, args = tokens[i + 1:], []
    while rest:
        arg = rest.pop(0)
        if arg == "--profile" and rest:
            rest.pop(0)
        elif not arg.startswith("--profile="):
            args.append(arg)
    return tokens[i] if args in (["mcp"], ["mcp", "serve"]) else None


def _started_after(child: _Proc, parent: _Proc) -> bool:
    return child.created is None or parent.created is None or parent.created <= child.created


def _session_host(table: dict[int, _Proc], proc: _Proc) -> _Proc | None:
    seen = {proc.pid}
    while True:
        parent = table.get(proc.ppid)
        if parent is None or parent.pid in seen or not _started_after(proc, parent):
            return None
        if _server_launcher(parent) is None:
            return parent
        seen.add(parent.pid)
        proc = parent


def _servers(table: dict[int, _Proc], venv: str, launcher: str | None) -> tuple[list[list[_Proc]], list[list[_Proc]]]:
    root = ntpath.normcase(ntpath.join(venv, ""))
    own = {ntpath.normcase(launcher)} if launcher else set()
    launchers = {pid: x for pid, p in table.items() if (x := _server_launcher(p)) is not None}
    members = {pid: table[pid] for pid in launchers}
    chains: dict[int, list[_Proc]] = {}
    for proc in members.values():
        top, seen = proc, {proc.pid}
        while (up := members.get(top.ppid)) is not None and up.pid not in seen and _started_after(top, up):
            seen.add(up.pid)
            top = up
        chains.setdefault(top.pid, []).append(proc)
    live: list[list[_Proc]] = []
    orphaned: list[list[_Proc]] = []
    for top_pid, chain in chains.items():
        paths = [ntpath.normcase(x) for p in chain for x in (p.exe, launchers[p.pid]) if x]
        if not any(x.startswith(root) or x in own for x in paths):
            continue
        chain.sort(key=lambda p: p.created or 0, reverse=True)
        (live if _session_host(table, members[top_pid]) is not None else orphaned).append(chain)
    return live, orphaned


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _stop_orphaned_servers(venv: str, launcher: str | None, config_dir: str) -> int:
    try:
        _, orphaned = _servers(_process_table(), venv, launcher)
        stopped = 0
        for chain in orphaned:
            results = [_terminate(p) for p in chain]
            stopped += all(results)
    except Exception as e:  # noqa: BLE001
        _log(config_dir, f"could not stop left-over agnes mcp servers: {type(e).__name__}: {e}")
        return 0
    if stopped:
        _log(config_dir, f"stopped {_plural(stopped, 'agnes mcp server')} left running by closed sessions")
    return stopped


def _held_reason(venv: str, launcher: str | None, stopped: int) -> str:
    try:
        table = _process_table()
        live, orphaned = _servers(table, venv, launcher)
        sessions = {host.pid for chain in live if (host := _session_host(table, chain[-1])) is not None}
    except Exception:  # noqa: BLE001
        live, orphaned, sessions = [], [], set()
    if live:
        held = f"held by {_plural(len(sessions) or len(live), 'open session')}"
    elif orphaned:
        held = f"held by {_plural(len(orphaned), 'left-over agnes mcp server')} that could not be stopped"
    else:
        held = "held by another program"
    return held + (f"; stopped {stopped} left over" if stopped else "")


def _move_aside(venv: str, aside: str, config_dir: str) -> tuple[bool, str]:
    deadline = time.monotonic() + max(0.0, _MOVE_BUDGET_S)
    launcher: str | None = None
    stopped = 0
    while True:
        if not _images_in_use(venv):
            try:
                os.rename(venv, aside)
                return True, ""
            except OSError:
                pass
        launcher = launcher or _launcher_path()
        swept = _stop_orphaned_servers(venv, launcher, config_dir)
        stopped += swept
        if swept:
            continue
        if time.monotonic() >= deadline:
            return False, _held_reason(venv, launcher, stopped)
        time.sleep(_INSTALL_BACKOFF_S + (time.monotonic() % 0.7))


def _restore(venv: str, aside: str) -> bool:
    try:
        shutil.rmtree(venv, ignore_errors=True)
        os.rename(aside, venv)
    except OSError:
        return False
    return True


def _venv_version(venv: str) -> str | None:
    prefix, suffix = _TOOL_PKG.replace("-", "_") + "-", ".dist-info"
    try:
        names = os.listdir(os.path.join(venv, "Lib", "site-packages"))
    except OSError:
        return None
    return next((n[len(prefix):-len(suffix)] for n in names if n.startswith(prefix) and n.endswith(suffix)), None)


def _put_back(venv: str, aside: str, config_dir: str, label: str) -> bool:
    if not _restore(venv, aside):
        _log(config_dir, f"{label}could not put the previous venv back from {aside}")
        return False
    ok, detail = _installed_version_ok(_venv_version(venv))
    if ok:
        _log(config_dir, f"{label}restored the previous venv; agnes {detail} runs")
    elif detail == _VERIFY_TIMED_OUT:
        _log(config_dir, f"{label}restored the previous venv; agnes did not answer --version in time")
    else:
        _log(config_dir, f"{label}put the previous venv back but it does not run: {detail}")
    return ok or detail == _VERIFY_TIMED_OUT


def _reinstall_reason(wheel: str) -> str:
    return ("the agnes CLI is broken and needs a reinstall: close every Claude session, "
            f"then run uv tool install --force {wheel}")


# Substrings in uv's stderr that mean "the tool venv is locked by another
# process right now" (a concurrent agnes/statusline holding the running
# python.exe). ONLY these are worth waiting out; any other uv failure won't fix
# itself, so we fail fast with the real message instead of burning the whole
# budget mislabeled as "locked" (which is what hid a bad staged-wheel filename).
_LOCK_HINTS = ("os error 5", "access is denied", "being used", " in use", "denied")


def _looks_like_lock(text: str) -> bool:
    t = (text or "").lower()
    return any(h in t for h in _LOCK_HINTS)


# Windows application control (Smart App Control / WDAC) refusing a binary it
# cannot verify, at LOAD time — `os error 4551`. Both artifacts of a uv tool
# install are unsigned: the generated `agnes.exe` trampoline and the
# interpreter uv downloads (#2342).
#
# Stdlib-only twin of `cli.win_app_control.is_app_control_block` /
# `block_reason`. That module cannot be imported here: this file runs from a
# temp copy OUTSIDE the tool venv and must hold no handle inside it (see the
# module docstring). `tests/test_win_app_control.py` pins both the marker
# tuple and the reason wording to the original.
_APP_CONTROL_WINERROR = 4551
_APP_CONTROL_MARKERS = ("error 4551", "errno 4551",
                        "application control policy has blocked")
_APP_CONTROL_DOC = 'docs/QUICKSTART.md → "Windows: Smart App Control blocks the CLI"'


def _looks_like_app_control(failure: object) -> bool:
    """True iff ``failure`` (an exception from a spawn, or another process's
    captured stderr) is an application-control block."""
    if failure is None:
        return False
    if getattr(failure, "winerror", None) == _APP_CONTROL_WINERROR:
        return True
    t = str(failure).lower()
    return any(m in t for m in _APP_CONTROL_MARKERS)


def _app_control_reason(binary: str | None = None) -> str:
    """One short line for ``upgrade_status.json`` (capped at 200 chars there),
    naming the block so the next non-quiet agnes command can explain it."""
    what = binary.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] if binary else ""
    return (f"windows application control blocked {what or 'the agnes binary'} "
            f"(os error 4551) — Smart App Control refuses unsigned binaries; "
            f"see {_APP_CONTROL_DOC}")


_UV_PROGRESS = re.compile(
    r"^(?:(?:Resolved|Prepared|Installed|Uninstalled|Audited|Downloading|Downloaded|Building|Built|Using) | [+~-] )")
_LOG_TAIL = 300
_REASON_LEN = 200
_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(AGNES_TOKEN|authorization|bearer)\b\s*[:=]?\s*\S+"),
    re.compile(r"(?i)[?&](token|access_token|sig|signature|api[_-]?key|key)=[^\s&]+"),
    re.compile(r"\b[A-Fa-f0-9]{64,}\b"),
    re.compile(r"(?<=://)[^\s/@]+(?=@)"),
]


def _scrub(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def output_tail(text: str, limit: int) -> str:
    lines = [x for x in _scrub(text or "").splitlines() if x.strip()]
    kept = [x for x in lines if not _UV_PROGRESS.match(x)] or lines
    tail = " | ".join(x.strip() for x in kept)
    return tail if len(tail) <= limit else "..." + tail[3 - limit:]


def _redact(reason: str) -> str:
    return _scrub(reason)[:_REASON_LEN]


def _install_failure(rc: int, err: str, note: str = "") -> str:
    head = f"windows deferred install failed rc={rc}{note}"
    tail = output_tail(err, _REASON_LEN - len(head) - 2)
    return head + (f": {tail}" if tail else "")


def _uv_install(wheel: str, *, python: str | None = None,
                config_dir: str | None = None,
                budget_s: float = _INSTALL_BUDGET_S,
                backoff_s: float = _INSTALL_BACKOFF_S) -> tuple[int, str]:
    """``uv tool install --force <wheel>`` (headless). Returns ``(0, "")`` on
    success, else ``(last rc, one-line reason)`` — the reason travels back to
    `run` so the recorded outcome can say WHAT failed, not just that it did.

    Retries ONLY while the failure looks like a Windows file lock — the venv
    being replaced is briefly held by a concurrent agnes process (a statusline
    render / another session). ANY other error (a bad wheel filename, uv
    missing, an application-control policy
    refusing the unsigned artifacts) FAILS FAST with the real stderr logged —
    retrying it would just waste the budget and, historically, get mislabeled
    as 'venv locked'."""
    pin = ["--python", python] if python else []
    deadline = time.monotonic() + max(0.0, budget_s)
    rc, err = 1, ""
    while True:
        try:
            p = subprocess.run(
                ["uv", "tool", "install", "--force", *pin, wheel],
                capture_output=True, text=True, creationflags=_NO_WINDOW, check=False,
            )
            rc, err = p.returncode, (p.stderr or "").strip()
        except OSError as e:
            rc, err = 1, str(e)
        if rc == 0:
            return 0, ""
        detail = output_tail(err, _LOG_TAIL)
        if _looks_like_app_control(err):
            if config_dir:
                _log(config_dir, f"uv install blocked by application control rc={rc}: {detail}")
            return rc, _app_control_reason()
        if not _looks_like_lock(err):
            if config_dir:
                _log(config_dir, f"uv install failed rc={rc}: {detail}")
            return rc, _install_failure(rc, err)
        if time.monotonic() >= deadline:
            if config_dir:
                _log(config_dir,
                     f"uv install gave up rc={rc} after ~{int(budget_s)}s (venv locked): {detail}")
            return rc, _install_failure(rc, err, " (venv locked)")
        # Jittered backoff so we don't beat in lockstep with a ~1 Hz statusline.
        time.sleep(backoff_s + (time.monotonic() % 0.7))


def _canonical_version(version: str) -> str:
    public, _, local = version.strip().lower().partition("+")
    release = [str(int(p)) if p.isdigit() else p for p in public.split(".")]
    while len(release) > 1 and release[-1] == "0":
        release.pop()
    parts = [str(int(p)) if p.isdigit() else p for p in local.split(".")] if local else []
    return ".".join(release) + ("+" + ".".join(parts) if parts else "")


def _same_version(actual: str, expected: str) -> bool:
    return bool(actual) and _canonical_version(actual) == _canonical_version(expected)


def _installed_version_ok(expected_version: str | None) -> tuple[bool, str]:
    """Run the freshly-installed agnes and confirm it boots and reports the
    expected version. Returns ``(ok, detail)`` — the same shape as
    ``cli.commands.self_upgrade._smoke_test_new_binary``, so a verify failure
    can name itself in the recorded outcome. Resolves the binary at the uv tool
    bin dir (not via PATH) when possible, and sets the recursion sentinel so
    its own update check is inert."""
    binp = ""
    try:
        out = subprocess.run(["uv", "tool", "dir", "--bin"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=_NO_WINDOW)
        if out.returncode == 0:
            binp = out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        binp = ""
    exe = os.path.join(binp, "agnes.exe") if binp else "agnes"
    env = {**os.environ, "AGNES_NO_UPDATE_CHECK": "1",
           "AGNES_SELF_UPGRADE_IN_PROGRESS": "1"}
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True,
                           timeout=30, env=env, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        # An application-control policy refusing the just-installed, unsigned
        # trampoline at LOAD lands here (`winerror == 4551`). The block is
        # invisible to the process it kills, so this spawn — from a process
        # that IS running — is the only place the deferred update can see it.
        if _looks_like_app_control(e):
            return False, _app_control_reason(exe)
        return False, f"verify spawn failed: {type(e).__name__}"
    if r.returncode != 0 and _looks_like_app_control(r.stderr or ""):
        # The trampoline started but the interpreter it loads was refused.
        return False, _app_control_reason(exe)
    # Exact match on the version TOKEN, not a substring: `expected in stdout`
    # would let "0.72.9" pass against a binary reporting "0.72.90" (or any
    # superstring), so a failed/partial swap could be scored as success and
    # skip rollback. `agnes --version` prints "agnes <version>", so the last
    # whitespace-delimited token is the version — mirrors the Mac smoke test
    # (`_smoke_test_new_binary`), minus the `packaging` dep this file forbids.
    tokens = (r.stdout or "").split()
    actual = tokens[-1] if tokens else ""
    matches = _same_version(actual, expected_version) if expected_version else tokens[:1] == ["agnes"]
    if r.returncode == 0 and matches:
        return True, actual
    tail = output_tail(r.stderr or "", 120)
    return False, (f"verify reported '{actual}' rc={r.returncode}, "
                   f"expected {expected_version or 'agnes <version>'}" + (f": {tail}" if tail else ""))


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _status_path(config_dir: str) -> str:
    return os.path.join(config_dir, "upgrade_status.json")


def _read_status(p: str) -> dict:
    try:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                return loaded
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_status(p: str, entry: dict) -> None:
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(entry, fh)
        os.replace(tmp, p)
    except OSError:
        pass


def _write_status(config_dir: str, *, success: bool, reason: str | None = None) -> None:
    """Mirror ``cli.upgrade_status.record_outcome`` from outside the venv:
    reset the failure counter on success, increment + record reason on
    failure.

    Read-modify-write: preserves every OTHER key already in the file,
    notably the pending "what's new" hint
    (``last_upgrade_from``/``last_upgrade_to``/``changelog_hint_shown``)
    ``cli/commands/self_upgrade.py::_spawn_windows_deferred_update`` stages
    there before spawning this helper. An earlier version of this function
    overwrote the whole file with only its own 3-4 keys, silently dropping
    that hint the moment the deferred install finished."""
    p = _status_path(config_dir)
    prior = _read_status(p)
    prior_failures = prior.get("consecutive_failures", 0)
    if not isinstance(prior_failures, int) or prior_failures < 0:
        prior_failures = 0
    entry = dict(prior)
    entry["last_attempt_ts"] = time.time()
    entry["last_outcome"] = "success" if success else "failure"
    entry["consecutive_failures"] = 0 if success else prior_failures + 1
    entry.pop("last_failure_reason", None)
    entry.pop("deferred_reason", None)
    if not success and reason:
        entry["last_failure_reason"] = _redact(reason)
    if success:
        # `warned_at_failures` (cli.upgrade_status.mark_warned) rides on the
        # PRIOR failure streak. A merged write leaves it in place unless
        # cleared here, so a later, entirely NEW streak that climbs back to
        # the same count as the old one silently skips its warning (`should_
        # warn`'s "already warned at this count" check sees the stale value
        # and matches) -- the analyst never finds out self-upgrade is failing
        # again. `cli.upgrade_status.record_outcome` doesn't carry this key
        # forward on success either; this mirrors that.
        entry.pop("warned_at_failures", None)
    _save_status(p, entry)


def _write_deferred(config_dir: str, expected_version: str, reason: str = "") -> None:
    p = _status_path(config_dir)
    entry = _read_status(p)
    entry["last_attempt_ts"] = time.time()
    entry["last_outcome"] = "deferred"
    entry.pop("deferred_reason", None)
    if reason:
        entry["deferred_reason"] = _redact(reason)
    if entry.get("last_upgrade_to") == expected_version and not entry.get("changelog_hint_shown"):
        for key in ("last_upgrade_from", "last_upgrade_to", "changelog_hint_shown"):
            entry.pop(key, None)
    _save_status(p, entry)


def _acquire_swap_lock(state_dir: str) -> io.BufferedWriter | None:
    try:
        fh = open(os.path.join(state_dir, "deferred-update.lock"), "wb")  # noqa: SIM115
    except OSError:
        return None
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _record_last_known_good(config_dir: str, wheel: str, version: str) -> None:
    """Record the just-installed (verified) wheel as the rollback artifact for
    the NEXT upgrade, matching the schema `cli.commands.self_upgrade` reads."""
    try:
        meta = {
            "version": version,
            "wheel_filename": os.path.basename(wheel),
            "sha256": _sha256(wheel),
        }
        with open(os.path.join(config_dir, "last_known_good.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(meta, fh)
    except OSError:
        pass


def _set_updating(config_dir: str) -> None:
    """Drop the "swap in progress" sentinel so `agnes statusline` steps aside."""
    try:
        with open(os.path.join(config_dir, _UPDATING_SENTINEL), "w",
                  encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%S"))
    except OSError:
        pass


def _clear_updating(config_dir: str) -> None:
    """Remove the sentinel. A crash instead leaves a stale one, which the
    statusline ignores past its TTL — so the status bar can never be wedged."""
    try:
        os.remove(os.path.join(config_dir, _UPDATING_SENTINEL))
    except OSError:
        pass


def run(parent_pid: int, staged_wheel: str, expected_version: str,
        config_dir: str, rollback_wheel: str | None = None,
        install_state_dir: str | None = None, mode: str = "",
        python: str = "", parent_started: int | None = None) -> int:
    """Full deferred-update flow. Returns process exit code (0 success)."""
    state_dir = install_state_dir or config_dir
    _log(config_dir, f"deferred update start: pid={parent_pid} wheel={staged_wheel} "
                     f"expect={expected_version} rollback={rollback_wheel or '-'}")

    # Ask short agnes commands (the statusline) to step aside for the swap, so
    # they aren't re-locking the venv `uv` is replacing on every render. Cleared
    # in `finally` — a crash leaves only a stale sentinel, ignored past its TTL.
    lock = _acquire_swap_lock(state_dir)
    if lock is None:
        _log(config_dir, "deferred: another deferred update holds the swap lock; staged wheel kept")
        _write_deferred(config_dir, expected_version)
        return _DEFERRED_RC
    try:
        blocker = _wait_for_exit(parent_pid, _WAIT_TIMEOUT_S, parent_started)
        if blocker:
            _log(config_dir, f"deferred after ~{int(_WAIT_TIMEOUT_S)}s: {blocker} (pid {parent_pid}); "
                             "left the install untouched, staged wheel kept")
            _write_deferred(config_dir, expected_version, blocker)
            return _DEFERRED_RC
        _set_updating(state_dir)
        if mode == "relocate":
            return _relocate(staged_wheel, expected_version, config_dir, state_dir, python)
        return _swap(staged_wheel, expected_version, config_dir, state_dir, rollback_wheel)
    finally:
        _clear_updating(state_dir)
        lock.close()


def _launcher_path() -> str | None:
    try:
        out = subprocess.run(["uv", "tool", "dir", "--bin"], capture_output=True, text=True,
                             timeout=10, creationflags=_NO_WINDOW, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return os.path.join(out.stdout.strip(), "agnes.exe")


def _relocate(staged_wheel: str, expected_version: str, config_dir: str,
              state_dir: str, python: str) -> int:
    venv = _venv_dir()
    aside = f"{venv}.old-{os.getpid()}" if venv and os.path.isdir(venv) else None
    moved, held = _move_aside(venv, aside, config_dir) if venv and aside else (True, "")
    if not moved:
        _log(config_dir, f"relocate: the agnes install at {venv} is in use ({held}); left it untouched, "
                         "staged wheel kept for the next session")
        _write_deferred(config_dir, expected_version, held)
        return _DEFERRED_RC
    launcher = _launcher_path()
    backup = f"{launcher}.relocate-backup" if launcher else None
    try:
        if launcher and backup and os.path.isfile(launcher):
            shutil.copyfile(launcher, backup)
        else:
            backup = None
    except OSError:
        backup = None
    rc, detail = _uv_install(staged_wheel, python=python or None, config_dir=config_dir)
    if rc == 0:
        ok, detail = _installed_version_ok(expected_version)
        if ok:
            _record_last_known_good(state_dir, staged_wheel, expected_version)
            _write_status(config_dir, success=True)
            _log(config_dir, f"SUCCESS: moved agnes {expected_version} out of the packaged app's folder")
            if backup:
                try:
                    os.remove(backup)
                except OSError:
                    pass
            if aside:
                shutil.rmtree(aside, ignore_errors=True)
            return 0
        _log(config_dir, f"relocate: verify failed: {detail}")
    if launcher and backup:
        try:
            shutil.copyfile(backup, launcher)
            os.remove(backup)
            _log(config_dir, "relocate: kept the previous launcher")
        except OSError as e:
            _log(config_dir, f"relocate: previous launcher left in place ({e})")
    if venv and aside:
        if not _put_back(venv, aside, config_dir, "relocate: ") and not _looks_like_app_control(detail):
            detail = _reinstall_reason(staged_wheel)
    _write_status(config_dir, success=False, reason=detail or f"windows relocation failed rc={rc}")
    return 2 if rc != 0 else 1


def _swap(staged_wheel: str, expected_version: str, config_dir: str,
          state_dir: str, rollback_wheel: str | None) -> int:
    venv = _venv_dir()
    if venv is None or not os.path.isdir(venv):
        _log(config_dir, f"deferred: no agnes tool venv at {venv}; staged wheel kept")
        _write_deferred(config_dir, expected_version)
        return _DEFERRED_RC
    aside = f"{venv}.old-{os.getpid()}"
    python = _venv_base_python(venv)
    moved, held = _move_aside(venv, aside, config_dir)
    if not moved:
        _log(config_dir, f"deferred: venv in use after ~{int(_MOVE_BUDGET_S)}s ({held}); "
                         "left it untouched, staged wheel kept for the next session")
        _write_deferred(config_dir, expected_version, held)
        return _DEFERRED_RC

    rc, detail = _uv_install(staged_wheel, python=python, config_dir=config_dir)
    if rc == 0:
        ok, detail = _installed_version_ok(expected_version)
        if ok:
            _record_last_known_good(state_dir, staged_wheel, expected_version)
            _write_status(config_dir, success=True)
            _log(config_dir, f"SUCCESS: installed {expected_version}")
            shutil.rmtree(aside, ignore_errors=True)
            return 0
        _log(config_dir, f"verify failed after install: {detail}")
        detail = detail or f"windows deferred: smoke failed for {expected_version}"
    else:
        _log(config_dir, f"install failed rc={rc} (see reason above)")
        detail = detail or f"windows deferred install failed rc={rc}"

    if not _put_back(venv, aside, config_dir, ""):
        if (rollback_wheel and os.path.exists(rollback_wheel)
                and _uv_install(rollback_wheel, python=python, config_dir=config_dir)[0] == 0):
            _log(config_dir, f"rolled back to {rollback_wheel}")
            shutil.rmtree(aside, ignore_errors=True)
        else:
            _log(config_dir, "could not restore the previous install")
            if not _looks_like_app_control(detail):
                detail = _reinstall_reason(staged_wheel)
    _write_status(config_dir, success=False, reason=detail)
    return 2 if rc != 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 4:
        return 64  # usage error
    pid, _, started = args[0].partition(":")
    parent_pid = int(pid)
    staged_wheel = args[1]
    expected_version = args[2]
    config_dir = args[3]
    rollback_wheel = args[4] if len(args) > 4 and args[4] else None
    install_state_dir = args[5] if len(args) > 5 and args[5] else config_dir
    mode = args[6] if len(args) > 6 else ""
    python = args[7] if len(args) > 7 else ""
    return run(parent_pid, staged_wheel, expected_version, config_dir, rollback_wheel, install_state_dir,
               mode, python, int(started) if started else None)


if __name__ == "__main__":
    raise SystemExit(main())
