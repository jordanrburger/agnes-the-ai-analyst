from __future__ import annotations

import copy
import hashlib
import posixpath
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from html import escape
from typing import Any
from urllib.parse import unquote

from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import privacy, settings, storage
from src.knowledge_repository.indexer import ensure_current, link_key
from src.knowledge_repository.owner_shares import StopFilter, stop_filter
from src.knowledge_repository.reader import RepositoryReader
from src.knowledge_repository.search import (
    MAX_K,
    PAGE_CHARS,
    RepositoryReadError,
    _LiveLabels,
    _plain,
    _snippet,
    normalize_path,
)

SWITCH = "knowledge_repository_sharing"
ORIGIN = "shared_knowledge"
OWNER_NOT_FOUND = "owner_not_found"
FILE_NOT_FOUND = "file_not_found"
AMBIGUOUS_NAME = "ambiguous_name"
_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}

_MD_TITLE = re.compile(r"""[ \t]+(?:"[^"\n]*"|'[^'\n]*')[ \t]*\Z""")
_HTML_ATTR = re.compile(
    r"""\b(href|src)([ \t]*=[ \t]*)(?:"([^"\n]{0,2048})"|'([^'\n]{0,2048})'|([^\s>"']{1,2048}))""", re.IGNORECASE
)
_CUT_HTML_ATTR = re.compile(r"""\b(?:href|src)[ \t]*=[ \t]*["']?[^"'\s>]{0,2048}\Z""", re.IGNORECASE)
_QUERY_TERM = re.compile(r"[a-z0-9]+")
_REF_DEFINITION = re.compile(r"^([ \t]*\[[^\]\n]{1,1024}\]:[ \t]*)<?(\S+?)>?([ \t].*)?$", re.MULTILINE)
_BARE_NOTE_PATH = re.compile(r"(?<![\w/:.@-])(?:[\w@.-]+/)+[\w@.-]+\.md\b", re.IGNORECASE)
_SLASH_TOKEN = re.compile(r"(?<![\w/:.@-])[\w@.-]+(?:/[\w@.-]+)+")
_EXTERNAL = re.compile(r"^(?:https?:|mailto:|#)", re.IGNORECASE)
_MAX_LINK_DISPLAY = 1024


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
        from app.auth.group_sources import group_labels
        from src.repositories import user_groups_repo, users_repo

        kind, _, value = principal.partition(":")
        if kind == "person":
            row = users_repo().get_by_email_ci(value)
            return _display(row) if row is not None and _active_person(row) else None
        group = user_groups_repo().get(value)
        return group_labels.group_label(group) if group is not None and not group.get("is_system") else None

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


def _replace_wikilinks(text: str, replace: Callable[[str, str], str]) -> str:
    out: list[str] = []
    pos = 0
    closing = -1
    while True:
        start = text.find("[[", pos)
        if start < 0:
            break
        if closing < start + 2:
            closing = text.find("]]", start + 2)
        if closing < 0:
            break
        newline = text.find("\n", start + 2, closing)
        if newline >= 0:
            out.append(text[pos:newline])
            pos = newline
            continue
        begin = start - 1 if start > pos and text[start - 1] == "!" else start
        out.append(text[pos:begin])
        out.append(replace(text[start + 2 : closing], text[begin : closing + 2]))
        pos = closing + 2
    out.append(text[pos:])
    return "".join(out)


def _md_links(text: str) -> Iterator[tuple[int, int, str]]:
    closing = -1
    start = text.find("](")
    while start >= 0:
        if closing < start + 2:
            closing = text.find(")", start + 2)
        if closing < 0:
            return
        if text.find("\n", start + 2, closing) >= 0:
            start = text.find("](", start + 2)
            continue
        target = _MD_TITLE.sub("", text[start + 2 : closing]).strip()
        target = target.removeprefix("<").removesuffix(">").strip()
        if target:
            yield start, closing + 1, target
            start = text.find("](", closing + 1)
        else:
            start = text.find("](", start + 2)


def _replace_md_links(text: str, replace: Callable[[str, str | None], str | None]) -> str:
    out: list[str] = []
    pos = 0
    previous_end = 0
    for start, end, target in _md_links(text):
        depth = 0
        opening = -1
        for i in range(start - 1, max(previous_end, start - _MAX_LINK_DISPLAY) - 1, -1):
            char = text[i]
            if char == "\n":
                break
            if char == "]":
                depth += 1
            elif char == "[":
                if depth == 0:
                    opening = i
                    break
                depth -= 1
        previous_end = end
        replaced = replace(target, text[opening + 1 : start] if opening >= 0 else None)
        if replaced is None:
            continue
        begin = start
        if opening >= 0:
            begin = opening - 1 if opening > pos and text[opening - 1] == "!" else opening
        out.append(text[pos:begin])
        out.append(replaced)
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _strip_cut_links(text: str) -> str:
    head = text.rfind("[[")
    if head >= 0 and text.find("]", head) < 0 and text.find("\n", head) < 0:
        text = text[: head - 1 if head > 0 and text[head - 1] == "!" else head]
    open_target = text.rfind("](")
    if open_target >= 0 and text.find(")", open_target) < 0 and text.find("\n", open_target) < 0:
        opening = text.rfind("[", max(0, open_target - _MAX_LINK_DISPLAY), open_target)
        text = text[: opening if opening >= 0 else open_target]
    text = _CUT_HTML_ATTR.sub("", text)
    pieces = text.rsplit(None, 1)
    if pieces and "/" in pieces[-1]:
        text = text[: len(text) - len(pieces[-1])]
    tail = text.find("]]")
    if tail >= 0 and text.rfind("[", 0, tail) < 0 and text.rfind("\n", 0, tail) < 0:
        text = text[tail + 2 :]
    closes = text.find(")")
    if closes >= 0 and text.rfind("(", 0, closes) < 0 and text.rfind("\n", 0, closes) < 0:
        before = text[:closes]
        if "/" in before or ".md" in before.lower() or not before.split(None, 1)[1:]:
            text = text[closes + 1 :]
    pieces = text.split(None, 1)
    if pieces and "/" in pieces[0]:
        text = text[text.index(pieces[0]) + len(pieces[0]) :]
    return text


def _names(paths: Iterable[str]) -> dict[str, list[str]]:
    names: dict[str, set[str]] = {}
    for path in paths:
        bare = (path[:-3] if path.lower().endswith(".md") else path).lower()
        parts = bare.split("/")
        for end in range(1, len(parts) + 1):
            names.setdefault(parts[end - 1], set()).add("/".join(parts[:end]))
    return {leaf: sorted(found) for leaf, found in names.items()}


def _names_match(names: dict[str, list[str]], key: str) -> bool:
    leaf = key.rsplit("/", 1)[-1]
    return any(name == key or name.endswith(f"/{key}") for name in names.get(leaf, ()))


class LinkRewriter:
    def __init__(self, note_path: str, paths: list[str], live: _LiveLabels) -> None:
        self.note_path = note_path
        self.paths = set(paths)
        self.live = live
        self._by_leaf: dict[str, list[tuple[str, str]]] = {}
        for path in paths:
            bare = (path[:-3] if path.lower().endswith(".md") else path).lower()
            self._by_leaf.setdefault(bare.rsplit("/", 1)[-1], []).append((bare, path))
        self._visible_folders = _names(posixpath.dirname(path) for path in paths)
        self._tree_names = _names(live.blobs)
        self._wanted: set[str] | None = None

    def for_note(self, note_path: str) -> LinkRewriter:
        twin = copy.copy(self)
        twin.note_path = note_path
        return twin

    def _shown(self, path: str) -> bool:
        if self._wanted is not None:
            self._wanted.add(path)
            return False
        return self.live.normal(path)

    def _key_visible(self, target: str) -> bool:
        key = link_key(target)
        if not key:
            return False
        candidates = self._by_leaf.get(key.rsplit("/", 1)[-1], [])
        found = [path for bare, path in candidates if bare == key or bare.endswith(f"/{key}")]
        return len(found) == 1 and self._shown(found[0])

    def _path_visible(self, target: str) -> bool:
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0]).replace("\\", "/")
        if not clean:
            return False
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(self.note_path), clean))
        for candidate in (joined, clean.lstrip("/")):
            for path in (candidate, f"{candidate}.md"):
                if path in self.paths and self._shown(path):
                    return True
        return False

    def _wikilink(self, body: str, whole: str) -> str:
        target, _, display = body.partition("|")
        target = target.partition("#")[0].rstrip("\\").strip()
        if self._key_visible(target):
            return whole
        display = display.strip()
        if display and link_key(display) != link_key(target):
            return display
        return _target_stem(target)

    def _md_link(self, target: str, display: str | None) -> str | None:
        if _EXTERNAL.match(target) or self._path_visible(target):
            return None
        cleaned = (display or "").strip()
        return cleaned or _target_stem(unquote(target.split("#", 1)[0].split("?", 1)[0]))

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

    def _html_attr(self, match: re.Match[str]) -> str:
        value = match.group(3) if match.group(3) is not None else match.group(4) or match.group(5) or ""
        if not value or _EXTERNAL.match(value) or self._path_visible(value) or self._key_visible(value):
            return match.group(0)
        return "".join((match.group(1), match.group(2), '"', escape(_target_stem(value), quote=True), '"'))

    def _prose_token(self, match: re.Match[str]) -> str:
        token = match.group(0)
        key = link_key("/".join(part for part in token.split("/") if part not in (".", "..")))
        if (
            not key
            or not _names_match(self._tree_names, key)
            or _names_match(self._visible_folders, key)
            or self._key_visible(key)
        ):
            return token
        return _target_stem(token)

    def _links(self, text: str) -> str:
        text = _replace_wikilinks(text, self._wikilink)
        text = _replace_md_links(text, self._md_link)
        text = _REF_DEFINITION.sub(self._definition, text)
        text = _HTML_ATTR.sub(self._html_attr, text)
        text = _BARE_NOTE_PATH.sub(self._bare, text)
        return _SLASH_TOKEN.sub(self._prose_token, text)

    def _prime(self, text: str, *, slash_tokens: bool = False) -> None:
        self._wanted = set()
        try:
            self._links(text)
            if slash_tokens:
                _SLASH_TOKEN.sub(self._slash_token, text)
            wanted = sorted(self._wanted)
        finally:
            self._wanted = None
        self.live.prime(wanted)

    def line(self, text: str) -> str:
        self._prime(text)
        return self._links(text)

    def chunk(self, text: str) -> str:
        return self.line(_strip_cut_links(text))

    def note(self, text: str) -> str:
        self._prime(text, slash_tokens=True)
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
            self._prime(value, slash_tokens=True)
            return _SLASH_TOKEN.sub(self._slash_token, self._links(value))
        return value


@dataclass
class _OwnerView:
    row: dict[str, Any]
    reader: RepositoryReader
    paths: list[str]
    stops: StopFilter
    live: _LiveLabels = field(init=False)
    _rewriter: LinkRewriter | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.live = _LiveLabels(str(self.row["id"]), self.reader.principals, self.stops.narrow)

    @property
    def owner_id(self) -> str:
        return str(self.row["id"])

    def scope(self, path: str) -> Any:
        label = self.live.label(path)
        return self.stops.scope(path, label.federation_scope) if label is not None else "none"

    def admitted_by(self, path: str) -> str | None:
        label = self.live.label(path)
        return next(iter(self.live.admits(path, label)), None) if label is not None else None

    def rewriter(self, note_path: str) -> LinkRewriter:
        if self._rewriter is None:
            self._rewriter = LinkRewriter(note_path, self.paths, self.live)
        return self._rewriter.for_note(note_path)


def _open(reader_user_id: str, owner_row: dict[str, Any], session_id: str | None) -> _OwnerView | None:
    reader = RepositoryReader.shared(reader_user_id, str(owner_row["id"]), session_id)
    if not reader.principals:
        return None
    stops = stop_filter(reader)
    paths = [path for path in _index().all_paths(reader=reader) if not stops.blocks_all(path)]
    return _OwnerView(row=owner_row, reader=reader, paths=paths, stops=stops) if paths else None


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
        if not reader.principals:
            continue
        stops = stop_filter(reader)
        if any(not stops.blocks_all(path) for path in _index().all_paths(reader=reader)):
            return True
    return False


def _deliver(session_id: str | None, reader_user_id: str, owner_paths: dict[str, list[str]]) -> None:
    if not session_id or not owner_paths:
        return
    from app.chat.session_export import drop_withheld_exports
    from src.repositories import chat_session_repo
    from src.source_access.session_audience import claim_private_for_shared_read

    claim_private_for_shared_read(session_id, reader_user_id)
    repo = chat_session_repo()
    session = repo.get_session(session_id)
    drop_withheld_exports(reader_user_id, [session_id, getattr(session, "delegated_from", None) or ""])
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
            others = list(
                dict.fromkeys(
                    name
                    for note in notes
                    for name in _shared_with(view.scope(note), view.reader.principals, view.row, names)
                )
            )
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
    from src.ingest.embeddings import embed_builtin_query
    from src.ingest.retrieval import rank_chunks

    candidates = _index().search_candidates(reader=view.reader, query=query, path_prefix=prefix)
    if not candidates:
        return [], "low"
    view.live.prime([chunk["path"] for chunk in candidates])
    terms = set(_QUERY_TERM.findall(query.lower()))
    current: list[dict[str, Any]] = []
    for chunk in candidates:
        path = chunk["path"]
        if not view.live.normal(path) or view.live.blob_sha(path) != chunk.get("blob_sha"):
            continue
        rewriter = view.rewriter(path)
        text = rewriter.chunk(chunk.get("text") or "")
        if terms & set(_QUERY_TERM.findall(text.lower())):
            current.append(
                {
                    **chunk,
                    "text": text,
                    "title": rewriter.line(chunk["title"]) if chunk.get("title") else None,
                    "section_path": rewriter.line(chunk["section_path"]) if chunk.get("section_path") else None,
                }
            )
    return (
        rank_chunks(current, query, k=k, q_vec=embed_builtin_query(query), builtin_vectors=True)
        if current
        else ([], "low")
    )


def _hit(view: _OwnerView, score: float, chunk: dict[str, Any], query: str, names: _Names) -> dict[str, Any]:
    path = chunk["path"]
    others = _shared_with(view.scope(path), view.reader.principals, view.row, names)
    return {
        "path": path,
        "title": chunk.get("title"),
        "section": chunk.get("section_path"),
        "snippet": _snippet(chunk.get("text") or "", query),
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
        owner_current = ensure_current(view.owner_id, repository)
        pending = pending or not owner_current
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
        "retrieval_mode": retrieval_mode(builtin=True),
        "confidence": confidence,
        "index_pending": pending,
        "results": results,
    }


def _repository_row(owner_id: str) -> dict[str, Any] | None:
    from src.repositories import knowledge_repositories_repo

    return knowledge_repositories_repo().get(reader=RepositoryReader.owner(owner_id))


_LIST_HINTS = {
    "cli": "`agnes knowledge-repo shared` lists what is",
    "mcp": "shared_with_me lists what is",
    "chat": "shared_with_me lists what is",
}
_LEADING_DOTS = re.compile(r"^(?:\.{1,2}/)+")
_MAX_CHOICES = 10


def note_not_shared(surface: str) -> RepositoryReadError:
    hint = _LIST_HINTS.get(surface, "GET /api/v1/me/shared-knowledge lists what is")
    return RepositoryReadError(FILE_NOT_FOUND, 404, f"No note by that path or name is shared with you; {hint}")


def _visible_targets(view: _OwnerView, path: str) -> list[str]:
    target = unquote(path.strip().split("#", 1)[0].split("?", 1)[0]).replace("\\", "/")
    key = link_key(_LEADING_DOTS.sub("", target))
    if not key:
        return []
    view.live.prime(view.paths)
    found = []
    for candidate in view.paths:
        bare = (candidate[:-3] if candidate.lower().endswith(".md") else candidate).lower()
        if (bare == key or bare.endswith(f"/{key}")) and view.live.normal(candidate):
            found.append(candidate)
    return sorted(found)


def _which_one(paths: list[str]) -> RepositoryReadError:
    shown = paths[:_MAX_CHOICES]
    more = f" and {len(paths) - len(shown)} more" if len(paths) > len(shown) else ""
    return RepositoryReadError(
        AMBIGUOUS_NAME,
        409,
        f"That name matches more than one note shared with you: {', '.join(shown)}{more}. Read one by its full path",
        {"candidates": shown},
    )


def read_shared(
    reader_user_id: str, owner: str, path: str, *, offset: int, session_id: str | None, surface: str
) -> dict[str, Any]:
    view = _named_view(reader_user_id, owner, session_id)
    not_found = note_not_shared(surface)
    try:
        exact: str | None = normalize_path(path)
    except RepositoryReadError:
        exact = None
    indexed = _index().file(reader=view.reader, path=exact) if exact else None
    if exact is not None and indexed is not None and view.live.normal(exact):
        clean = exact
    else:
        found = _visible_targets(view, path)
        if len(found) > 1:
            _deliver(session_id, reader_user_id, {view.owner_id: []})
            _audit(
                "knowledge_repository.shared_listed",
                reader_user_id,
                None,
                surface,
                session_id,
                {"owners": 1, "owner_user_ids": [view.owner_id]},
            )
            raise _which_one(found)
        if not found:
            if exact is None:
                normalize_path(path)
            raise not_found
        clean = found[0]
        indexed = _index().file(reader=view.reader, path=clean)
        if indexed is None:
            raise not_found
    repository = _repository_row(view.owner_id)
    if repository is None or kr_paths.is_local_only(clean, list(repository["local_only_paths"])):
        raise not_found
    data = storage.read_blob(view.owner_id, view.live.blob_sha(clean) or "")
    if b"\x00" in data[:8000]:
        raise not_found
    rewriter = view.rewriter(clean)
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
    title = indexed.get("title") if indexed.get("blob_sha") == view.live.blob_sha(clean) else None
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
