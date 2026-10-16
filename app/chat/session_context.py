from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.chat.memory_rules import RULES_SUBDIR

logger = logging.getLogger(__name__)


def _data_overview_arcname() -> str:
    from app.chat.data_overview import DATA_OVERVIEW_FILENAME

    return f"{RULES_SUBDIR}/{DATA_OVERVIEW_FILENAME}"


def _data_overview_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_data_overview"))


def _overview_user(user_email: str, conn: Any) -> dict[str, Any] | None:
    from app.chat.workspace_prompt import resolve_prompt_user

    return resolve_prompt_user(user_email, conn)


def _gather_overview_inputs(user: dict[str, Any], conn: Any, *, as_of: Any) -> Any:
    from app.chat.data_overview_source import gather_overview_inputs

    return gather_overview_inputs(user, conn, as_of=as_of)


def _semantic_rows_for(user: dict[str, Any], conn: Any) -> list[dict[str, Any]]:
    from app.api.semantic_models import _accessible_valid_rows

    return _accessible_valid_rows(user, conn)


def _render_semantic_cache(rows: list[dict[str, Any]], *, generated_at: str) -> dict[str, str]:
    from src.semantic.cache_render import render_semantic_cache

    return render_semantic_cache(rows, generated_at=generated_at)


_SEMANTIC_ARC_PREFIX = "semantic/"


def _semantic_members(user: dict[str, Any], conn: Any, started_at: Any) -> dict[str, bytes]:
    stamp = started_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    out: dict[str, bytes] = {}
    for relpath, text in _render_semantic_cache(_semantic_rows_for(user, conn), generated_at=stamp).items():
        if relpath.startswith("/") or any(part in ("", ".", "..") for part in relpath.split("/")):
            logger.warning("session context: dropped a semantic cache path that escapes its directory")
            continue
        out[f"{_SEMANTIC_ARC_PREFIX}{relpath}"] = text.encode("utf-8")
    return out


def _data_overview_members(session: Any, conn: Any = None, owner: dict[str, Any] | None = None) -> dict[str, bytes]:
    if not _data_overview_enabled():
        return {}
    if session is None or getattr(session, "is_co_session", False):
        return {}
    user_email = getattr(session, "user_email", None)
    started_at = getattr(session, "started_at", None)
    if not user_email or started_at is None:
        return {}
    if getattr(session, "agent_id", None):
        if owner is None:
            return {}
        from app.chat.session_identity import content_principal, narrows_the_caller

        principal = content_principal(session, owner)
        if principal is None or narrows_the_caller(principal, owner):
            return {}
    try:
        user = _overview_user(user_email, conn)
        if user is None:
            return {}
        inputs = _gather_overview_inputs(user, conn, as_of=started_at)
        if inputs is None:
            return {}
    except Exception:
        logger.exception("session context: data overview failed")
        return {}
    try:
        semantic = _semantic_members(user, conn, started_at)
    except Exception:
        logger.exception("session context: semantic cache files failed")
        semantic = {}
    packed = {name.split("/", 2)[1] for name in semantic}
    try:
        import dataclasses

        from app.chat.data_overview import render_data_overview

        text = render_data_overview(
            dataclasses.replace(inputs, models=tuple(m for m in inputs.models if m.slug in packed))
        )
    except Exception:
        logger.exception("session context: data overview failed")
        return {}
    if not text:
        return {}
    return {_data_overview_arcname(): text.encode("utf-8"), **semantic}


def _paths_without_replaced_semantic(paths: dict[str, Path], members: dict[str, bytes]) -> dict[str, Path]:
    replaced = {name.split("/", 2)[1] for name in members if name.startswith(_SEMANTIC_ARC_PREFIX)}
    return {
        name: path
        for name, path in paths.items()
        if not (name.startswith(_SEMANTIC_ARC_PREFIX) and name.split("/", 2)[1] in replaced)
    }


def _user_memory_arcname() -> str:
    from app.chat.user_memory_rules import USER_MEMORY_FILENAME

    return f"{RULES_SUBDIR}/{USER_MEMORY_FILENAME}"


def _chat_user_memory_available() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return chat_user_memory_available()


def _agent_row(agent_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id)


def _as_utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _active_notes_in_budget(agent: dict[str, Any], session: Any) -> list[dict[str, Any]]:
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS, memory_reader_ids, memory_visible_to, select_in_budget
    from src.repositories import agent_memories_repo
    from src.sharepoint_access.manifest import readable_agent_memories, reader_scopes

    readers = memory_reader_ids(session)
    notes = [
        note
        for note in agent_memories_repo().list_active(agent["id"])
        if memory_visible_to(note, agent.get("owner_user_id"), readers)
    ]
    notes = readable_agent_memories(reader_scopes(readers), notes)
    as_of = getattr(session, "started_at", None)
    if as_of is not None:
        cutoff = _as_utc(as_of)
        notes = [note for note in notes if note.get("activated_at") is None or _as_utc(note["activated_at"]) <= cutoff]
    in_budget, _shadowed = select_in_budget(notes, _MEMORY_BUDGET_CHARS)
    return in_budget


def _user_memory_agent(session: Any, owner: dict[str, Any] | None) -> dict[str, Any] | None:
    from app.chat.user_memory import session_agent_in_scope

    if not _chat_user_memory_available():
        return None
    agent_id = getattr(session, "agent_id", None)
    if session is None or not agent_id:
        return None
    try:
        agent = _agent_row(agent_id)
    except Exception:
        logger.exception("session context: user memory agent lookup failed")
        return None
    if not session_agent_in_scope(session, agent, owner.get("id") if owner else None):
        return None
    return agent


def _user_memory_members(session: Any, agent: dict[str, Any]) -> dict[str, bytes]:
    from app.chat.user_memory import memory_on_for

    if not memory_on_for(session, agent):
        return {}
    from app.services.memory_auto_default_notify import notify_memory_auto_default

    notify_memory_auto_default(agent)
    try:
        from app.chat.user_memory_rules import render_user_memory_rules

        text = render_user_memory_rules(
            _active_notes_in_budget(agent, session), write_mode=agent.get("memory_write_mode") or "propose"
        )
    except Exception:
        logger.exception("session context: user memory rule file failed")
        return {}
    return {_user_memory_arcname(): text.encode("utf-8")}


def _materialize_prompt_links(session_dir: Path, workspace: Path | None) -> None:
    if workspace is None:
        return
    root = workspace.resolve()
    for name in ("CLAUDE.md", "CLAUDE.local.md"):
        target = session_dir / name
        if not target.is_symlink():
            continue
        if target.resolve() != root / name:
            raise ValueError("Session prompt link does not match the expected workspace file")
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise ValueError("Workspace prompt must be a regular file")
                content = source.read(128 * 1024 + 1)
                if len(content) > 128 * 1024:
                    raise ValueError("Workspace prompt size limit exceeded")
        finally:
            os.close(directory)
        with tempfile.NamedTemporaryFile(dir=session_dir, prefix=".prompt-", delete=False) as staged:
            temporary = Path(staged.name)
            staged.write(content)
        try:
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def _copy_context_directory(directory: int, destination: int, budget: list[int], depth: int = 0) -> None:
    if depth > 32:
        raise ValueError("Marketplace directory depth limit exceeded")
    with os.scandir(directory) as entries:
        for entry in entries:
            budget[0] += 1
            if budget[0] > 10000:
                raise ValueError("Marketplace file count limit exceeded")
            descriptor = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                mode = os.fstat(descriptor).st_mode
                if stat.S_ISDIR(mode):
                    os.mkdir(entry.name, dir_fd=destination)
                    child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=destination)
                    try:
                        _copy_context_directory(descriptor, child, budget, depth + 1)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(mode):
                    with os.fdopen(descriptor, "rb", closefd=False) as stream:
                        content = stream.read(16 * 1024 * 1024 + 1)
                    budget[1] += len(content)
                    if len(content) > 16 * 1024 * 1024 or budget[1] > 128 * 1024 * 1024:
                        raise ValueError("Marketplace content size limit exceeded")
                    output = os.open(
                        entry.name,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        mode & 0o777,
                        dir_fd=destination,
                    )
                    with os.fdopen(output, "wb") as stream:
                        stream.write(content)
                else:
                    raise ValueError("Marketplace entries must be regular files or directories")
            finally:
                os.close(descriptor)


def refresh_session_marketplace(session_dir: Path, workspace: Path) -> None:
    from contextlib import ExitStack
    from uuid import uuid4

    from app.chat.marketplace_payload import MARKETPLACE_NAME, MARKETPLACE_TREE_SUBDIR

    target_parent = session_dir / ".claude"
    target = session_dir / MARKETPLACE_TREE_SUBDIR
    with ExitStack() as stack:
        descriptors = []
        for path in (workspace / ".claude", target_parent):
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, descriptor)
            descriptors.append(descriptor)

        def settings(directory: int) -> dict:
            try:
                descriptor = os.open("settings.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                return {}
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("Marketplace settings must be a regular file")
                content = stream.read(128 * 1024 + 1)
            if len(content) > 128 * 1024:
                raise ValueError("Marketplace settings size limit exceeded")
            result = json.loads(content)
            if not isinstance(result, dict) or not isinstance(result.get("enabledPlugins", {}), dict):
                raise TypeError("Marketplace settings must be an object")
            return result

        source_settings, target_settings = (settings(descriptor) for descriptor in descriptors)
        suffix = f"@{MARKETPLACE_NAME}"
        enabled = {
            name: value
            for name, value in target_settings.get("enabledPlugins", {}).items()
            if not name.endswith(suffix)
        }
        enabled.update(
            (name, value) for name, value in source_settings.get("enabledPlugins", {}).items() if name.endswith(suffix)
        )
        target_settings["enabledPlugins"] = enabled
        try:
            target_mode = os.stat(target.name, dir_fd=descriptors[1], follow_symlinks=False).st_mode
        except FileNotFoundError:
            target_mode = None
        if target_mode is not None and not stat.S_ISDIR(target_mode):
            raise ValueError("Session marketplace must not be a symbolic link")
        budget = [0, 0]

        staging_name = f".marketplace-{uuid4().hex}"
        os.mkdir(staging_name, mode=0o700, dir_fd=descriptors[1])
        staging = os.open(staging_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptors[1])
        try:
            try:
                source = os.open(target.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptors[0])
            except FileNotFoundError:
                source = None
            if source is not None:
                try:
                    os.mkdir("tree", dir_fd=staging)
                    tree = os.open("tree", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=staging)
                    try:
                        _copy_context_directory(source, tree, budget)
                    finally:
                        os.close(tree)
                finally:
                    os.close(source)
            output = os.open(
                "settings.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=staging
            )
            with os.fdopen(output, "w", encoding="utf-8") as stream:
                json.dump(target_settings, stream)
            if target_mode is not None:
                shutil.rmtree(target.name, dir_fd=descriptors[1])
            if source is not None:
                os.replace("tree", target.name, src_dir_fd=staging, dst_dir_fd=descriptors[1])
            os.replace("settings.json", "settings.json", src_dir_fd=staging, dst_dir_fd=descriptors[1])
        finally:
            os.close(staging)
            shutil.rmtree(staging_name, dir_fd=descriptors[1])


def refresh_ephemeral_session_context(session_dir: Path, template: Path, allowed: frozenset[str]) -> None:
    from contextlib import ExitStack, contextmanager
    from uuid import uuid4

    from app.chat.agent_profile import PERIOD_BOUND_RAILS

    @contextmanager
    def directory(parent: int, parts: tuple[str, ...], *, create: bool = False):
        with ExitStack() as paths:
            current = parent
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, dir_fd=current)
                    except FileExistsError:
                        pass
                current = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                paths.callback(os.close, current)
            yield current

    with ExitStack() as stack:
        root = os.open(session_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, root)
        claude = os.open(".claude", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
        stack.callback(os.close, claude)
        skills = os.open("skills", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=claude)
        stack.callback(os.close, skills)
        try:
            source = os.open(template / ".claude" / "skills", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            source = None
        names = []
        if source is not None:
            stack.callback(os.close, source)
            with os.scandir(source) as entries:
                first = sorted(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
            for name in first:
                with directory(source, (name,)) as parent:
                    try:
                        mode = os.stat("SKILL.md", dir_fd=parent, follow_symlinks=False).st_mode
                    except FileNotFoundError:
                        mode = None
                    if mode is not None and stat.S_ISREG(mode):
                        names.append((name,))
                    else:
                        with os.scandir(parent) as entries:
                            names.extend((name, entry.name) for entry in entries if entry.is_dir(follow_symlinks=False))
                if len(names) > 10000:
                    raise ValueError("Co-session template skill count limit exceeded")
        names.sort()
        for parts in names:
            try:
                with directory(skills, parts[:-1]) as parent:
                    mode = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False).st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(mode):
                raise ValueError("Co-session template skills must be directories")
        staging_name = f".context-{uuid4().hex}"
        os.mkdir(staging_name, mode=0o700, dir_fd=root)
        staging = os.open(staging_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
        try:
            budget = [0, 0]
            for index, parts in enumerate(names):
                if "/".join(parts) not in allowed:
                    continue
                with directory(source, parts) as incoming:
                    os.mkdir(str(index), dir_fd=staging)
                    with directory(staging, (str(index),)) as destination:
                        _copy_context_directory(incoming, destination, budget)
            output = os.open("CLAUDE.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=staging)
            with os.fdopen(output, "w", encoding="utf-8") as stream:
                stream.write("# Co-drive session\n" + PERIOD_BOUND_RAILS)
            for index, parts in enumerate(names):
                selected = "/".join(parts) in allowed
                try:
                    with directory(skills, parts[:-1], create=selected) as parent:
                        try:
                            shutil.rmtree(parts[-1], dir_fd=parent)
                        except FileNotFoundError:
                            pass
                        if selected:
                            os.replace(str(index), parts[-1], src_dir_fd=staging, dst_dir_fd=parent)
                except FileNotFoundError:
                    if selected:
                        raise
            os.replace("CLAUDE.md", "CLAUDE.md", src_dir_fd=staging, dst_dir_fd=root)
        finally:
            os.close(staging)
            shutil.rmtree(staging_name, dir_fd=root)


def materialize_session_context(
    session: Any,
    session_dir: Path,
    *,
    workspace: Path | None = None,
    conn: Any = None,
    exclude_marketplace: bool = False,
) -> None:
    _materialize_prompt_links(session_dir, workspace)
    members: dict[str, bytes] = {}
    if not getattr(session, "is_co_session", False) and not getattr(session, "profile", None):
        try:
            owner = _overview_user(session.user_email, conn)
        except Exception:
            logger.exception("session context: caller lookup failed")
            owner = None
        members.update(_memory_rule_members(session, conn, owner))
        members.update(_data_overview_members(session, conn, owner))
        agent = _user_memory_agent(session, owner)
        if agent is not None:
            members.update(_user_memory_members(session, agent))
    claude_dir = session_dir / ".claude"
    shared = claude_dir.is_symlink()
    if shared:
        claude_dir.unlink()
    if (
        (shared or (exclude_marketplace and not claude_dir.exists()))
        and workspace is not None
        and (workspace / ".claude").is_dir()
    ):
        source = workspace / ".claude"
        ignored = lambda root, names: {"agnes-marketplace"} if exclude_marketplace and Path(root) == source else set()
        shutil.copytree(source, claude_dir, symlinks=True, ignore=ignored)
    claude_dir.mkdir(parents=True, exist_ok=True)
    rules_dir = claude_dir / "rules"
    if rules_dir.is_symlink():
        rules_dir.unlink()
    rules_dir.mkdir(exist_ok=True)
    if not getattr(session, "profile", None):
        from src.memory_rules import write_rule_files

        rules = {
            Path(name).name: data.decode("utf-8")
            for name, data in members.items()
            if name.startswith(f"{RULES_SUBDIR}/km_")
        }
        write_rule_files(rules_dir, rules)
    for name in (_data_overview_arcname(), _user_memory_arcname()):
        path = session_dir / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    semantic = session_dir / "semantic"
    if semantic.is_symlink():
        semantic.unlink()
    elif semantic.exists():
        shutil.rmtree(semantic)
    for name, data in members.items():
        if name.startswith(f"{RULES_SUBDIR}/km_"):
            continue
        path = session_dir / name
        if not path.resolve().is_relative_to(session_dir.resolve()):
            raise ValueError("session context path escapes session directory")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_bytes(data)


def _memory_rule_members(session: Any, conn: Any = None, owner: dict[str, Any] | None = None) -> dict[str, bytes]:
    if session is None or getattr(session, "is_co_session", False):
        return {}
    user_email = getattr(session, "user_email", None)
    if not user_email:
        return {}
    from app.chat.memory_rules import RULES_SUBDIR, render_check_session_rules, render_memory_rule_files
    from app.chat.session_identity import content_principal, narrows_the_caller

    check_files = render_check_session_rules(session)
    if check_files is not None:
        return {f"{RULES_SUBDIR}/{name}": text.encode("utf-8") for name, text in check_files.items()}
    principal = None
    if getattr(session, "agent_id", None):
        if owner is None:
            return {}
        principal = content_principal(session, owner)
        if not narrows_the_caller(principal, owner):
            principal = None
        elif principal is None:
            return {}
    files = render_memory_rule_files(
        user_email, principal=principal, conn=conn, now=getattr(session, "started_at", None)
    )
    if files:
        from app.chat.memory_rules import record_session_memory_delivery

        record_session_memory_delivery(session, owner=owner)
    return {f"{RULES_SUBDIR}/{name}": text.encode("utf-8") for name, text in (files or {}).items()}
