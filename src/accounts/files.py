from __future__ import annotations

import logging
import shutil
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _is_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _label(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _move(source: Path, target: Path, *, moved_before: bool = False) -> str:
    if source == target:
        return "unchanged" if _exists(source) else "absent"
    if moved_before and not _exists(source):
        return "moved" if _exists(target) else "absent"
    try:
        if _exists(target):
            aside = target.parent / f"orphaned-{_stamp()}"
            aside.mkdir(parents=True)
            shutil.move(str(target), str(aside / target.name))
        if not _exists(source):
            return "absent"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    except OSError as exc:
        logger.exception("could not move %s to %s", source, target)
        return f"error:{type(exc).__name__}"
    return "moved"


def _email_pairs(old_email: str, new_email: str) -> tuple[Path, tuple[tuple[Path, Path], ...]]:
    from app.chat.workdir import _safe_email_dir
    from app.utils import get_data_dir, local_md_filename, uploaded_local_md_dir

    root = get_data_dir()
    users = root / "users"
    local_md = uploaded_local_md_dir()
    return root, (
        (users / _safe_email_dir(old_email), users / _safe_email_dir(new_email)),
        (local_md / local_md_filename(old_email), local_md / local_md_filename(new_email)),
    )


def move_email_paths(
    old_email: str, new_email: str, *, moved_before: Collection[str] = (), skip: Collection[str] = ()
) -> dict[str, str]:
    root, pairs = _email_pairs(old_email, new_email)
    return {
        _label(source, root): _move(source, target, moved_before=_label(source, root) in moved_before)
        for source, target in pairs
        if _label(source, root) not in skip
    }


def _plan_step(source: Path, target: Path) -> str:
    try:
        if not _exists(source):
            return "absent"
        if source == target:
            return "unchanged"
        return "would_move_over_existing" if _exists(target) else "would_move"
    except OSError as exc:
        logger.exception("could not inspect %s or %s", source, target)
        return f"error:{type(exc).__name__}"


def plan_email_paths(old_email: str, new_email: str) -> dict[str, str]:
    root, pairs = _email_pairs(old_email, new_email)
    return {_label(source, root): _plan_step(source, target) for source, target in pairs}


def _aside(container: Path, name: str, merged_id: str) -> Path:
    folder = container / f"merged-{merged_id}"
    if _exists(folder / name):
        folder = container / f"merged-{merged_id}-{_stamp()}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _place(item: Path, dest: Path, container: Path, merged_id: str, *, item_wins: bool) -> None:
    if not _exists(dest):
        shutil.move(str(item), str(dest))
    elif _is_dir(item) and _is_dir(dest):
        _merge_dirs(item, dest, merged_id, item_wins=item_wins)
    elif item_wins:
        shutil.move(str(dest), str(_aside(container, dest.name, merged_id)))
        shutil.move(str(item), str(dest))
    else:
        shutil.move(str(item), str(_aside(container, dest.name, merged_id)))


def _merge_dirs(source: Path, target: Path, merged_id: str, *, item_wins: bool) -> None:
    for child in sorted(source.iterdir()):
        _place(child, target / child.name, target, merged_id, item_wins=item_wins)
    source.rmdir()


def _merge_into(source: Path, target: Path, merged_id: str, *, source_wins: bool) -> str:
    if not _exists(source):
        return "absent"
    if source == target:
        return "unchanged"
    try:
        if not _exists(target):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
            return "moved"
        if _is_dir(source) and _is_dir(target):
            _merge_dirs(source, target, merged_id, item_wins=source_wins)
        else:
            _place(source, target, target.parent, merged_id, item_wins=source_wins)
    except OSError as exc:
        logger.exception("could not merge %s into %s", source, target)
        return f"error:{type(exc).__name__}"
    return "merged"


def merge_user_paths(
    merged_id: str,
    survivor_id: str,
    merged_email: str,
    final_email: str,
    survivor_email: str,
    *,
    merged_side: tuple[str, ...] = (),
) -> dict[str, str]:
    from app.chat.session_export import _session_data_dir
    from app.chat.workdir import _safe_email_dir
    from app.utils import get_data_dir, local_md_filename, uploaded_local_md_dir

    root = get_data_dir()
    outcomes: dict[str, str] = {}
    id_roots: dict[Path, Path] = {}
    for base in (root / "user_sessions", root / "user_artifacts", _session_data_dir()):
        id_roots.setdefault(base.resolve(), base)
    for base in id_roots.values():
        source = base / merged_id
        outcomes[_label(source, root)] = _merge_into(source, base / survivor_id, merged_id, source_wins=False)
    users = root / "users"
    local_md = uploaded_local_md_dir()
    formers = (*((email, False) for email in merged_side), (merged_email, False), (survivor_email, True))
    for former, survivor_side in formers:
        pairs = (
            (users / _safe_email_dir(former), users / _safe_email_dir(final_email)),
            (local_md / local_md_filename(former), local_md / local_md_filename(final_email)),
        )
        for source, target in pairs:
            outcomes[_label(source, root)] = _merge_into(source, target, merged_id, source_wins=survivor_side)
    return outcomes


def move_knowledge_repository(merged_id: str, survivor_id: str) -> dict[str, str]:
    from app.utils import get_data_dir
    from src.knowledge_repository.storage import repo_path

    source, target = repo_path(merged_id), repo_path(survivor_id)
    label = _label(source, get_data_dir().resolve())
    if not _exists(source):
        return {label: "absent"}
    if _exists(target):
        return {label: "kept"}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    except OSError as exc:
        logger.exception("could not move %s to %s", source, target)
        return {label: f"error:{type(exc).__name__}"}
    return {label: "moved"}
