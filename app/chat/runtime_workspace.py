from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tarfile
from pathlib import Path, PurePosixPath
from uuid import uuid4


class WorkspaceTransferError(RuntimeError):
    pass


def _root(chat_id: str) -> Path:
    from app.chat.types import validate_chat_session_id
    from app.utils import get_data_dir

    validate_chat_session_id(chat_id)
    root = get_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    for part in ("chat_runtime", chat_id):
        root = root / part
        if root.is_symlink():
            raise WorkspaceTransferError("Runtime transfer directory must not be a symbolic link")
        root.mkdir(mode=0o700, exist_ok=True)
    return root


def _relative(name: str) -> str:
    path = PurePosixPath(name)
    if (
        not name
        or path.is_absolute()
        or "\\" in name
        or "\x00" in name
        or any(p in {"", ".", ".."} for p in name.split("/"))
    ):
        raise WorkspaceTransferError("Invalid workspace transfer path")
    return path.as_posix()


def workspace_dir(session) -> Path:
    from app.chat.workdir import session_dir_for
    from app.utils import get_data_dir

    if getattr(session, "is_co_session", False):
        return get_data_dir() / "ephemeral_sessions" / session.id
    if getattr(session, "channel_thread_id", None):
        return get_data_dir() / "channel_sessions" / session.id
    from app.chat.action_mode import is_action_mode_session

    if is_action_mode_session(session):
        return get_data_dir() / "action_sessions" / session.id
    return session_dir_for(session.user_email, session.id)


def revision(repo, session) -> str:
    from app.chat.runtime_handoff import history_archive

    return hashlib.sha256(history_archive(repo, session).encode()).hexdigest()


def _capture_history(repo, session) -> tuple[str, str | None, int]:
    from app.chat.runtime_handoff import full_history_markdown, history_messages

    messages = history_messages(repo, session)
    digest = hashlib.sha256(full_history_markdown(messages).encode()).hexdigest()
    return digest, messages[-1].id if messages else None, len(messages)


def prepared_revision(repo, session) -> str:
    from app.chat.runtime_handoff import engine_chat_key, full_history_markdown, history_messages

    try:
        path = _root(session.id) / "workspace.json"
        if path.is_symlink():
            raise WorkspaceTransferError("Workspace manifest must not be a symbolic link")
        manifest = json.loads(path.read_text())
        if manifest.get("source_engine_key") != engine_chat_key(session.id):
            raise WorkspaceTransferError("Snapshot belongs to an earlier runtime period; prepare a fresh export")
        if "history_cursor" not in manifest:
            current = revision(repo, session)
            if manifest["revision"] != current:
                raise WorkspaceTransferError("Conversation changed after export; prepare the runtime switch again")
            return current
        count = manifest["history_count"]
        cursor = manifest["history_cursor"]
        if (
            type(count) is not int
            or count < 0
            or (count == 0 and cursor is not None)
            or (count > 0 and not isinstance(cursor, str))
        ):
            raise WorkspaceTransferError("Invalid exported history boundary")
        messages = history_messages(repo, session)
        prefix = messages[:count]
        if len(prefix) != count or (prefix and prefix[-1].id != cursor):
            raise WorkspaceTransferError("Exported conversation history is no longer intact")
        digest = hashlib.sha256(full_history_markdown(prefix).encode()).hexdigest()
        if digest != manifest["revision"]:
            raise WorkspaceTransferError("Exported conversation history changed; prepare a fresh export")
        if any(message.role != "user" for message in messages[count:]):
            raise WorkspaceTransferError("Conversation continued after export; prepare a fresh export")
        return digest
    except (OSError, KeyError, ValueError, TypeError) as exc:
        raise WorkspaceTransferError("A verified workspace export with intact history is required") from exc


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_workspace(
    chat_id: str,
    files: dict[str, bytes],
    *,
    revision: str,
    modes: dict[str, int] | None = None,
    directories: dict[str, int] | None = None,
    history_cursor: str | None = None,
    history_count: int | None = None,
    replace_existing: bool = True,
) -> None:
    root = _root(chat_id)
    generation = f"workspace-{uuid4().hex}"
    staging = root / generation
    normalized = {_relative(name): data for name, data in files.items()}
    directory_modes = {_relative(name): int(mode) & 0o777 for name, mode in (directories or {}).items()}
    staging.mkdir(mode=0o700)
    from app.chat.runtime_handoff import engine_chat_key

    manifest = {
        "revision": revision,
        "source_engine_key": engine_chat_key(chat_id),
        "directory": generation,
        "files": {},
        "modes": {},
        "directories": directory_modes,
    }
    if history_count is not None:
        manifest.update(history_cursor=history_cursor, history_count=history_count)
    for name in directory_modes:
        (staging / name).mkdir(parents=True, exist_ok=True)
    for name, data in normalized.items():
        path = staging / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        manifest["files"][name] = hashlib.sha256(data).hexdigest()
        manifest["modes"][name] = (modes or {}).get(name, 0o644) & 0o777
    for directory, _, _ in os.walk(staging, topdown=False):
        _sync_directory(Path(directory))
    temporary = root / f".workspace-{uuid4().hex}.json"
    with temporary.open("x") as stream:
        json.dump(manifest, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    if replace_existing:
        temporary.replace(root / "workspace.json")
    else:
        try:
            os.link(temporary, root / "workspace.json")
        except FileExistsError as exc:
            shutil.rmtree(staging)
            raise WorkspaceTransferError("Workspace is already prepared; background imports never replace it") from exc
        finally:
            temporary.unlink(missing_ok=True)
    _sync_directory(root)


def prepared(chat_id: str) -> bool:
    return (_root(chat_id) / "workspace.json").is_file()


def _load_snapshot(chat_id: str, *, revision: str) -> tuple[dict[str, bytes], dict[str, int], dict[str, int]]:
    root = _root(chat_id)
    try:
        manifest_path = root / "workspace.json"
        if manifest_path.is_symlink():
            raise WorkspaceTransferError("Workspace manifest must not be a symbolic link")
        manifest = json.loads(manifest_path.read_text())
        if manifest["revision"] != revision:
            raise WorkspaceTransferError("Conversation changed after export; prepare the runtime switch again")
        from app.chat.runtime_handoff import engine_chat_key

        if manifest.get("source_engine_key") != engine_chat_key(chat_id):
            raise WorkspaceTransferError("Snapshot belongs to an earlier runtime period; prepare a fresh export")
        directory = _relative(manifest["directory"])
        if "/" in directory or not directory.startswith("workspace-"):
            raise WorkspaceTransferError("Invalid workspace snapshot")
        source = root / directory
        if source.is_symlink():
            raise WorkspaceTransferError("Workspace snapshot must not be a symbolic link")
        result = {}
        modes = {}
        for name, digest in manifest["files"].items():
            name = _relative(name)
            path = source / name
            if any(
                part.is_symlink() for part in (path, *path.parents) if part != source and source in part.parents
            ) or not path.resolve().is_relative_to(source.resolve()):
                raise WorkspaceTransferError("Invalid workspace snapshot path")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise WorkspaceTransferError("Workspace snapshot checksum mismatch")
            result[name] = data
            modes[name] = int(manifest.get("modes", {}).get(name, 0o644)) & 0o777
        directory_modes = {}
        for name, mode in manifest.get("directories", {}).items():
            name = _relative(name)
            path = source / name
            if (
                not path.is_dir()
                or any(part.is_symlink() for part in (path, *path.parents) if part != source and source in part.parents)
                or not path.resolve().is_relative_to(source.resolve())
            ):
                raise WorkspaceTransferError("Invalid workspace snapshot directory")
            directory_modes[name] = int(mode) & 0o777
        return result, modes, directory_modes
    except (OSError, KeyError, ValueError, TypeError) as exc:
        raise WorkspaceTransferError(
            "A verified workspace export is required before switching this conversation from Kai. "
            "Its original data has been preserved."
        ) from exc


def load_workspace(chat_id: str, *, revision: str) -> dict[str, bytes]:
    return _load_snapshot(chat_id, revision=revision)[0]


def managed_roots() -> frozenset[str]:
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES

    return frozenset(WORKSPACE_LINK_ENTRIES) | {".agnes"}


def _user_files(files: dict[str, bytes]) -> dict[str, bytes]:
    return {name: data for name, data in files.items() if name.split("/")[0] not in managed_roots()}


def restore_workspace(chat_id: str, destination: Path, *, revision: str) -> None:
    files, modes, directory_modes = _load_snapshot(chat_id, revision=revision)
    files = _user_files(files)
    directory_modes = {
        name: mode for name, mode in directory_modes.items() if name.split("/")[0] not in managed_roots()
    }
    destination.mkdir(parents=True, exist_ok=True)
    for directory in (destination, *destination.parents):
        if directory.is_symlink():
            raise WorkspaceTransferError("Workspace destination contains a symbolic link")
    root = _root(chat_id)
    backup = root / f"previous-{uuid4().hex}"
    backup.mkdir(mode=0o700)
    staging = root / f"restore-{uuid4().hex}"
    staging.mkdir(mode=0o700)
    for name in directory_modes:
        (staging / name).mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(data)
            output.flush()
            os.fchmod(output.fileno(), modes[name])
            os.fsync(output.fileno())
    for directory, _, _ in os.walk(staging, topdown=False):
        path = Path(directory)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            mode = directory_modes.get(path.relative_to(staging).as_posix())
            if mode is not None:
                os.fchmod(fd, mode)
            os.fsync(fd)
        finally:
            os.close(fd)
    _sync_directory(root)
    destination_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    backup_fd = os.open(backup, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    staging_fd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    moved = []
    installed = []
    try:
        for name in os.listdir(destination_fd):
            if name in managed_roots():
                continue
            item = os.stat(name, dir_fd=destination_fd, follow_symlinks=False)
            if stat.S_ISLNK(item.st_mode):
                raise WorkspaceTransferError("Workspace destination contains a symbolic link")
            if not (stat.S_ISDIR(item.st_mode) or stat.S_ISREG(item.st_mode)):
                raise WorkspaceTransferError("Workspace destination contains an unsupported entry")
        for name in os.listdir(destination_fd):
            if name in managed_roots():
                continue
            os.rename(name, name, src_dir_fd=destination_fd, dst_dir_fd=backup_fd)
            moved.append(name)
        os.fsync(backup_fd)
        os.fsync(destination_fd)
        for name in os.listdir(staging_fd):
            os.rename(name, name, src_dir_fd=staging_fd, dst_dir_fd=destination_fd)
            installed.append(name)
        os.fsync(staging_fd)
        os.fsync(destination_fd)
    except Exception as exc:
        for name in reversed(installed):
            os.rename(name, name, src_dir_fd=destination_fd, dst_dir_fd=staging_fd)
        for name in reversed(moved):
            os.rename(name, name, src_dir_fd=backup_fd, dst_dir_fd=destination_fd)
        raise WorkspaceTransferError("Workspace restoration failed; original workspace was retained") from exc
    finally:
        os.close(staging_fd)
        os.close(backup_fd)
        os.close(destination_fd)


def background_import_refusal(session) -> str | None:
    from app.chat.runtime_handoff import is_engine_born, runtime_of_ref, runtime_state

    runtime = runtime_state(session.id).get("runtime")
    reference_runtime = runtime_of_ref(getattr(session, "sandbox_id", None))
    if runtime == "docker" or reference_runtime == "docker":
        return "Conversation already entered the native runtime; background import refused"
    if runtime != "kai-agent" and reference_runtime != "kai-agent" and not is_engine_born(session.id):
        return "Background import requires an existing Kai conversation"
    return None


def _require_background_candidate(session) -> None:
    if reason := background_import_refusal(session):
        raise WorkspaceTransferError(reason)
    if prepared(session.id):
        raise WorkspaceTransferError("Workspace is already prepared; background imports never replace it")


def import_workspace_archive(session, repo, archive: Path, *, background: bool = False) -> int:
    from app.chat.runtime_handoff import engine_chat_key

    if background:
        _require_background_candidate(session)
    source_engine_key = engine_chat_key(session.id)
    before, history_cursor, history_count = _capture_history(repo, session)
    original = _root(session.id) / f"source-{uuid4().hex}.tar"
    with archive.open("rb") as source, original.open("xb") as target:
        original.chmod(0o600)
        copied = 0
        while chunk := source.read(1024 * 1024):
            copied += len(chunk)
            if copied > 128 * 1024 * 1024:
                raise WorkspaceTransferError("Workspace archive exceeds the input budget")
            target.write(chunk)
        target.flush()
        os.fsync(target.fileno())
    archive = original
    files = {}
    modes = {}
    directory_modes = {}
    seen = set()
    total = 0
    try:
        with tarfile.open(archive, mode="r:*") as source:
            for entry in source:
                name = entry.name
                while name.startswith("./"):
                    name = name[2:]
                if not name or name == ".":
                    if entry.isdir():
                        continue
                    raise WorkspaceTransferError("Invalid workspace archive root")
                name = _relative(name.rstrip("/") if entry.isdir() else name)
                if name in seen:
                    raise WorkspaceTransferError("Duplicate workspace archive entry")
                seen.add(name)
                if len(seen) > 20000:
                    raise WorkspaceTransferError("Workspace exceeds the transfer entry budget")
                if entry.isdir():
                    directory_modes[name] = entry.mode
                    continue
                if not entry.isfile():
                    if name.split("/")[0] in managed_roots():
                        continue
                    raise WorkspaceTransferError("Workspace archive contains a link or unsupported entry")
                total += entry.size
                if entry.size < 0 or total > 100 * 1024 * 1024 or len(files) >= 10000:
                    raise WorkspaceTransferError("Workspace exceeds the transfer budget")
                stream = source.extractfile(entry)
                if stream is None:
                    raise WorkspaceTransferError("Workspace archive entry cannot be read")
                data = stream.read(entry.size + 1)
                if len(data) != entry.size:
                    raise WorkspaceTransferError("Workspace archive is truncated")
                files[name] = data
                modes[name] = entry.mode
    except (OSError, tarfile.TarError) as exc:
        raise WorkspaceTransferError("Workspace archive could not be read") from exc
    if before != revision(repo, session):
        raise WorkspaceTransferError("Conversation changed during import; quiesce the source and retry")
    if background:
        _require_background_candidate(session)
        if engine_chat_key(session.id) != source_engine_key:
            raise WorkspaceTransferError("Conversation changed runtime during import")
    save_workspace(
        session.id,
        files,
        revision=before,
        modes=modes,
        directories=directory_modes,
        history_cursor=history_cursor,
        history_count=history_count,
        replace_existing=not background,
    )
    if not background:
        restore_workspace(session.id, workspace_dir(session), revision=before)
    return len(files)


async def export_engine_workspace(
    session, repo, *, base_url: str, token: str, expected_files: dict[str, str] | None = None, transport=None
) -> int:
    from app.chat.kai_engine_files import fetch_engine_dir, fetch_engine_file_bytes

    if expected_files is None:
        raise WorkspaceTransferError(
            "Kai's file browser does not expose a complete workspace. Import a complete workspace archive "
            "or provide a trusted full path/checksum manifest from the quiesced sandbox."
        )
    expected_files = {_relative(name): digest for name, digest in expected_files.items()}
    before, history_cursor, history_count = _capture_history(repo, session)

    async def collect():
        files = {}
        queue = [""]
        seen = set()
        total = 0
        while queue:
            directory = queue.pop()
            if directory in seen or len(seen) >= 10000:
                raise WorkspaceTransferError("Workspace listing is cyclic or exceeds the directory limit")
            seen.add(directory)
            entries = await fetch_engine_dir(
                base_url=base_url, chat_id=session.id, token=token, path=directory, transport=transport
            )
            if entries is None:
                raise WorkspaceTransferError("Kai cannot export this workspace; the source must remain available")
            for entry in entries:
                name = _relative(entry.get("path") or str(PurePosixPath(directory) / entry["name"]))
                if str(PurePosixPath(name).parent) != (directory or "."):
                    raise WorkspaceTransferError("Kai returned an inconsistent workspace path")
                if name.split("/")[0] in managed_roots():
                    continue
                if entry.get("type") == "dir":
                    queue.append(name)
                    continue
                if entry.get("type") != "file":
                    raise WorkspaceTransferError("Unsupported workspace entry")
                data = await fetch_engine_file_bytes(
                    base_url=base_url,
                    chat_id=session.id,
                    path=name,
                    token=token,
                    max_bytes=100 * 1024 * 1024,
                    transport=transport,
                )
                if data is None:
                    raise WorkspaceTransferError("A workspace file disappeared during export")
                total += len(data)
                if len(files) >= 10000 or total > 100 * 1024 * 1024:
                    raise WorkspaceTransferError(
                        "Workspace exceeds the transfer budget; no partial export was published"
                    )
                files[name] = data
        return files

    files = await collect()
    visible_files = dict(files)
    for name in expected_files:
        if name not in files and name.split("/")[0] not in managed_roots():
            data = await fetch_engine_file_bytes(
                base_url=base_url,
                chat_id=session.id,
                path=name,
                token=token,
                max_bytes=100 * 1024 * 1024,
                transport=transport,
            )
            if data is None:
                raise WorkspaceTransferError("A manifest file cannot be exported")
            files[name] = data
    expected_files = {
        name: digest for name, digest in expected_files.items() if name.split("/")[0] not in managed_roots()
    }
    if len(files) > 10000 or sum(map(len, files.values())) > 100 * 1024 * 1024:
        raise WorkspaceTransferError("Workspace exceeds the transfer budget")
    if {name: hashlib.sha256(data).hexdigest() for name, data in files.items()} != expected_files:
        raise WorkspaceTransferError("Kai workspace does not match the complete source manifest")
    second_listing = await collect()
    if second_listing != visible_files or before != revision(repo, session):
        raise WorkspaceTransferError("Workspace changed during export; quiesce the source and retry")
    save_workspace(session.id, files, revision=before, history_cursor=history_cursor, history_count=history_count)
    restore_workspace(session.id, workspace_dir(session), revision=before)
    return len(files)
