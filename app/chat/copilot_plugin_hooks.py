from __future__ import annotations

import asyncio
import json
import os
import re
import signal
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COPILOT_HOOK_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "UserPromptSubmit", "SessionStart")
_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure"})
_CONTEXT_EVENTS = frozenset({"UserPromptSubmit", "SessionStart"})
_DEFAULT_TIMEOUT_SECONDS = 600.0
_OUTPUT_LIMIT = 100_000
_CONTEXT_LIMIT = 10_000
_SIMPLE_MATCHER = re.compile(r"[A-Za-z0-9_|]+")
_BLOCKED = "Blocked by a plugin hook"
_MAX_SETTINGS_HOOKS = 64


@dataclass(frozen=True)
class PluginHook:
    plugin: str
    root: Path
    event: str
    matcher: str
    command: str
    timeout: float


@dataclass(frozen=True)
class PluginHooks:
    hooks: tuple[PluginHook, ...] = ()
    skipped: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class HookOutcome:
    blocked: bool = False
    reason: str = ""
    context: str = ""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _inside(path: Path, base: Path) -> bool:
    return not path.is_symlink() and path.resolve().is_relative_to(base.resolve())


def marketplace_plugin_dirs(tree: Path) -> list[Path]:
    plugins = tree / "plugins"
    if not plugins.is_dir() or plugins.is_symlink():
        return []
    manifest = _read_json(tree / ".claude-plugin" / "marketplace.json")
    entries = manifest.get("plugins") if isinstance(manifest, dict) else None
    dirs: list[Path] = []
    for entry in entries if isinstance(entries, list) else []:
        source = entry.get("source") if isinstance(entry, dict) else None
        if not isinstance(source, str):
            continue
        path = tree / source
        if path.is_dir() and _inside(path, plugins) and path.resolve().parent == plugins.resolve() and path not in dirs:
            dirs.append(path)
    return dirs


def _hook_documents(root: Path) -> list[dict]:
    manifest = _read_json(root / ".claude-plugin" / "plugin.json")
    declared = manifest.get("hooks") if isinstance(manifest, dict) else None
    sources: list[Any] = [root / "hooks" / "hooks.json"]
    for entry in declared if isinstance(declared, list) else [declared]:
        if isinstance(entry, dict):
            sources.append(entry)
        elif isinstance(entry, str):
            path = root / entry
            sources.append(path / "hooks.json" if path.is_dir() else path)
    seen: set[Path] = set()
    documents = []
    for source in sources:
        if isinstance(source, Path):
            if not source.is_file() or not _inside(source, root) or source.resolve() in seen:
                continue
            seen.add(source.resolve())
            source = _read_json(source)
        events = source.get("hooks") if isinstance(source, dict) and isinstance(source.get("hooks"), dict) else source
        if isinstance(events, dict):
            documents.append(events)
    return documents


def _timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return _DEFAULT_TIMEOUT_SECONDS
    return float(value)


def plugin_hooks(root: Path, plugin: str, documents: list[dict] | None = None) -> tuple[list[PluginHook], list[str]]:
    hooks: list[PluginHook] = []
    skipped: list[str] = []
    for document in _hook_documents(root) if documents is None else documents:
        for event, groups in document.items():
            if not isinstance(groups, list) or not groups:
                continue
            if event not in COPILOT_HOOK_EVENTS:
                skipped.append(str(event))
                continue
            for group in groups:
                entries = group.get("hooks") if isinstance(group, dict) else None
                matcher = group.get("matcher") if isinstance(group, dict) else None
                for entry in entries if isinstance(entries, list) else []:
                    kind = entry.get("type") if isinstance(entry, dict) else None
                    command = entry.get("command") if isinstance(entry, dict) else None
                    if kind != "command" or not isinstance(command, str) or not command.strip():
                        skipped.append(f"{event} ({kind if isinstance(kind, str) else 'unknown'} hook)")
                        continue
                    hooks.append(
                        PluginHook(
                            plugin=plugin,
                            root=root,
                            event=event,
                            matcher=matcher if isinstance(matcher, str) else "",
                            command=command,
                            timeout=_timeout(entry.get("timeout")),
                        )
                    )
    return hooks, sorted(set(skipped))


def load_plugin_hooks(workdir: Path) -> PluginHooks:
    from app.chat.copilot_instructions import settings_hook_documents
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR

    hooks, unsupported = plugin_hooks(workdir, "settings", settings_hook_documents(workdir))
    if len(hooks) > _MAX_SETTINGS_HOOKS:
        unsupported.append(f"{len(hooks) - _MAX_SETTINGS_HOOKS} hooks over the limit of {_MAX_SETTINGS_HOOKS}")
        hooks = hooks[:_MAX_SETTINGS_HOOKS]
    skipped: dict[str, tuple[str, ...]] = {"settings": tuple(unsupported)} if unsupported else {}
    for root in marketplace_plugin_dirs(workdir / MARKETPLACE_TREE_SUBDIR):
        found, unsupported = plugin_hooks(root, root.name)
        hooks.extend(found)
        if unsupported:
            skipped[root.name] = tuple(unsupported)
    return PluginHooks(tuple(hooks), skipped)


def matches(matcher: str, target: str | None) -> bool:
    if target is None or matcher in ("", "*"):
        return True
    if _SIMPLE_MATCHER.fullmatch(matcher):
        return target in (part.strip() for part in matcher.split("|"))
    try:
        return re.search(matcher, target) is not None
    except re.error:
        return False


async def _drain(stream: asyncio.StreamReader | None, sink: bytearray) -> None:
    if stream is None:
        return
    while chunk := await stream.read(8192):
        if len(sink) < _OUTPUT_LIMIT:
            sink.extend(chunk[: _OUTPUT_LIMIT - len(sink)])


_REAPING: set[asyncio.Task] = set()


def _kill(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _reap(proc: asyncio.subprocess.Process) -> None:
    _kill(proc)
    if proc.returncode is None:
        task = asyncio.get_running_loop().create_task(proc.wait())
        _REAPING.add(task)
        task.add_done_callback(_REAPING.discard)


async def _feed(proc: asyncio.subprocess.Process, payload: bytes) -> None:
    if proc.stdin is None:
        return
    try:
        proc.stdin.write(payload)
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        proc.stdin.close()


async def run_command(
    hook: PluginHook,
    payload: dict,
    workdir: Path,
    tracked: set[asyncio.subprocess.Process] | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[int | None, str, str]:
    env = {**os.environ, **(extra_env or {}), "CLAUDE_PROJECT_DIR": str(workdir), "CLAUDE_PLUGIN_ROOT": str(hook.root)}
    proc = await asyncio.create_subprocess_exec(
        "bash",
        "-c",
        hook.command,
        cwd=workdir,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    processes = tracked if tracked is not None else set()
    processes.add(proc)
    out, err = bytearray(), bytearray()
    try:
        async with asyncio.timeout(hook.timeout):
            await asyncio.gather(
                _feed(proc, json.dumps(payload).encode()), _drain(proc.stdout, out), _drain(proc.stderr, err)
            )
            await proc.wait()
    except TimeoutError:
        _reap(proc)
        return None, "", ""
    except BaseException:
        _reap(proc)
        raise
    finally:
        processes.discard(proc)
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def interpret(event: str, code: int | None, stdout: str, stderr: str) -> HookOutcome:
    if code == 2:
        if event in ("PreToolUse", "UserPromptSubmit"):
            return HookOutcome(blocked=True, reason=_text(stderr) or _BLOCKED)
        return HookOutcome(context=_text(stderr) if event in _TOOL_EVENTS else "")
    if code != 0:
        return HookOutcome()
    try:
        data = json.loads(stdout) if stdout.strip().startswith("{") else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return HookOutcome(context=_text(stdout) if event in _CONTEXT_EVENTS else "")
    specific = data.get("hookSpecificOutput")
    specific = specific if isinstance(specific, dict) else {}
    context = _text(specific.get("additionalContext"))
    if event == "PreToolUse":
        decision = specific.get("permissionDecision") or {"block": "deny"}.get(str(data.get("decision")))
        if decision == "deny" or data.get("continue") is False:
            reason = _text(specific.get("permissionDecisionReason")) or _text(data.get("reason"))
            return HookOutcome(blocked=True, reason=reason or _text(data.get("stopReason")) or _BLOCKED)
        return HookOutcome(context=context)
    if event == "UserPromptSubmit" and (data.get("decision") == "block" or data.get("continue") is False):
        return HookOutcome(blocked=True, reason=_text(data.get("reason")) or _text(data.get("stopReason")) or _BLOCKED)
    if event in ("PostToolUse", "PostToolUseFailure") and data.get("decision") == "block":
        context = "\n".join(part for part in (_text(data.get("reason")), context) if part)
    return HookOutcome(context=context)


def combine(outcomes: Iterable[HookOutcome]) -> HookOutcome:
    collected = list(outcomes)
    reasons = [outcome.reason for outcome in collected if outcome.blocked]
    context = "\n\n".join(outcome.context for outcome in collected if outcome.context)
    return HookOutcome(blocked=bool(reasons), reason="\n".join(reasons), context=context[:_CONTEXT_LIMIT])


class PluginHookRunner:
    def __init__(
        self,
        workdir: Path,
        hooks: PluginHooks | None = None,
        processes: set[asyncio.subprocess.Process] | None = None,
    ):
        self.workdir = workdir
        self.hooks = hooks or PluginHooks()
        self.processes = processes if processes is not None else set()

    async def cleanup(self) -> None:
        running = tuple(self.processes)
        for proc in running:
            _kill(proc)
        if running:
            with suppress(TimeoutError):
                async with asyncio.timeout(5):
                    await asyncio.gather(*(proc.wait() for proc in running), return_exceptions=True)

    def events(self) -> frozenset[str]:
        return frozenset(hook.event for hook in self.hooks.hooks)

    async def run(self, event: str, target: str | None, fields: dict, env: dict[str, str] | None = None) -> HookOutcome:
        selected: dict[tuple[str, str], PluginHook] = {}
        for hook in self.hooks.hooks:
            if hook.event == event and matches(hook.matcher, target):
                selected.setdefault((str(hook.root), hook.command), hook)
        if not selected:
            return HookOutcome()
        payload = {
            "session_id": "",
            "transcript_path": "",
            "cwd": str(self.workdir),
            "permission_mode": "bypassPermissions",
            "hook_event_name": event,
            **fields,
        }
        results = await asyncio.gather(
            *(run_command(hook, payload, self.workdir, self.processes, env) for hook in selected.values()),
            return_exceptions=True,
        )
        outcomes = []
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                continue
            outcomes.append(interpret(event, *result))
        return combine(outcomes)
