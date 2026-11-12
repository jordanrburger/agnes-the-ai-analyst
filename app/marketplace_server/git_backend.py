"""Build & cache a bare git repo that mirrors the user's filtered plugin set.

Dulwich writes the on-disk repo; FastAPI's `git_router.py` serves it over
smart-HTTP through the WSGI bridge. The cache is keyed by the *content* ETag
(sha256 of the aggregated plugin files), so two users who resolve to the same
plugin set share one bare repo — and, because commit metadata is fixed, that
single commit hash is also stable across rebuilds.

Cache layout (per agnes-the-ai-analyst conventions):
    ${DATA_DIR}/marketplaces/git-cache/<etag>.git/   — bare repo
    ${DATA_DIR}/marketplaces/git-cache/.tmp-*.git/  — in-flight builds, atomically renamed
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Dict, Set, Tuple

import duckdb
from dulwich.index import commit_tree
from dulwich.objects import Blob, Commit
from dulwich.repo import Repo

from app.instance_config import get_value
from app.marketplace_server.packager import (
    MARKETPLACE_DESCRIPTION,
    MARKETPLACE_NAME,
    MARKETPLACE_OWNER,
)
from app.utils import get_marketplaces_dir
from src import marketplace_filter

logger = logging.getLogger(__name__)

FIXED_AUTHOR = b"agnes-marketplace <noreply@agnes.local>"
FIXED_TIMESTAMP = 0
FIXED_TZ = 0
FIXED_MESSAGE = b"agnes marketplace snapshot"
FIXED_ENCODING = b"UTF-8"


# Bump when the served tree layout / manifest packaging changes. The on-disk
# git cache is keyed by the *content* etag (compute_etag), which hashes plugin
# dirs/versions but NOT the packaging logic — so a code change like the
# plugin.json sanitization would otherwise keep serving a stale cached repo
# after deploy. Folding this version into the cache key forces a rebuild.
#   v3: symlinked files dropped from the walk, and the curator-supplied
#       component path contained to the plugin dir in _sanitize_served_plugin_json
#       / _dir_has_real_files. The symlink half shifts the etag too, but the
#       containment half touches no hashed byte — so without this bump a repo
#       cached before the deploy keeps being served under the old rules
#       (Devin Review on #1180).
#   v4: executable files keep their exec bit as mode-100755 tree entries —
#       identical hashed bytes, different tree, so cached repos must rebuild.
_TREE_FORMAT_VERSION = 4


GIT_CACHE_DEFAULT_MAX_MB = 5120
GIT_CACHE_MAX_IDLE_SECONDS = 7 * 24 * 3600
GIT_CACHE_GRACE_SECONDS = 30 * 60
GIT_CACHE_TMP_MAX_AGE_SECONDS = 6 * 3600
GIT_CACHE_SWEEP_INTERVAL_SECONDS = 10 * 60
_TMP_PREFIX = ".tmp-"
_EVICT_PREFIX = ".evict-"
_SWEEP_LOCK_NAME = ".evict.lock"
_SWEEP_MARKER_NAME = ".last-evict"


def cache_dir() -> Path:
    return get_marketplaces_dir() / "git-cache"


def git_cache_max_bytes() -> int:
    raw = get_value("marketplace", "git_cache_max_mb", default=GIT_CACHE_DEFAULT_MAX_MB)
    try:
        mb = int(raw)
    except (TypeError, ValueError):
        mb = GIT_CACHE_DEFAULT_MAX_MB
    if isinstance(raw, bool) or mb <= 0:
        mb = GIT_CACHE_DEFAULT_MAX_MB
    return mb * 1024 * 1024


@dataclass
class EvictionReport:
    removed_idle: int = 0
    removed_over_cap: int = 0
    removed_leftovers: int = 0
    kept: int = 0
    kept_bytes: int = 0


def _dir_bytes(path: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def _mark_served(target: Path) -> bool:
    try:
        os.utime(target)
    except FileNotFoundError:
        return False
    return True


def _evict_entry(entry: Path, observed_mtime: float) -> bool:
    trash = entry.with_name(f"{_EVICT_PREFIX}{uuid.uuid4().hex}.git")
    try:
        os.rename(entry, trash)
    except OSError:
        return False
    try:
        touched = trash.lstat().st_mtime != observed_mtime
    except FileNotFoundError:
        return False
    if touched:
        try:
            os.rename(trash, entry)
            return False
        except OSError:
            pass
    shutil.rmtree(trash, ignore_errors=True)
    return not touched


def evict_git_cache(
    root: Path | None = None,
    *,
    now: float | None = None,
    max_bytes: int | None = None,
) -> EvictionReport:
    root = cache_dir() if root is None else root
    now = time.time() if now is None else now
    max_bytes = git_cache_max_bytes() if max_bytes is None else max_bytes
    report = EvictionReport()
    if not root.is_dir():
        return report

    kept: list[tuple[float, Path]] = []
    for entry in root.iterdir():
        if not entry.name.endswith(".git"):
            continue
        try:
            st = entry.lstat()
        except FileNotFoundError:
            continue
        if entry.is_symlink() or not entry.is_dir():
            continue
        age = now - st.st_mtime
        if entry.name.startswith(_EVICT_PREFIX):
            shutil.rmtree(entry, ignore_errors=True)
            report.removed_leftovers += 1
        elif entry.name.startswith(_TMP_PREFIX):
            if age > GIT_CACHE_TMP_MAX_AGE_SECONDS:
                shutil.rmtree(entry, ignore_errors=True)
                report.removed_leftovers += 1
        elif age > GIT_CACHE_MAX_IDLE_SECONDS:
            if _evict_entry(entry, st.st_mtime):
                report.removed_idle += 1
            else:
                kept.append((st.st_mtime, entry))
        else:
            kept.append((st.st_mtime, entry))

    kept.sort(key=lambda item: item[0])
    sized = [(mtime, entry, _dir_bytes(entry)) for mtime, entry in kept]
    total = sum(size for _mtime, _entry, size in sized)
    survivors = []
    for mtime, entry, size in sized:
        if total > max_bytes and now - mtime > GIT_CACHE_GRACE_SECONDS and _evict_entry(entry, mtime):
            total -= size
            report.removed_over_cap += 1
            continue
        survivors.append(size)
    report.kept = len(survivors)
    report.kept_bytes = sum(survivors)
    return report


def _sweep(root: Path) -> None:
    fd = None
    try:
        fd = os.open(root / _SWEEP_LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return
    except OSError:
        logger.warning("git-cache eviction lock unavailable; sweeping unlocked", exc_info=True)
    try:
        try:
            (root / _SWEEP_MARKER_NAME).touch()
        except OSError:
            pass
        report = evict_git_cache(root)
        logger.info(
            "git-cache eviction: removed %d idle, %d over cap, %d leftovers; kept %d entries, %d bytes",
            report.removed_idle,
            report.removed_over_cap,
            report.removed_leftovers,
            report.kept,
            report.kept_bytes,
        )
    except Exception:
        logger.exception("git-cache eviction failed")
    finally:
        if fd is not None:
            os.close(fd)


def request_sweep(root: Path) -> bool:
    try:
        if time.time() - (root / _SWEEP_MARKER_NAME).stat().st_mtime < GIT_CACHE_SWEEP_INTERVAL_SECONDS:
            return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    threading.Thread(target=_sweep, args=(root,), name="git-cache-evict", daemon=True).start()
    return True


def _merged_manifest_bytes(plugins: list[dict], etag: str) -> bytes:
    """Same manifest as the ZIP channel produces — kept inline to avoid
    importing packager internals into the hot path.

    See packager._merged_manifest for the rationale on `name` =
    manifest_name vs. `source` = prefixed_name.
    """
    entries = []
    for plugin in plugins:
        entry = dict(plugin["raw"])
        entry["name"] = plugin["manifest_name"]
        entry["source"] = f"./plugins/{plugin['prefixed_name']}"
        if plugin.get("version") and "version" not in entry:
            entry["version"] = plugin["version"]
        entries.append(entry)
    manifest = {
        "name": MARKETPLACE_NAME,
        "owner": MARKETPLACE_OWNER,
        "metadata": {
            "description": MARKETPLACE_DESCRIPTION,
            "version": etag,
        },
        "plugins": entries,
    }
    return json.dumps(manifest, indent=2, sort_keys=False).encode("utf-8")


def file_set_for_user(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    *,
    plugins: list[dict] | None = None,
    etag: str | None = None,
) -> Tuple[Dict[str, bytes], Set[str]]:
    """``(files, executables)`` that go into the bare repo tree, in the same
    layout as the ZIP but without `.agnes/version.json` (which contains
    `generated_at` and would force a different commit SHA on every rebuild).
    ``executables`` names the arcs whose source file carries the owner-exec
    bit — they become mode 100755 tree entries so a plugin's engine launcher
    still runs after ``claude plugin install``.

    When *plugins* and *etag* are supplied the expensive
    ``resolve_allowed_plugins`` / ``compute_etag`` round-trip is skipped
    (callers that already resolved them — e.g. ``ensure_repo_for_user`` —
    pass them through to avoid doubling the DB + disk-hash work).
    """
    if plugins is None:
        plugins = marketplace_filter.resolve_user_marketplace(conn, user)
    if etag is None:
        etag = marketplace_filter.compute_etag(plugins)

    files: Dict[str, bytes] = {}
    executables: Set[str] = set()
    files[".claude-plugin/marketplace.json"] = _merged_manifest_bytes(plugins, etag)

    for plugin in plugins:
        prefix = plugin["prefixed_name"]
        if plugin.get("bundle_dirs"):
            # Bundle entry: synth plugin.json + every non-`.claude-plugin/`
            # file from each source dir merged into one tree. See
            # packager._collect_members for the equivalent ZIP path.
            from app.marketplace_server.packager import _bundle_plugin_json_bytes
            from src.marketplace_filter import _bundle_files

            files[f"plugins/{prefix}/.claude-plugin/plugin.json"] = _bundle_plugin_json_bytes(plugin)
            for rel, abs_path in _bundle_files(plugin["bundle_dirs"]):
                arc = f"plugins/{prefix}/{rel}"
                files[arc] = abs_path.read_bytes()
                if marketplace_filter.is_executable_file(abs_path):
                    executables.add(arc)
            continue

        plugin_dir: Path = plugin["plugin_dir"]
        if plugin_dir is None or not plugin_dir.is_dir():
            continue
        # F-1b: resolved once per plugin — see packager._collect_members.
        plugin_bases = [plugin_dir.resolve()]
        for f in sorted(p for p in plugin_dir.rglob("*") if p.is_file()):
            # F-1b: mirror the ZIP path — never read through a symlink in
            # curator-controlled plugin content. A symlinked plugin_dir is
            # stopped earlier, by marketplace_filter._contained_plugin_dir.
            if marketplace_filter.escapes_base(f, plugin_bases):
                continue
            rel_parts = f.relative_to(plugin_dir).parts
            # v32: same Agnes-only file stripping as the ZIP path —
            # `.agnes/**` and `marketplace-metadata.json` never enter the synth
            # Claude Code git tree, and neither does a root-source plugin's
            # `.git/**` (git refuses a tree containing a `.git` entry). See
            # app/marketplace_server/packager.py for context.
            from src.marketplace_filter import is_unserved_path

            if is_unserved_path(rel_parts):
                continue
            rel = f.relative_to(plugin_dir).as_posix()
            arc = f"plugins/{prefix}/{rel}"
            data = f.read_bytes()
            # Mirror the ZIP path: force `name` to the resolved manifest name
            # so this channel can't serve a different identity than the
            # catalog entry, and drop plugin.json component keys pointing at
            # an empty/absent dir so `claude plugin install` doesn't reject the
            # plugin ("agents: Invalid input"). See packager._collect_members.
            if rel == ".claude-plugin/plugin.json":
                from app.marketplace_server.packager import _sanitize_served_plugin_json

                data = _sanitize_served_plugin_json(data, plugin_dir, plugin["manifest_name"])
            files[arc] = data
            if marketplace_filter.is_executable_file(f):
                executables.add(arc)
    return files, executables


def build_bare_repo(files: Dict[str, bytes], target_path: Path, executables: Collection[str] = ()) -> None:
    """Initialize a fresh bare repo at target_path with one deterministic commit.

    Arcs named in ``executables`` become mode-100755 tree entries; everything
    else stays 100644.

    `target_path` MUST NOT exist — caller atomically renames a tmp dir into
    place so concurrent workers never observe a half-written repo.
    """
    target_path.mkdir(parents=True, exist_ok=False)
    repo = Repo.init_bare(str(target_path))
    try:
        blobs = []
        for path, content in sorted(files.items()):
            blob = Blob.from_string(content)
            repo.object_store.add_object(blob)
            mode = 0o100755 if path in executables else 0o100644
            blobs.append((path.encode("utf-8"), blob.id, mode))

        tree_sha = commit_tree(repo.object_store, blobs)

        commit = Commit()
        commit.tree = tree_sha
        commit.parents = []
        commit.author = commit.committer = FIXED_AUTHOR
        commit.author_time = commit.commit_time = FIXED_TIMESTAMP
        commit.author_timezone = commit.commit_timezone = FIXED_TZ
        commit.encoding = FIXED_ENCODING
        commit.message = FIXED_MESSAGE
        repo.object_store.add_object(commit)

        repo.refs[b"refs/heads/main"] = commit.id
        repo.refs.set_symbolic_ref(b"HEAD", b"refs/heads/main")
    finally:
        repo.close()


def ensure_repo_for_user(conn: duckdb.DuckDBPyConnection, user: dict, plugins: list[dict] | None = None) -> Path:
    """Return the on-disk bare repo for this user's RBAC view, building it
    lazily if needed. Safe under concurrent identical-etag requests: each
    builder uses a unique tmp dir and atomic rename; loser deletes its tmp.
    """
    if plugins is None:
        plugins = marketplace_filter.resolve_user_marketplace(conn, user)
    etag = marketplace_filter.compute_etag(plugins)

    root = cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{etag}.v{_TREE_FORMAT_VERSION}.git"
    if target.is_dir() and _mark_served(target):
        return target

    try:
        _build_and_publish(conn, user, plugins, etag, root, target)
    finally:
        request_sweep(root)
    _mark_served(target)
    return target


def _build_and_publish(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    plugins: list[dict],
    etag: str,
    root: Path,
    target: Path,
) -> None:
    files, executables = file_set_for_user(conn, user, plugins=plugins, etag=etag)
    tmp = root / f".tmp-{etag}.{uuid.uuid4().hex}.git"
    try:
        build_bare_repo(files, tmp, executables=executables)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    try:
        os.rename(str(tmp), str(target))
    except FileExistsError:
        # Another worker won the atomic-rename race. That's fine — discard ours.
        if target.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            raise
    except OSError as e:
        # Windows: rename fails with WinError 183 if target exists. Same outcome.
        if target.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            raise RuntimeError(f"git-cache rename failed: {e}") from None
