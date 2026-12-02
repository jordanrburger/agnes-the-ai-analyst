from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from src.sharepoint_access import dependencies
from src.sharepoint_access.dependencies import SubjectKind

logger = logging.getLogger(__name__)

RECENT_TURNS_ON_UNRESOLVED = 3
_NODE_LIST_KEYS = ("subjects", "nodes")
_EDGE_LIST_KEYS = ("edges",)


class TurnMarksUnavailable(Exception):
    pass


class ManagedDocumentChatUnavailable(TurnMarksUnavailable):
    pass


@dataclass
class TurnCollector:
    session_id: str | None = None
    state: Any = None
    file_ids: set[str] = field(default_factory=set)
    files: set[tuple[str, str]] = field(default_factory=set)
    revisions: set[tuple[str, str]] = field(default_factory=set)
    managed_files: set[tuple[str, str]] = field(default_factory=set)
    subjects: dict[SubjectKind, set[str]] = field(default_factory=dict)
    source_sessions: set[str] = field(default_factory=set)
    failed: bool = False

    @property
    def empty(self) -> bool:
        return (
            not self.file_ids
            and not self.files
            and not self.revisions
            and not self.managed_files
            and not any(self.subjects.values())
            and not self.source_sessions
            and not self.failed
        )

    def clear(self) -> None:
        self.file_ids.clear()
        self.files.clear()
        self.revisions.clear()
        self.managed_files.clear()
        self.subjects.clear()
        self.source_sessions.clear()
        self.failed = False

    def resolve_session(self) -> str | None:
        if self.session_id is None and self.state is not None:
            self.session_id = session_from_state(self.state)
        return self.session_id


_COLLECTOR: ContextVar[TurnCollector | None] = ContextVar("sp_turn_collector", default=None)


@contextlib.contextmanager
def collecting(session_id: str | None = None, state: Any = None) -> Iterator[TurnCollector]:
    collector = TurnCollector(session_id=session_id, state=state)
    token = _COLLECTOR.set(collector)
    try:
        yield collector
    finally:
        _COLLECTOR.reset(token)


def chat_bound() -> bool:
    collector = _COLLECTOR.get()
    return collector is not None and collector.resolve_session() is not None


def note_files(file_ids: Iterable[Any]) -> None:
    collector = _COLLECTOR.get()
    if collector is None:
        return
    collector.file_ids.update(str(file_id) for file_id in file_ids if file_id)


def note_file_revisions(files: Iterable[tuple[str, str]]) -> None:
    collector = _COLLECTOR.get()
    if collector is not None:
        collector.revisions.update(files)


def note_managed_file_revisions(files: Iterable[tuple[str, str]]) -> None:
    collector = _COLLECTOR.get()
    if collector is not None:
        collector.managed_files.update(files)


def note_subjects(kind: SubjectKind, subject_ids: Iterable[str]) -> None:
    collector = _COLLECTOR.get()
    if collector is None:
        return
    collector.subjects.setdefault(kind, set()).update(s for s in subject_ids if s)


def note_session_outputs(session_id: str) -> None:
    collector = _COLLECTOR.get()
    if collector is None or not session_id:
        return
    collector.source_sessions.add(session_id)


def note_memory_items(items: Iterable[Mapping[str, Any]]) -> None:
    note_subjects(
        SubjectKind.MEMORY_REVISION,
        (f"{item['id']}:{item['revision']}" for item in items if item.get("id") and item.get("revision") is not None),
    )


def note_digests(digests: Iterable[Mapping[str, Any]]) -> None:
    from src.sharepoint_access.manifest import digest_subject_id

    note_subjects(SubjectKind.DIGEST_VERSION, (digest_subject_id(d) for d in digests if d.get("id")))


def note_search_hits(hits: Iterable[Mapping[str, Any]]) -> None:
    hits = list(hits)
    note_files(hit.get("file_id") for hit in hits)
    note_memory_items(hit for hit in hits if hit.get("type") == "knowledge")


def note_graph_result(scope: Any, result: Any) -> None:
    collector = _COLLECTOR.get()
    if collector is None or not isinstance(result, Mapping) or collector.resolve_session() is None:
        return
    node_ids: set[str] = set()
    edge_ids: set[str] = set()
    _walk_graph(result, node_ids, edge_ids, collector.file_ids)
    if not node_ids and not edge_ids:
        return
    try:
        collector.files.update(scope.sharepoint_claim_files(sorted(node_ids), sorted(edge_ids)))
    except Exception:
        logger.warning("sharepoint turn marks: graph evidence lookup failed", exc_info=True)
        collector.failed = True


def _walk_graph(value: Any, node_ids: set[str], edge_ids: set[str], file_ids: set[str]) -> None:
    if isinstance(value, Mapping):
        file_id = value.get("corpus_file_id")
        if isinstance(file_id, str) and file_id:
            file_ids.add(file_id)
        subject_id = value.get("subject_id")
        if isinstance(subject_id, str) and subject_id:
            node_ids.add(subject_id)
        for key, item in value.items():
            if key in _NODE_LIST_KEYS and isinstance(item, list):
                node_ids.update(str(i["id"]) for i in item if isinstance(i, Mapping) and i.get("id"))
            elif key in _EDGE_LIST_KEYS and isinstance(item, list):
                edge_ids.update(str(i["id"]) for i in item if isinstance(i, Mapping) and i.get("id"))
            _walk_graph(item, node_ids, edge_ids, file_ids)
    elif isinstance(value, list):
        for item in value:
            _walk_graph(item, node_ids, edge_ids, file_ids)


def session_from_state(state: Any) -> str | None:
    if isinstance(state, Mapping):
        payload = state.get("token_payload")
        stashed = state.get("chat_session_id")
    else:
        payload = getattr(state, "token_payload", None)
        stashed = getattr(state, "chat_session_id", None)
    if isinstance(payload, dict):
        for key in ("chat_session_id", "driving_chat_session_id"):
            claim = payload.get(key)
            if isinstance(claim, str) and claim:
                return claim
    return stashed if isinstance(stashed, str) and stashed else None


def session_for_token(token: str) -> str | None:
    from app.auth.jwt import verify_token

    try:
        payload = verify_token(token) or {}
    except Exception:
        logger.debug("sharepoint turn marks: token not decodable", exc_info=True)
        return None
    return session_from_state({"token_payload": payload})


async def run_graph_marked(
    session_id: str | None, scope: Any, call: Callable[..., Any], *args: Any, **kwargs: Any
) -> Any:
    if session_id is None:
        return await asyncio.to_thread(call, scope, *args, **kwargs)
    with collecting(session_id=session_id) as collector:
        result = await asyncio.to_thread(call, scope, *args, **kwargs)
        await asyncio.to_thread(note_graph_result, scope, result)
        await asyncio.to_thread(flush, collector)
    return result


def flush(collector: TurnCollector) -> None:
    if collector.empty or collector.resolve_session() is None:
        return
    from src.repositories import use_pg

    if not use_pg():
        return
    enforced = dependencies.protected_documents_enabled()
    try:
        _flush(collector)
        collector.clear()
    except ManagedDocumentChatUnavailable:
        raise
    except TurnMarksUnavailable:
        if enforced:
            raise
    except Exception:
        logger.warning("sharepoint turn marks: flush failed for session %s", collector.session_id, exc_info=True)
        if enforced:
            raise TurnMarksUnavailable(collector.session_id) from None


def _flush(collector: TurnCollector) -> None:
    session_id = str(collector.session_id)
    files = set(collector.files)
    managed = set(collector.managed_files)
    try:
        from src.repositories import document_reader_access_repo, sp_origin_repo

        candidates = collector.file_ids | {f for f, _ in collector.revisions}
        managed.update(document_reader_access_repo().file_hashes(candidates))
        protected = dict(sp_origin_repo().sharepoint_file_hashes(candidates)) | dict(managed)
        if any(file_id in protected and protected[file_id] != sha for file_id, sha in collector.revisions):
            raise TurnMarksUnavailable(session_id)
        files.update(protected.items())
        for kind, ids in collector.subjects.items():
            files.update(dependencies.file_rows(kind, sorted(ids)))
        for source in sorted(collector.source_sessions - {session_id}):
            turn_ids = session_turn_ids(source)
            if not all(turn_record_known(t) for t in turn_ids):
                collector.failed = True
            files.update(dependencies.file_rows(SubjectKind.CHAT_TURN, turn_ids))
        if files - set(protected.items()):
            inherited = dict(document_reader_access_repo().file_hashes(f for f, _ in files - set(protected.items())))
            managed.update((f, sha) for f, sha in files if f in inherited)
    except TurnMarksUnavailable:
        raise
    except Exception:
        logger.warning("sharepoint turn marks: file lookup failed for session %s", session_id, exc_info=True)
        collector.failed = True
        if dependencies.protected_documents_enabled():
            raise TurnMarksUnavailable(session_id) from None
    if managed:
        try:
            dependencies.mark_managed_session(session_id, managed)
            active_turn = open_turn_id(session_id)
            if active_turn:
                dependencies.add(SubjectKind.CHAT_TURN, active_turn, sorted(files), anchored=True)
        except Exception:
            logger.warning("Managed document session dependencies could not be recorded", exc_info=True)
        raise ManagedDocumentChatUnavailable(session_id)
    if not files and not collector.failed:
        return
    turn_id = open_turn_id(session_id)
    if turn_id is None:
        logger.warning(
            "sharepoint turn marks: no open turn for session %s; marking its recent turns unknown", session_id
        )
        _fail_turns(_recent_turn_ids(session_id), session_id)
        return
    if collector.failed:
        _fail_turns([turn_id], session_id)
        return
    try:
        dependencies.add(SubjectKind.CHAT_TURN, turn_id, sorted(files), anchored=True)
    except Exception:
        logger.warning("sharepoint turn marks: write failed for turn %s", turn_id, exc_info=True)
        _fail_turns([turn_id], session_id)


def open_turn_id(session_id: str) -> str | None:
    from app.chat.turn_context import read_turn

    turn = read_turn(session_id)
    if turn is None or turn.is_open() is not True:
        return None
    return turn.turn_id


def session_turn_ids(session_id: str) -> list[str]:
    from src.repositories import chat_message_repo

    repo = chat_message_repo()
    turn_ids: dict[str, None] = {}
    after_id = None
    while True:
        page = repo.list_messages(session_id, after_id=after_id, limit=500)
        for message in page:
            if getattr(message, "role", None) == "user" and message.turn_id:
                turn_ids[message.turn_id] = None
        if len(page) < 500:
            return list(turn_ids)
        after_id = page[-1].id


def _recent_turn_ids(session_id: str) -> list[str]:
    from src.repositories import chat_message_repo

    try:
        messages = chat_message_repo().list_recent_messages(session_id, limit=20)
    except Exception:
        logger.warning("sharepoint turn marks: recent turns unreadable for session %s", session_id, exc_info=True)
        raise TurnMarksUnavailable(session_id) from None
    turn_ids = [m.turn_id for m in messages if getattr(m, "role", None) == "user" and m.turn_id]
    return list(dict.fromkeys(turn_ids))[:RECENT_TURNS_ON_UNRESOLVED]


def _fail_turns(turn_ids: list[str], session_id: str) -> None:
    if not turn_ids:
        raise TurnMarksUnavailable(session_id)
    for turn_id in turn_ids:
        fail_turn(turn_id)


def fail_turn(turn_id: str) -> None:
    fail_subject(SubjectKind.CHAT_TURN, turn_id)


def fail_subject(kind: SubjectKind, subject_id: str) -> None:
    try:
        dependencies.mark_unknown(kind, subject_id)
        return
    except Exception:
        logger.warning("sharepoint turn marks: unknown marker failed for %s %s", kind, subject_id, exc_info=True)
    try:
        dependencies.delete(kind, subject_id)
    except Exception:
        logger.exception("sharepoint turn marks: %s %s keeps a record that may be incomplete", kind, subject_id)
        raise TurnMarksUnavailable(subject_id) from None


def open_record(turn_id: str, pushed: Iterable[tuple[str, str]] = ()) -> None:
    dependencies.add(SubjectKind.CHAT_TURN, turn_id, [])
    files = sorted(set(pushed))
    if files:
        dependencies.add(SubjectKind.CHAT_TURN, turn_id, files, anchored=True)


def add_subject_files(kind: SubjectKind, subject_id: str, files: Iterable[tuple[str, str]]) -> None:
    rows = sorted(set(files))
    if rows:
        dependencies.add(kind, subject_id, rows, anchored=True)


def add_files(turn_id: str, files: Iterable[tuple[str, str]]) -> None:
    rows = sorted(set(files))
    if not rows:
        return
    try:
        dependencies.add(SubjectKind.CHAT_TURN, turn_id, rows, anchored=True)
    except Exception:
        logger.warning("sharepoint turn marks: write failed for turn %s", turn_id, exc_info=True)
        fail_turn(turn_id)


def turn_record_known(turn_id: str) -> bool:
    return record_known(SubjectKind.CHAT_TURN, turn_id)


def record_known(kind: SubjectKind, subject_id: str) -> bool:
    states = dependencies.states_for(kind, [subject_id]).get(subject_id, [])
    kinds = {state["record_kind"] for state in states}
    return bool(kinds) and "unknown" not in kinds and ("none" in kinds or "legacy" in kinds)
