from __future__ import annotations

import hashlib
import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import privacy, settings, storage
from src.knowledge_repository.indexer import ensure_current, link_key
from src.knowledge_repository.reader import RepositoryReader
from src.knowledge_repository.search import (
    MAX_K,
    PAGE_CHARS,
    RepositoryReadError,
    _LiveLabels,
    _plain,
    _Resolver,
    _snippet,
    normalize_path,
)

SWITCH = "knowledge_repository_sharing"
ORIGIN = "shared_knowledge"
OWNER_NOT_FOUND = "owner_not_found"
FILE_NOT_FOUND = "file_not_found"
_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}

_WIKILINK = re.compile(r"!?\[\[([^\n]+?)\]\]")
_MD_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"\n]*\"|\s+'[^'\n]*')?\s*\)")
_REF_DEFINITION = re.compile(r"^(\s*\[[^\]\n]+\]:\s*)<?(\S+?)>?([ \t].*)?$", re.MULTILINE)
_BARE_NOTE_PATH = re.compile(r"(?<![\w/:.@-])(?:[\w@.-]+/)+[\w@.-]+\.md\b", re.IGNORECASE)
_SLASH_TOKEN = re.compile(r"(?<![\w/:.@-])[\w@.-]+(?:/[\w@.-]+)+")
_EXTERNAL = re.compile(r"^(?:https?:|mailto:|#)", re.IGNORECASE)
_LINK_HEAD = re.compile(r"!?\[\[[^\]\n]*\Z")
_LINK_TAIL = re.compile(r"\A[^\[\n]*\]\]")


def enabled() -> bool:
    from app.switches import switch_value

    return settings.feature_enabled() and bool(switch_value(SWITCH))


def _active_person(row: dict[str, Any] | None) -> bool:
    from src.service_accounts import is_person

    return row is not None and bool(row.get("active")) and is_person(row)


def _sharable_groups(user_id: str) -> set[str]:
    from src.artifacts.audience import everyone_group_id
    from src.repositories import user_group_members_repo, user_groups_repo

    groups = user_groups_repo()
    everyone = everyone_group_id()
    found: set[str] = set()
    for group_id in user_group_members_repo().list_groups_for_user(user_id):
        group = groups.get(group_id)
        if group is not None and not group.get("is_system") and str(group_id) != everyone:
            found.add(str(group_id))
    return found


def admitting_principals(reader_user_id: str, owner_user_id: str) -> tuple[str, ...]:
    from src.repositories import users_repo

    if not enabled() or str(reader_user_id) == str(owner_user_id):
        return ()
    users = users_repo()
    reader = users.get_by_id(str(reader_user_id))
    owner = users.get_by_id(str(owner_user_id))
    if not _active_person(reader) or not _active_person(owner) or not settings.in_rollout_audience(str(owner_user_id)):
        return ()
    assert reader is not None
    together = _sharable_groups(str(reader_user_id)) & _sharable_groups(str(owner_user_id))
    return (f"person:{str(reader['email']).strip().lower()}", *(f"group:{gid}" for gid in sorted(together)))


def directory_principals(reader_user_id: str) -> tuple[str, ...]:
    from src.repositories import users_repo

    if not enabled():
        return ()
    reader = users_repo().get_by_id(str(reader_user_id))
    if not _active_person(reader):
        return ()
    assert reader is not None
    return (
        f"person:{str(reader['email']).strip().lower()}",
        *(f"group:{gid}" for gid in sorted(_sharable_groups(str(reader_user_id)))),
    )


def _index() -> Any:
    from src.repositories import knowledge_repository_index_repo

    return knowledge_repository_index_repo()


def _display(row: dict[str, Any]) -> str:
    return str(row.get("name") or row.get("email") or "")


class _Names:
    def __init__(self) -> None:
        self._seen: dict[str, str | None] = {}

    def _resolve(self, principal: str) -> str | None:
        from src.repositories import user_groups_repo, users_repo

        kind, _, value = principal.partition(":")
        if kind == "person":
            row = users_repo().get_by_email_ci(value)
            return _display(row) if row is not None and _active_person(row) else None
        group = user_groups_repo().get(value)
        return str(group["name"]) if group is not None and not group.get("is_system") else None

    def name(self, principal: str) -> str | None:
        if principal not in self._seen:
            self._seen[principal] = self._resolve(principal)
        return self._seen[principal]


def _shared_with(scope: Any, principals: Iterable[str], owner: dict[str, Any], names: _Names) -> list[str]:
    own = {*principals, f"person:{str(owner.get('email') or '').strip().lower()}"}
    listed = scope if isinstance(scope, list | tuple) else ()
    found = [names.name(p) for p in listed if p not in own or p.startswith("group:")]
    return list(dict.fromkeys(name for name in found if name))


def _origin_label(owner: dict[str, Any], others: list[str]) -> str:
    who = "you"
    if others:
        who = ", ".join(["you", *others[:-1]]) + f" and {others[-1]}"
    return f"{_display(owner)}'s repository, shared with {who}"


def _target_stem(target: str) -> str:
    leaf = target.strip().rstrip("/").rsplit("/", 1)[-1]
    return leaf[:-3] if leaf.lower().endswith(".md") else leaf


class LinkRewriter:
    def __init__(self, note_path: str, paths: list[str], live: _LiveLabels) -> None:
        self.note_path = note_path
        self.paths = set(paths)
        self.resolver = _Resolver(paths)
        self.live = live

    def _prime(self, text: str) -> None:
        lowered = text.lower()
        self.live.prime(
            [p for p in self.paths if p.rsplit("/", 1)[-1].removesuffix(".md").removesuffix(".MD").lower() in lowered]
        )

    def _key_visible(self, target: str) -> bool:
        key = link_key(target)
        resolved = self.resolver.resolve(key) if key else None
        return resolved is not None and self.live.normal(resolved)

    def _path_visible(self, target: str) -> bool:
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0]).replace("\\", "/")
        if not clean:
            return False
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(self.note_path), clean))
        for candidate in (joined, clean.lstrip("/")):
            for path in (candidate, f"{candidate}.md"):
                if path in self.paths and self.live.normal(path):
                    return True
        return False

    def _wikilink(self, match: re.Match[str]) -> str:
        target, _, display = match.group(1).partition("|")
        target = target.partition("#")[0].rstrip("\\").strip()
        if self._key_visible(target):
            return match.group(0)
        display = display.strip()
        if display and link_key(display) != link_key(target):
            return display
        return _target_stem(target)

    def _md_link(self, match: re.Match[str]) -> str:
        display, target = match.group(2), match.group(3)
        if _EXTERNAL.match(target) or self._path_visible(target):
            return match.group(0)
        return display.strip() or _target_stem(unquote(target.split("#", 1)[0].split("?", 1)[0]))

    def _definition(self, match: re.Match[str]) -> str:
        target = match.group(2)
        if _EXTERNAL.match(target) or self._path_visible(target):
            return match.group(0)
        return f"{match.group(1)}{_target_stem(target)}"

    def _bare(self, match: re.Match[str]) -> str:
        token = match.group(0)
        if self._path_visible(token) or self._key_visible(token):
            return token
        return _target_stem(token)

    def _slash_token(self, match: re.Match[str]) -> str:
        token = match.group(0)
        if not re.search(r"[A-Za-z]", token):
            return token
        return self._bare(match)

    def _links(self, text: str) -> str:
        text = _WIKILINK.sub(self._wikilink, text)
        text = _MD_LINK.sub(self._md_link, text)
        text = _REF_DEFINITION.sub(self._definition, text)
        return _BARE_NOTE_PATH.sub(self._bare, text)

    def line(self, text: str) -> str:
        self._prime(text)
        return self._links(text)

    def chunk(self, text: str) -> str:
        return self.line(_LINK_TAIL.sub("", _LINK_HEAD.sub("", text)))

    def note(self, text: str) -> str:
        self._prime(text)
        try:
            block = privacy.frontmatter_lines(text)
        except privacy.Unparseable:
            block = None
        rewritten = self._links(text)
        if not block:
            return rewritten
        lines = rewritten.splitlines(keepends=True)
        for i in range(1, min(len(block) + 1, len(lines))):
            lines[i] = _SLASH_TOKEN.sub(self._slash_token, lines[i])
        return "".join(lines)

    def value(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, str):
            self._prime(value)
            return _SLASH_TOKEN.sub(self._slash_token, self._links(value))
        return value


@dataclass
class _OwnerView:
    row: dict[str, Any]
    reader: RepositoryReader
    paths: list[str]
    live: _LiveLabels = field(init=False)

    def __post_init__(self) -> None:
        self.live = _LiveLabels(str(self.row["id"]), self.reader.principals)

    @property
    def owner_id(self) -> str:
        return str(self.row["id"])

    def scope(self, path: str) -> Any:
        label = self.live.label(path)
        return label.federation_scope if label is not None else "none"

    def admitted_by(self, path: str) -> str | None:
        return next(iter(privacy.scope_admits(self.scope(path), self.reader.principals)), None)


def _open(reader_user_id: str, owner_row: dict[str, Any], session_id: str | None) -> _OwnerView | None:
    reader = RepositoryReader.shared(reader_user_id, str(owner_row["id"]), session_id)
    if not reader.principals:
        return None
    paths = _index().all_paths(reader=reader)
    return _OwnerView(row=owner_row, reader=reader, paths=paths) if paths else None


def _owner_row(owner: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    text = owner.strip()
    return users_repo().get_by_email_ci(text) if "@" in text else users_repo().get_by_id(text)


def _owner_not_found() -> RepositoryReadError:
    return RepositoryReadError(OWNER_NOT_FOUND, 404, "Nobody by that name shares notes with you")


def _named_view(reader_user_id: str, owner: str, session_id: str | None) -> _OwnerView:
    row = _owner_row(owner)
    if row is None or str(row["id"]) == str(reader_user_id):
        raise _owner_not_found()
    view = _open(reader_user_id, row, session_id)
    if view is None:
        raise _owner_not_found()
    return view


def _all_views(reader_user_id: str, session_id: str | None) -> list[_OwnerView]:
    from src.repositories import users_repo

    principals = directory_principals(reader_user_id)
    if not principals:
        return []
    directory = RepositoryReader.shared_directory(reader_user_id, principals)
    views: list[_OwnerView] = []
    for owner_id in _index().shared_owner_ids(reader=directory):
        row = users_repo().get_by_id(owner_id)
        view = _open(reader_user_id, row, session_id) if row is not None else None
        if view is not None:
            views.append(view)
    return views


def has_shared_notes(reader_user_id: str) -> bool:
    principals = directory_principals(reader_user_id)
    if not principals:
        return False
    directory = RepositoryReader.shared_directory(reader_user_id, principals)
    for owner_id in _index().shared_owner_ids(reader=directory):
        reader = RepositoryReader.shared(reader_user_id, owner_id)
        if reader.principals and _index().all_paths(reader=reader):
            return True
    return False


def _deliver(session_id: str | None, reader_user_id: str, owner_paths: dict[str, list[str]]) -> None:
    if not session_id or not owner_paths:
        return
    from src.repositories import chat_session_repo
    from src.source_access.session_audience import claim_private_for_shared_read

    claim_private_for_shared_read(session_id, reader_user_id)
    repo = chat_session_repo()
    for owner_id, paths in owner_paths.items():
        if paths:
            repo.record_shared_reads(session_id, owner_id, paths)


def _group_since(reader_user_id: str, principals: Iterable[str]) -> dict[str, str]:
    from src.repositories import user_group_members_repo

    since: dict[str, str] = {}
    members = user_group_members_repo()
    for principal in principals:
        if not principal.startswith("group:"):
            continue
        for row in members.list_members_for_group(principal.partition(":")[2]):
            if str(row.get("id")) == str(reader_user_id) and row.get("added_at") is not None:
                since[principal] = str(row["added_at"])
    return since


def _audit(
    action: str, reader_user_id: str, owner_user_id: str | None, surface: str, session_id: str | None, params: dict
) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=reader_user_id,
        action=action,
        resource=f"knowledge_repository:{owner_user_id}" if owner_user_id else "knowledge_repository",
        params={
            **params,
            **({"owner_user_id": owner_user_id} if owner_user_id else {}),
            "reader_user_id": reader_user_id,
            "surface": surface,
            "session_id": session_id,
        },
        result="success",
    )


def query_hash(query: str) -> str:
    return hashlib.sha256(query.encode("utf-8")).hexdigest()[:32]


def list_shared(reader_user_id: str, *, owner: str | None, session_id: str | None, surface: str) -> dict[str, Any]:
    views = [_named_view(reader_user_id, owner, session_id)] if owner else _all_views(reader_user_id, session_id)
    names = _Names()
    owners: list[dict[str, Any]] = []
    delivered: dict[str, list[str]] = {}
    for view in views:
        view.live.prime(view.paths)
        visible = [path for path in view.paths if view.live.normal(path)]
        if not visible:
            continue
        folders: dict[str, list[str]] = {}
        for path in visible:
            folders.setdefault(posixpath.dirname(path), []).append(path)
        entries = []
        for folder, notes in sorted(folders.items()):
            others = _shared_with(view.scope(notes[0]), view.reader.principals, view.row, names)
            entries.append(
                {
                    "folder": folder,
                    "notes": len(notes),
                    "shared_with": others,
                    "origin_label": _origin_label(view.row, others),
                }
            )
        owners.append(
            {
                "owner_email": str(view.row.get("email") or ""),
                "owner_name": _display(view.row),
                "notes": len(visible),
                "folders": entries,
            }
        )
        delivered[view.owner_id] = []
    if owner and not owners:
        raise _owner_not_found()
    _deliver(session_id, reader_user_id, delivered)
    _audit(
        "knowledge_repository.shared_listed",
        reader_user_id,
        None,
        surface,
        session_id,
        {"owners": len(owners), "owner_user_ids": sorted(delivered)},
    )
    return {"source": "server", "scope": ORIGIN, "origin": ORIGIN, "owners": owners}


def _search_view(view: _OwnerView, query: str, prefix: str | None, k: int) -> tuple[list[tuple[float, dict]], str]:
    from src.ingest.retrieval import rank_chunks

    candidates = _index().search_candidates(reader=view.reader, query=query, path_prefix=prefix)
    if not candidates:
        return [], "low"
    view.live.prime([chunk["path"] for chunk in candidates])
    current = [
        chunk
        for chunk in candidates
        if view.live.normal(chunk["path"]) and view.live.blob_sha(chunk["path"]) == chunk.get("blob_sha")
    ]
    return rank_chunks(current, query, k=k) if current else ([], "low")


def _hit(view: _OwnerView, score: float, chunk: dict[str, Any], query: str, names: _Names) -> dict[str, Any]:
    path = chunk["path"]
    rewriter = LinkRewriter(path, view.paths, view.live)
    others = _shared_with(view.scope(path), view.reader.principals, view.row, names)
    return {
        "path": path,
        "title": rewriter.line(chunk["title"]) if chunk.get("title") else None,
        "section": rewriter.line(chunk["section_path"]) if chunk.get("section_path") else None,
        "snippet": _snippet(rewriter.chunk(chunk.get("text") or ""), query),
        "type": chunk.get("type"),
        "kind": chunk.get("kind"),
        "commit": chunk.get("commit_sha"),
        "score": round(float(score), 4),
        "origin": ORIGIN,
        "origin_label": _origin_label(view.row, others),
        "owner_email": str(view.row.get("email") or ""),
        "owner_name": _display(view.row),
        "shared_with": others,
    }


def search_shared(
    reader_user_id: str,
    query: str,
    *,
    owner: str | None,
    path_prefix: str | None,
    k: int,
    session_id: str | None,
    surface: str,
) -> dict[str, Any]:
    from src.ingest.retrieval import retrieval_mode

    k = max(1, min(int(k), MAX_K))
    prefix = normalize_path(path_prefix, allow_folder=True) if path_prefix else None
    views = [_named_view(reader_user_id, owner, session_id)] if owner else _all_views(reader_user_id, session_id)
    ranked: list[tuple[float, dict[str, Any], _OwnerView]] = []
    confidence = "low"
    pending = False
    for view in views:
        repository = _repository_row(view.owner_id)
        pending = pending or not ensure_current(view.owner_id, repository)
        found, level = _search_view(view, query, prefix, k)
        ranked.extend((score, chunk, view) for score, chunk in found)
        if found and _CONFIDENCE_ORDER.get(level, 0) > _CONFIDENCE_ORDER.get(confidence, 0):
            confidence = level
    ranked.sort(key=lambda item: -item[0])
    ranked = ranked[:k]
    names = _Names()
    results = [_hit(view, score, chunk, query, names) for score, chunk, view in ranked]
    by_owner: dict[str, list[dict[str, Any]]] = {}
    for _, chunk, view in ranked:
        hits_of_owner = by_owner.setdefault(view.owner_id, [])
        if all(entry["path"] != chunk["path"] for entry in hits_of_owner):
            hits_of_owner.append(
                {
                    "path": chunk["path"],
                    "admitted_by": view.admitted_by(chunk["path"]),
                    "commit": chunk.get("commit_sha"),
                }
            )
    _deliver(session_id, reader_user_id, {oid: [hit["path"] for hit in hits] for oid, hits in by_owner.items()})
    digest = query_hash(query)
    for owner_id, hits in by_owner.items():
        _audit(
            "knowledge_repository.shared_searched",
            reader_user_id,
            owner_id,
            surface,
            session_id,
            {
                "query_hash": digest,
                "hits": hits,
                "member_since": _group_since(reader_user_id, {str(hit["admitted_by"]) for hit in hits}),
            },
        )
    if not by_owner:
        _audit(
            "knowledge_repository.shared_searched",
            reader_user_id,
            None,
            surface,
            session_id,
            {"query_hash": digest, "hits": []},
        )
    return {
        "source": "server",
        "scope": ORIGIN,
        "query": query,
        "retrieval_mode": retrieval_mode(),
        "confidence": confidence,
        "index_pending": pending,
        "results": results,
    }


def _repository_row(owner_id: str) -> dict[str, Any] | None:
    from src.repositories import knowledge_repositories_repo

    return knowledge_repositories_repo().get(reader=RepositoryReader.owner(owner_id))


def read_shared(
    reader_user_id: str, owner: str, path: str, *, offset: int, session_id: str | None, surface: str
) -> dict[str, Any]:
    view = _named_view(reader_user_id, owner, session_id)
    not_found = RepositoryReadError(
        FILE_NOT_FOUND, 404, "That note is not shared with you. See what is with shared_with_me"
    )
    clean = normalize_path(path)
    indexed = _index().file(reader=view.reader, path=clean)
    if indexed is None or not view.live.normal(clean):
        raise not_found
    repository = _repository_row(view.owner_id)
    if repository is None or kr_paths.is_local_only(clean, list(repository["local_only_paths"])):
        raise not_found
    data = storage.read_blob(view.owner_id, view.live.blob_sha(clean) or "")
    if b"\x00" in data[:8000]:
        raise not_found
    rewriter = LinkRewriter(clean, view.paths, view.live)
    text = rewriter.note(data.decode("utf-8", errors="replace"))
    try:
        frontmatter = privacy.parse_frontmatter(data.decode("utf-8", errors="replace")) or {}
    except privacy.Unparseable:
        frontmatter = {}
    start = max(0, int(offset))
    page = text[start : start + PAGE_CHARS]
    end = start + len(page)
    others = _shared_with(view.scope(clean), view.reader.principals, view.row, _Names())
    admitted = view.admitted_by(clean)
    _deliver(session_id, reader_user_id, {view.owner_id: [clean]})
    _audit(
        "knowledge_repository.shared_read",
        reader_user_id,
        view.owner_id,
        surface,
        session_id,
        {
            "path": clean,
            "admitted_by": admitted,
            "commit": view.live.head,
            "member_since": _group_since(reader_user_id, [admitted] if admitted else []),
        },
    )
    title = indexed.get("title")
    return {
        "path": clean,
        "title": rewriter.line(title) if title else None,
        "commit": view.live.head,
        "frontmatter": rewriter.value(_plain(frontmatter)),
        "offset": start,
        "text": page,
        "next_offset": end if end < len(text) else None,
        "total_chars": len(text),
        "origin": ORIGIN,
        "origin_label": _origin_label(view.row, others),
        "owner_email": str(view.row.get("email") or ""),
        "owner_name": _display(view.row),
        "shared_with": others,
    }
