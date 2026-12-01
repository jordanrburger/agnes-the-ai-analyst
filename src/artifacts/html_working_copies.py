from __future__ import annotations

import difflib
import functools
import hashlib
import re
from typing import Any

from src.artifacts import artifact_edit as editing
from src.artifacts import text_edit
from src.artifacts.errors import (
    ArtifactError,
    BaseNotHead,
    InsufficientLevel,
    KindMismatch,
    NotFound,
    WorkingCopyNotFound,
)
from src.artifacts.working_copy_turns import turn_spans
from src.repositories.artifact_html_working_copies_pg import CopyReplaced
from src.repositories.artifact_html_working_copies_pg import RevisionMismatch as RepoConflict

SWITCH = "artifact_agnes_panel"
REQUIRED_SWITCHES = ("artifact_viewer", editing.SWITCH)
KINDS = ("html", "composed")


class AgnesPanelDisabled(NotFound):
    CODE = "artifact_agnes_panel_disabled"
    STATUS = 404


class WorkingCopyStale(ArtifactError):
    def __init__(self, message: str, extra: dict[str, Any], hint: str | None = None) -> None:
        super().__init__(
            "working_copy_stale",
            409,
            message,
            hint=hint
            or "publish with overwrite to replace the newer version, or discard the working copy and start again",
            extra=extra,
        )


class RevisionMismatch(ArtifactError):
    def __init__(self, expected: int, current: int) -> None:
        super().__init__(
            "working_copy_revision_mismatch",
            409,
            f"the working copy is at revision {current}, not {expected}",
            hint="read the working copy again and retry against its current revision",
            extra={"expected_revision": expected, "revision": current},
        )


class UndoOverlaps(ArtifactError):
    def __init__(self) -> None:
        super().__init__(
            "working_copy_undo_overlaps",
            409,
            "a newer change edits the same text, so this change can't be undone on its own",
            hint="undo the newer change first",
        )


_TOKENS = re.compile(r"\w+|\s+|[^\w\s]", re.UNICODE)
UNDO_WINDOW_CHARS = 20_000
UNDO_MARGIN_CHARS = 64
UNDO_CONTEXTS = (16, 64, 256)
HTML_LISTED = 50


def _prefix(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    low, high = 0, limit
    while low < high:
        mid = (low + high + 1) // 2
        if a[:mid] == b[:mid]:
            low = mid
        else:
            high = mid - 1
    return low


def _suffix(a: str, b: str, floor: int) -> int:
    limit = min(len(a), len(b)) - floor
    low, high = 0, max(limit, 0)
    while low < high:
        mid = (low + high + 1) // 2
        if a[len(a) - mid :] == b[len(b) - mid :]:
            low = mid
        else:
            high = mid - 1
    return low


def _covering(blocks: list[Any], start: int, end: int) -> int | None:
    for block in blocks:
        if block.size and block.a <= start and end <= block.a + block.size:
            return block.b + (start - block.a)
    return None


def _tokens_revert(before: str, after: str, current: str) -> str | None:
    old = _TOKENS.findall(before)
    new = _TOKENS.findall(after)
    now = _TOKENS.findall(current)
    blocks = difflib.SequenceMatcher(a=new, b=now, autojunk=False).get_matching_blocks()
    result = list(now)
    edits = [op for op in difflib.SequenceMatcher(a=new, b=old, autojunk=False).get_opcodes() if op[0] != "equal"]
    for _, a1, a2, b1, b2 in reversed(edits):
        at = _covering(blocks, max(a1 - 1, 0), min(a2 + 1, len(new)))
        if at is None:
            return None
        start = at + (a1 - max(a1 - 1, 0))
        result[start : start + (a2 - a1)] = old[b1:b2]
    return "".join(result)


def revert_step(before: str, after: str, current: str) -> str | None:
    if current == after:
        return before
    if before == after:
        return current
    head = _prefix(before, after)
    tail = _suffix(before, after, head)
    end = len(after) - tail
    middle = before[head : len(before) - tail]
    same_head = _prefix(after, current)
    if same_head > end:
        return current[:head] + middle + current[end:]
    same_tail = _suffix(after, current, same_head)
    if same_tail > len(after) - head:
        shift = len(current) - len(after)
        return current[: head + shift] + middle + current[end + shift :]
    for context in UNDO_CONTEXTS:
        left = max(0, head - context)
        piece = after[left : end + context]
        found = current.find(piece)
        if found < 0:
            break
        if current.find(piece, found + 1) < 0:
            at = found + (head - left)
            return current[:at] + middle + current[at + (end - head) :]
    cut = max(0, min(head, same_head) - UNDO_MARGIN_CHARS)
    keep = max(0, min(tail, same_tail) - UNDO_MARGIN_CHARS)
    window = (before[cut : len(before) - keep], after[cut : len(after) - keep], current[cut : len(current) - keep])
    if max(len(part) for part in window) > UNDO_WINDOW_CHARS:
        return None
    reverted = _tokens_revert(*window)
    if reverted is None:
        return None
    return current[:cut] + reverted + current[len(current) - keep :]


@functools.lru_cache(maxsize=1024)
def _step_undoable(copy_id: str, before_revision: int, after_revision: int, current_revision: int) -> bool:
    repo = _repo()
    before = repo.revision(copy_id, before_revision)
    after = repo.revision(copy_id, after_revision)
    current = repo.revision(copy_id, current_revision)
    if before is None or after is None or current is None:
        return False
    return revert_step(before["html"], after["html"], current["html"]) is not None


def enabled() -> bool:
    from app.switches import switch_value

    return all(bool(switch_value(name)) for name in (SWITCH, *REQUIRED_SWITCHES))


def differs_from_start(copy: dict, revisions: list[dict]) -> bool:
    shas = {row["revision"]: row["html_sha256"] for row in revisions}
    return 0 not in shas or shas.get(int(copy["revision"])) != shas[0]


def require_enabled() -> None:
    if not enabled():
        raise AgnesPanelDisabled("Working copies are turned off on this instance")


def _repo() -> Any:
    from src.repositories import artifact_html_working_copies_repo

    return artifact_html_working_copies_repo()


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _parts_json(parts: Any) -> dict[str, Any]:
    return {"design": parts.design, "behaviour": parts.behaviour, "content": parts.content, "data": parts.data}


def _parts_of(raw: dict[str, Any]) -> Any:
    from src.artifacts import composed as model

    return model.Parts(
        design=raw["design"], behaviour=raw["behaviour"], content=raw["content"], data=dict(raw.get("data") or {})
    )


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _quote(text: str, limit: int = 70) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "\u2026"


class HtmlWorkingCopies:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts
        self.editor = editing.ArtifactEditor(artifacts)

    def _owner(self, actor: Any) -> str:
        user_id = self.artifacts._user_id(actor, required=False)
        if not user_id:
            raise InsufficientLevel(
                "A working copy belongs to a signed-in person",
                hint="edit as the person, or publish a version instead",
            )
        return str(user_id)

    def _artifact(self, actor: Any, artifact_id: str) -> dict:
        from app.artifacts.access import at_least

        require_enabled()
        artifact = self.editor._target(actor, artifact_id)
        if not at_least(self.artifacts._level(actor, artifact), "manage"):
            raise InsufficientLevel(
                "A working copy needs manage access to the artifact",
                hint="ask the owner for manage access, or edit with to version, which publishes a new version",
            )
        return artifact

    def _writable(self, actor: Any, artifact_id: str) -> dict:
        artifact = self._artifact(actor, artifact_id)
        self.artifacts._refuse_if_trashed(artifact)
        editing._refuse_final(artifact)
        if artifact.get("content_kind") == "sheet":
            raise KindMismatch("this artifact is a Sheet; working copies hold HTML artifacts only")
        return artifact

    def _copy(self, actor: Any, artifact_id: str) -> dict:
        copy = _repo().get(artifact_id, self._owner(actor))
        if copy is None:
            raise WorkingCopyNotFound("You have no working copy of this artifact")
        return copy

    def _head(self, artifact_id: str) -> int | None:
        live, _ = self.editor._newest(artifact_id)
        return live

    def _readers(self, artifact_id: str, head: int | None) -> tuple[bool, int | None]:
        parent = self.artifacts.repo.get(artifact_id) or {}
        pinned = parent.get("head_mode") == "pinned"
        shown = parent.get("head_version") if pinned and parent.get("head_version") is not None else head
        return pinned, shown

    def _view(self, copy: dict, head: int | None) -> dict:
        pinned, shown = self._readers(copy["artifact_id"], head)
        return {
            "id": copy["id"],
            "artifact_id": copy["artifact_id"],
            "kind": copy["kind"],
            "base_version": copy["base_version"],
            "head_version": head,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "stale": head is not None and head != copy["base_version"],
            "revision": copy["revision"],
            "created_at": copy["created_at"],
            "updated_at": copy["updated_at"],
        }

    @staticmethod
    def _revision_view(row: dict) -> dict:
        receipt = row.get("receipt") or {}
        return {
            "revision": row["revision"],
            "content_sha256": row["html_sha256"],
            "text_changes": receipt.get("text_changes"),
            "summary": receipt.get("summary"),
            "restored_from": row.get("restored_from"),
            "undid": receipt.get("undid"),
            "chat_session_id": row.get("chat_session_id"),
            "turn_id": row.get("turn_id"),
            "created_at": row["created_at"],
        }

    def get(self, *, actor: Any, artifact_id: str, revision: int | None = None, content: bool = False) -> dict:
        self._artifact(actor, artifact_id)
        copy = self._copy(actor, artifact_id)
        view = self._view(copy, self._head(artifact_id))
        rows = _repo().list_revisions(copy["id"])
        view["revisions"] = [self._revision_view(row) for row in rows]
        view["turns"] = self._undoable(copy, turn_spans(view["revisions"]))
        view["has_changes"] = differs_from_start(copy, rows)
        view["changes"] = self._counted(copy)
        if content:
            row = _repo().revision(copy["id"], copy["revision"] if revision is None else revision)
            if row is None:
                raise ArtifactError("working_copy_revision_not_found", 404, f"revision {revision} is not kept")
            view["content"] = {"html": row["html"], "companion": row["companion"], "parts": row["parts"]}
        return view

    @staticmethod
    def _undoable(copy: dict, turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
        current_revision = int(copy["revision"])
        if copy["kind"] != "html":
            return turns
        for turn in turns:
            after_revision = int(turn["after_revision"])
            if not turn["clean"] or after_revision == current_revision:
                continue
            turn["undoable"] = _step_undoable(
                str(copy["id"]), int(turn["before_revision"]), after_revision, current_revision
            )
        return turns

    @staticmethod
    def _counted(copy: dict) -> dict[str, Any]:
        from src.artifacts.visual_diff import change_items, removed_words

        repo = _repo()
        start = repo.revision(copy["id"], 0)
        current = repo.revision(copy["id"], int(copy["revision"]))
        if start is None or current is None:
            return {"text": 0, "formatting": 0, "items": []}
        found = [
            change for items in removed_words(current["html"], start["html"], merged=True).values() for change in items
        ]
        return {"text": len(found), "formatting": 0, "items": change_items(found)}

    def preview_source(
        self, actor: Any, working_copy_id: str, revision: int, vs_revision: int | None = None
    ) -> dict[str, Any]:
        repo = _repo()
        owner = self._owner(actor)
        copy = repo.get_by_id(working_copy_id)
        if copy is None or copy["owner_user_id"] != owner:
            raise WorkingCopyNotFound("You have no such working copy")
        self._artifact(actor, copy["artifact_id"])
        wanted = [revision] if vs_revision is None else [revision, vs_revision]
        for number in wanted:
            if repo.revision(copy["id"], number) is None:
                raise ArtifactError("working_copy_revision_not_found", 404, f"revision {number} is not kept")
        return copy

    def _seed(self, artifact_id: str, base: int) -> tuple[str, dict[str, Any]]:
        from src.artifacts.composed_publish import ComposedArtifacts

        row = self.editor._version(artifact_id, base)
        if row.get("source_type") != "html":
            raise editing._not_html()
        loaded = ComposedArtifacts(self.artifacts).load(artifact_id, base)
        if loaded is not None:
            document, markdown = self.editor._load(row)
            return "composed", {
                "html": document,
                "companion": markdown,
                "parts": _parts_json(loaded.parts),
                "html_sha256": _sha(document),
            }
        document, companion = self.editor._load(row)
        return "html", {"html": document, "companion": companion, "parts": None, "html_sha256": _sha(document)}

    def _answer(self, copy: dict, revision: dict, *, replayed: bool) -> dict:
        head = self._head(copy["artifact_id"])
        pinned, shown = self._readers(copy["artifact_id"], head)
        return {
            "artifact_id": copy["artifact_id"],
            "target": "working_copy",
            "working_copy_id": copy["id"],
            "working_copy_revision": int(revision["revision"]),
            "base_version": copy["base_version"],
            "head_version": head,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "replayed": replayed,
            "receipt": dict(revision["receipt"]),
        }

    @staticmethod
    def _sentence(pairs: list[tuple[str, str]], text_changes: int, details: dict[str, Any]) -> str:
        if len(pairs) == 1:
            old, new = (_quote(text) for text in pairs[0])
            return f"Changed \u201c{old}\u201d to \u201c{new}\u201d. Only you see this until you publish."
        if text_changes > 1:
            return f"Made {text_changes} changes. Only you see them until you publish."
        if text_changes == 1 or details.get("data_changed"):
            return "Made 1 change. Only you see this until you publish."
        return "Made a change. Only you see this until you publish."

    def _receipt(
        self,
        kind: str,
        revision: int,
        base: int,
        shown: int | None,
        pinned: bool,
        details: dict[str, Any],
        text_changes: int,
        pairs: list[tuple[str, str]],
    ) -> dict:
        receipt: dict[str, Any] = {
            "working_copy_revision": revision,
            "from_version": base,
            "base_version": base,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "parts": details.get("parts") or {},
            "markup_unchanged": bool(details.get("markup_unchanged")),
            "text_changes": text_changes,
            "notice": f"{editing.NOTICE} Readers still see v{shown}; publish the unpublished changes to make them a new version.",
        }
        facts = [_count(text_changes, "text change")]
        if kind == "composed":
            for label in ("design", "behaviour", "structure"):
                unchanged = bool(details.get(f"{label}_unchanged"))
                receipt[f"{label}_unchanged"] = unchanged
                facts.append(f"{label} {'unchanged' if unchanged else 'changed'}")
            changed = list(details.get("data_changed") or [])
            receipt.update(kind="composed", data_changed=changed, warnings=list(details.get("warnings") or []))
            facts.append(f"data changed: {', '.join(changed)}" if changed else "data unchanged")
        else:
            facts.append("markup unchanged" if receipt["markup_unchanged"] else "markup changed")
            companion = (receipt["parts"].get("companion") or {}).get("state")
            if companion == "patched":
                facts.append("Markdown companion patched")
        receipt["technical_summary"] = (
            f"Working copy revision {revision} from v{base}: {', '.join(facts)}; the look was not checked."
        )
        receipt["summary"] = HtmlWorkingCopies._sentence(pairs, text_changes, details)
        return receipt

    def apply(
        self,
        *,
        actor: Any,
        artifact_id: str,
        base_version: int,
        ops: list[dict[str, Any]],
        key_sha256: str,
        request_sha256: str,
        chat_session_id: str | None = None,
        turn_id: str | None = None,
    ) -> dict:
        from src import request_memo

        artifact = self._writable(actor, artifact_id)
        owner = self._owner(actor)
        repo = _repo()
        existing = repo.get(artifact_id, owner)
        if existing is not None:
            replay = repo.revision_by_key(existing["id"], key_sha256)
            if replay is not None:
                if replay["request_sha256"] != request_sha256:
                    raise ArtifactError(
                        "idempotency_conflict",
                        409,
                        "This idempotency_key was already used for a different edit",
                        hint="use a fresh idempotency_key for a new edit",
                    )
                return self._answer(existing, replay, replayed=True)
        live, _ = self.editor._newest(artifact_id)
        if live is None:
            raise NotFound("The artifact has no published version")
        if existing is not None:
            base = int(existing["base_version"])
            if base_version != base:
                raise BaseNotHead(
                    f"base_version v{base_version} is not the version this working copy started from, v{base}",
                    hint="edit against the working copy's base_version",
                    extra={"head_version": base, "base_version": base_version},
                )
            current = repo.revision(existing["id"], int(existing["revision"]))
            kind = existing["kind"]
            expected = int(existing["revision"])
            seed = None
            state = {
                "html": current["html"],
                "companion": current["companion"],
                "parts": current["parts"],
                "html_sha256": current["html_sha256"],
            }
        else:
            if base_version > live:
                raise BaseNotHead(
                    f"base_version v{base_version} is ahead of the newest version v{live}",
                    hint="re-read the current version and edit against it",
                    extra={"head_version": live, "base_version": base_version},
                )
            self.artifacts._refuse_stale_base(base_version, int(live))
            base = int(live)
            kind, state = self._seed(artifact_id, base)
            expected = 0
            seed = {**state, "ops": [], "receipt": {}}
        if kind == "composed":
            from src.artifacts.composed_edit import ComposedEdit
            from src.artifacts.composed_publish import ComposedArtifacts, Loaded

            source = Loaded(
                parts=_parts_of(state["parts"]),
                manifest={"output_sha256": state["html_sha256"]},
                manifest_sha256="",
                rows=[],
            )
            built, details, text_changes = ComposedEdit(self.editor).plan(
                artifact_id, artifact["title"], source, ops, None, base, base
            )
            ComposedArtifacts(self.artifacts).precheck_look(artifact_id, built.look)
            html = built.html
            companion: str | None = built.markdown
            parts: dict[str, Any] | None = _parts_json(built.parts)
            pairs: list[tuple[str, str]] = []
        else:
            editing._refuse_composed_only(ops, None)
            planned = text_edit.plan(state["html"], state["companion"], editing._replacements(ops))
            html = planned.html
            companion = planned.companion
            parts = None
            text_changes = planned.text_changes
            pairs = list(planned.replacements)
            details = {
                "parts": {
                    "html": {"before_sha256": state["html_sha256"], "after_sha256": _sha(html)},
                    "companion": {
                        "state": planned.companion_state,
                        "before_sha256": editing._sha(state["companion"]),
                        "after_sha256": editing._sha(companion),
                    },
                },
                "markup_unchanged": planned.markup_unchanged,
            }
        request_memo.clear()
        pinned, shown = self._readers(artifact_id, int(live))
        receipt = self._receipt(kind, expected + 1, base, shown, pinned, details, text_changes, pairs)
        try:
            copy = repo.append(
                artifact_id,
                owner,
                base_version=base,
                kind=kind,
                expected_revision=expected,
                seed=seed,
                content={
                    "html": html,
                    "companion": companion,
                    "parts": parts,
                    "html_sha256": _sha(html),
                    "ops": ops,
                    "receipt": receipt,
                    "chat_session_id": chat_session_id,
                    "turn_id": turn_id,
                    "key_sha256": key_sha256,
                    "request_sha256": request_sha256,
                },
            )
        except RepoConflict as exc:
            raise RevisionMismatch(expected, exc.current) from exc
        written = repo.revision(copy["id"], int(copy["revision"]))
        return self._answer(copy, written, replayed=False)

    def restore(
        self,
        *,
        actor: Any,
        artifact_id: str,
        revision: int,
        expected_revision: int,
        only: int | None = None,
        working_copy_id: str | None = None,
    ) -> dict:
        self._writable(actor, artifact_id)
        copy = self._copy(actor, artifact_id)
        if working_copy_id is not None and working_copy_id != copy["id"]:
            raise WorkingCopyNotFound("That working copy no longer exists")
        if int(copy["revision"]) != expected_revision:
            raise RevisionMismatch(expected_revision, int(copy["revision"]))
        source = _repo().revision(copy["id"], revision)
        if source is None:
            raise ArtifactError("working_copy_revision_not_found", 404, f"revision {revision} is not kept")
        partial = only is not None and only != expected_revision
        receipt: dict[str, Any] = {
            "working_copy_revision": expected_revision + 1,
            "restored_from": revision,
            "base_version": copy["base_version"],
            "summary": "Undid the change. The unpublished text is back to how it was before.",
        }
        if partial:
            source = self._without_step(copy, source, int(only or 0), expected_revision)
            single = int(only or 0) - revision == 1
            receipt = {
                "working_copy_revision": expected_revision + 1,
                "undid": only,
                "undid_from": revision,
                "base_version": copy["base_version"],
                "summary": "Undid one change. Later changes are kept."
                if single
                else "Undid those changes. Later changes are kept.",
            }
        try:
            updated = _repo().append(
                artifact_id,
                self._owner(actor),
                base_version=int(copy["base_version"]),
                kind=copy["kind"],
                expected_revision=expected_revision,
                content={
                    "html": source["html"],
                    "companion": source["companion"],
                    "parts": source["parts"],
                    "html_sha256": source["html_sha256"],
                    "ops": [],
                    "receipt": receipt,
                    "restored_from": None if partial else revision,
                },
                working_copy_id=working_copy_id,
            )
        except CopyReplaced as exc:
            raise WorkingCopyNotFound("That working copy no longer exists") from exc
        except RepoConflict as exc:
            raise RevisionMismatch(expected_revision, exc.current) from exc
        written = _repo().revision(updated["id"], int(updated["revision"]))
        return self._answer(updated, written, replayed=False)

    @staticmethod
    def _without_step(copy: dict, before: dict, only: int, current_revision: int) -> dict:
        if only <= int(before["revision"]) or only > current_revision or copy["kind"] != "html":
            raise UndoOverlaps()
        after = _repo().revision(copy["id"], only)
        current = _repo().revision(copy["id"], current_revision)
        if after is None or current is None:
            raise ArtifactError("working_copy_revision_not_found", 404, f"revision {only} is not kept")
        html = revert_step(before["html"], after["html"], current["html"])
        if html is None:
            raise UndoOverlaps()
        companion = current["companion"]
        if before["companion"] != after["companion"]:
            if before["companion"] is None or after["companion"] is None or companion is None:
                raise UndoOverlaps()
            companion = revert_step(before["companion"], after["companion"], companion)
            if companion is None:
                raise UndoOverlaps()
        return {
            "html": html,
            "companion": companion,
            "parts": current["parts"],
            "html_sha256": _sha(html),
        }

    def changed_for(self, user: Any, user_id: str, limit: int = HTML_LISTED) -> list[dict[str, Any]]:
        from app.artifacts.access import at_least, effective_level

        if not enabled():
            return []
        rows = []
        for copy in _repo().list_changed(user_id, min(limit, HTML_LISTED)):
            artifact = self.artifacts.repo.get(copy["artifact_id"])
            if artifact is None or artifact.get("status") == "trashed":
                continue
            if not at_least(effective_level(user, artifact), "manage"):
                continue
            rows.append(
                {
                    "id": copy["id"],
                    "kind": "html",
                    "artifact_id": copy["artifact_id"],
                    "page_id": None,
                    "parent_working_copy_id": None,
                    "planned_page_id": None,
                    "position": None,
                    "title": artifact.get("title") or "",
                    "artifact_title": artifact.get("title"),
                    "mode": "document",
                    "revision": copy["revision"],
                    "base_version": copy["base_version"],
                    "published_revision": None,
                    "published_version": None,
                    "size_bytes": 0,
                    "pending_pages": 0,
                    "pending_pages_updated_at": None,
                    "access_lost": False,
                    "created_at": copy["created_at"],
                    "updated_at": copy["updated_at"],
                }
            )
        return rows

    def discard(self, *, actor: Any, artifact_id: str) -> dict:
        self._artifact(actor, artifact_id)
        if not _repo().delete(artifact_id, self._owner(actor)):
            raise WorkingCopyNotFound("You have no working copy of this artifact")
        return {"artifact_id": artifact_id, "discarded": True}

    def publish(
        self,
        *,
        actor: Any,
        artifact_id: str,
        expected_revision: int,
        overwrite: bool = False,
        note: str | None = None,
        working_copy_id: str | None = None,
    ) -> dict:
        artifact = self._writable(actor, artifact_id)
        owner = self._owner(actor)
        repo = _repo()
        copy = repo.get(artifact_id, owner)
        if copy is None:
            earlier = self._earlier_publish(artifact_id, owner, working_copy_id, expected_revision)
            if earlier is None:
                raise WorkingCopyNotFound("You have no working copy of this artifact")
            return earlier
        if working_copy_id is not None and working_copy_id != copy["id"]:
            raise WorkingCopyNotFound("That working copy no longer exists")
        if int(copy["revision"]) != expected_revision:
            raise RevisionMismatch(expected_revision, int(copy["revision"]))
        head = self._head(artifact_id)
        if head is None:
            raise NotFound("The artifact has no published version")
        if head != copy["base_version"] and not overwrite:
            raise WorkingCopyStale(
                f"v{head} was published after this working copy started from v{copy['base_version']}",
                {"head_version": head, "base_version": copy["base_version"], "revision": copy["revision"]},
            )
        current = repo.revision(copy["id"], expected_revision)
        token = f"hwc:{copy['id']}:{expected_revision}"
        text = note if note is not None else self._note(repo, copy, current)
        guard = self._publish_guard(
            actor,
            owner,
            artifact_id,
            copy["id"],
            expected_revision,
            current["html_sha256"] if copy["kind"] == "html" else None,
        )
        base_row = self.artifacts.repo.get_version(artifact_id, head) or {}
        from src.artifacts.summaries import SUMMARY_CLEARED

        kept = base_row.get("summary") if base_row.get("summary_source") == "author" else None
        kept_source = SUMMARY_CLEARED if base_row.get("summary_source") == SUMMARY_CLEARED else None
        keywords = list(base_row.get("keywords") or [])
        try:
            if copy["kind"] == "composed":
                from src.artifacts.composed_publish import ComposedArtifacts

                written, _ = ComposedArtifacts(self.artifacts).submit(
                    actor=actor,
                    artifact_id=artifact_id,
                    parts=_parts_of(current["parts"]),
                    base_version=head,
                    title=None,
                    note=text,
                    summary=kept,
                    summary_source=kept_source,
                    keywords=keywords,
                    publish_token=token,
                    in_version_txn=guard,
                    revision_title=artifact["title"],
                    inherit_design=True,
                    check_row_cap=False,
                )
            else:
                content: dict[str, Any] = {"html": current["html"]}
                if current["companion"] is not None:
                    content["markdown_source"] = current["companion"]
                written = self.artifacts.submit_version(
                    actor=actor,
                    artifact_id=artifact_id,
                    content=content,
                    note=text,
                    base_version=head,
                    title=None,
                    design_system_ref=None,
                    summary=kept,
                    summary_source=kept_source,
                    keywords=keywords,
                    publish_token=token,
                    in_version_txn=guard,
                    revision_title=artifact["title"],
                    inherit_design=True,
                    check_row_cap=False,
                )
        except Exception:
            self.editor._settle(token)
            raise
        return {
            "artifact_id": artifact_id,
            "published_version": int(written["number"]),
            "from_revision": expected_revision,
            "overwrote": head != copy["base_version"],
            "working_copy_discarded": True,
            "replayed": False,
        }

    def _earlier_publish(self, artifact_id: str, owner: str, working_copy_id: str | None, revision: int) -> dict | None:
        if working_copy_id is None:
            return None
        row = self.artifacts.repo.find_version_by_publish_token(f"hwc:{working_copy_id}:{revision}")
        if (
            row is None
            or row.get("state") != "live"
            or row.get("artifact_id") != artifact_id
            or str(row.get("author_user_id") or "") != owner
        ):
            return None
        return {
            "artifact_id": artifact_id,
            "published_version": int(row["number"]),
            "from_revision": revision,
            "overwrote": False,
            "working_copy_discarded": True,
            "replayed": True,
        }

    @staticmethod
    def _note(repo: Any, copy: dict, current: dict) -> str:
        from src.artifacts.version_notes import authored_by_agnes, edit_note
        from src.artifacts.visual_diff import removed_words

        revisions = repo.list_revisions(copy["id"])
        start = repo.revision(copy["id"], 0)
        if start is None:
            return edit_note([], 0, agnes=authored_by_agnes(revisions))
        changes = [
            change for items in removed_words(current["html"], start["html"], merged=True).values() for change in items
        ]
        return edit_note(changes, 0, agnes=authored_by_agnes(revisions))

    def _loaded(self, copy: dict, row: dict) -> Any:
        import json

        from src.artifacts import composed as model
        from src.artifacts.composed_publish import Loaded

        parts = _parts_of(row["parts"])
        design = model.canonical_json(parts.design)
        blobs = {
            ("design", ""): design,
            ("behaviour", ""): parts.behaviour.encode("utf-8"),
            ("content", ""): parts.content.encode("utf-8"),
        }
        manifest: dict[str, Any] = {
            "design": hashlib.sha256(design).hexdigest(),
            "behaviour": hashlib.sha256(blobs[("behaviour", "")]).hexdigest(),
            "content": hashlib.sha256(blobs[("content", "")]).hexdigest(),
            "design_system": (parts.design or {}).get("system") if isinstance(parts.design, dict) else None,
            "data": {},
        }
        for name in sorted(parts.data):
            blob = model.canonical_json(parts.data[name])
            blobs[("data", name)] = blob
            manifest["data"][name] = hashlib.sha256(blob).hexdigest()
        rows = [{"role": role, "name": name, "bytes": len(blob)} for (role, name), blob in blobs.items()]
        manifest_sha = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
        return Loaded(parts=parts, manifest=manifest, manifest_sha256=manifest_sha, rows=rows)

    def _current(self, actor: Any, artifact_id: str) -> tuple[dict, dict]:
        artifact = self._artifact(actor, artifact_id)
        self.artifacts._refuse_if_trashed(artifact)
        copy = self._copy(actor, artifact_id)
        row = _repo().revision(copy["id"], int(copy["revision"]))
        return copy, row

    def outline(self, *, actor: Any, artifact_id: str, cursor: str | None = None, limit: int = 200) -> dict:
        from src.artifacts import text_edit
        from src.artifacts.composed_publish import ComposedArtifacts
        from src.artifacts.sections import HTML_COMPANION
        from src.artifacts.span_sections import section_rows

        if not 1 <= limit <= editing.MAX_OUTLINE_LIMIT:
            raise editing._invalid(f"limit must be 1 to {editing.MAX_OUTLINE_LIMIT}")
        artifact = self._artifact(actor, artifact_id)
        if _repo().get(artifact_id, self._owner(actor)) is None:
            self.artifacts._refuse_if_trashed(artifact)
            head = self._head(artifact_id)
            if head is None:
                raise WorkingCopyNotFound("This artifact has no published version to start a working copy from")
            result = self.editor.outline(
                actor=actor, artifact_id=artifact_id, version=int(head), cursor=cursor, limit=limit
            )
            result["working_copy_revision"] = 0
            return result
        copy, row = self._current(actor, artifact_id)
        revision = int(copy["revision"])
        self.artifacts.charge_export(
            artifact_id, self.artifacts._actor_key(actor), once_per=f"wc:{copy['id']}:{revision}:outline"
        )
        base = int(copy["base_version"])
        if copy["kind"] == "composed":
            result = ComposedArtifacts(self.artifacts).outline(
                artifact_id, revision, self._loaded(copy, row), row["html_sha256"], cursor, limit
            )
            result["version"] = base
        else:
            rows = section_rows(self.artifacts, actor, artifact, base, HTML_COMPANION)
            result = {
                "artifact_id": artifact_id,
                "version": base,
                "kind": "html",
                **text_edit.outline(row["html"], cursor, limit, version=revision, sections=rows),
            }
        result["working_copy_revision"] = revision
        return result

    def part(self, *, actor: Any, artifact_id: str, part: str, name: str | None, offset: int, limit: int) -> dict:
        from src.artifacts.composed_publish import ComposedArtifacts

        copy, row = self._current(actor, artifact_id)
        if copy["kind"] != "composed":
            raise ArtifactError(
                "not_composed",
                409,
                "this working copy is not composed; it has no parts",
                hint="list its text with artifact_outline and working_copy true",
            )
        revision = int(copy["revision"])
        self.artifacts.charge_export(
            artifact_id,
            self.artifacts._actor_key(actor),
            once_per=f"wc:{copy['id']}:{revision}:part:{part}:{name}",
        )
        loaded = self._loaded(copy, row)
        return {
            "artifact_id": artifact_id,
            "version": int(copy["base_version"]),
            "working_copy_revision": revision,
            **ComposedArtifacts(self.artifacts).part(loaded, part, name, offset, limit),
        }

    def _publish_guard(
        self, actor: Any, owner: str, artifact_id: str, copy_id: str, revision: int, sha: str | None
    ) -> Any:
        from src import request_memo
        from src.artifacts.content_access import ArtifactContentAccess

        def guard(conn: Any, published_id: str, number: int) -> None:
            import sqlalchemy as sa

            request_memo.clear()
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            require_enabled()
            ArtifactContentAccess(self.artifacts).require_edit(editing.fresh_actor(actor), current)
            try:
                locked = _repo().lock_for_publish(conn, artifact_id, owner, revision)
            except RepoConflict as exc:
                raise RevisionMismatch(revision, exc.current) from exc
            if locked is None or locked["id"] != copy_id:
                raise WorkingCopyNotFound("The working copy was discarded before it was published")
            stored = conn.execute(
                sa.text("SELECT html_sha256 FROM artifact_versions WHERE artifact_id = :id AND number = :number"),
                {"id": published_id, "number": number},
            ).scalar()
            if sha is not None and stored != sha:
                raise ArtifactError(
                    "invalid_state", 409, "the stored page differs from the working copy; nothing was published"
                )
            _repo().delete_in(conn, locked["id"])

        return guard
