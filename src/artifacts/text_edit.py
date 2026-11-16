from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts.errors import ArtifactError, BaseNotHead, Finalized, InvalidState, NotFound, StorageFailed
from src.artifacts.media_scan import NotConvertible, _code_spans, splice
from src.artifacts.text_scan import SEPARATOR, TextScan, scan_text

SWITCH = "artifact_content_and_design_separation"
PREFIX = "txt:"
MAX_REPLACEMENTS = 50
MAX_TEXT_CHARS = 10_000
MAX_KEY_CHARS = 200
MAX_CANDIDATES = 5
SEARCH_CAP = 100
CONTEXT_CHARS = 40
NOTICE = (
    "Only the selected text changed; markup, styles and scripts are unchanged. How the page looks has not been checked."
)

_MD_MASKED_BLOCKS = frozenset({"fence", "code_block", "front_matter", "mermaid", "html_block", "math_block"})
_MD_MARKUP = frozenset("`*_[]\\|~")
_MD_ESCAPED = frozenset("\\`*_[]<>|~$&")
_LINK_DEST = re.compile(r"\]\([^)\n]*\)")
_REF_DEF = re.compile(r"^ {0,3}\[[^\]\n]+\]:[^\n]*$", re.MULTILINE)
_AUTOLINK = re.compile(r"<[A-Za-z][A-Za-z0-9+.\-]{1,31}:[^<>\s]*>|<[^@\s<>]+@[^@\s<>]+>")
_INLINE_HTML = re.compile(r"</?[A-Za-z][^<>]*>|<!--.*?-->", re.DOTALL)
_BARE_URL = re.compile(r"(?:https?|ftp)://[^\s<>]+|www\.[^\s<>]+", re.IGNORECASE)
_LINE_LEAD = re.compile(r"[#>+=-]")
_ORDERED_LEAD = re.compile(r"\d+(?=[.)])")


class TextEditDisabled(NotFound):
    CODE = "artifact_content_and_design_separation_disabled"
    STATUS = 404


class ReceiptReplay(InvalidState):
    CODE = "idempotency_conflict"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled() -> None:
    if not enabled():
        raise TextEditDisabled("Text edit is turned off on this instance")


def _invalid(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError("invalid_text_edit", 422, message, extra=extra or None)


def _storable(value: str, label: str) -> None:
    if SEPARATOR in value:
        raise _invalid(f"{label} contains a NUL character, which cannot be stored")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _invalid(f"{label} is not valid UTF-8 text") from exc


def validate(
    replacements: Any, idempotency_key: Any, note: Any, base_version: Any
) -> tuple[list[tuple[str, str]], str, str | None, int]:
    if not isinstance(replacements, list) or not replacements:
        raise _invalid("Send at least one replacement")
    if len(replacements) > MAX_REPLACEMENTS:
        raise _invalid(f"Send at most {MAX_REPLACEMENTS} replacements in one text edit")
    pairs: list[tuple[str, str]] = []
    for index, item in enumerate(replacements):
        old = item.get("old_text") if isinstance(item, dict) else None
        new = item.get("new_text") if isinstance(item, dict) else None
        if not isinstance(old, str) or not isinstance(new, str):
            raise _invalid(f"Replacement {index + 1} needs old_text and new_text as text", replacement=index)
        if not old:
            raise _invalid(f"Replacement {index + 1} has an empty old_text", replacement=index)
        if len(old) > MAX_TEXT_CHARS or len(new) > MAX_TEXT_CHARS:
            raise _invalid(f"Replacement {index + 1} is longer than {MAX_TEXT_CHARS} characters", replacement=index)
        _storable(old, f"Replacement {index + 1} old_text")
        _storable(new, f"Replacement {index + 1} new_text")
        pairs.append((old, new))
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= MAX_KEY_CHARS:
        raise _invalid(f"An idempotency_key of 1 to {MAX_KEY_CHARS} characters is required")
    _storable(idempotency_key, "The idempotency_key")
    if note is not None:
        from src.artifacts.service import MAX_NOTE_CHARS

        if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
            raise _invalid(f"The note must be text of at most {MAX_NOTE_CHARS} characters")
        _storable(note, "The note")
    if isinstance(base_version, bool) or not isinstance(base_version, int) or base_version < 1:
        raise _invalid("base_version must be a version number from 1")
    return pairs, idempotency_key, note, base_version


def request_digest(pairs: list[tuple[str, str]], base_version: int, note: str | None) -> str:
    material = json.dumps(
        {"base_version": base_version, "note": note, "replacements": [list(pair) for pair in pairs]},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def publish_token(actor_key: str, agent_id: str | None, artifact_id: str, idempotency_key: str) -> str:
    material = json.dumps([actor_key, agent_id or "", artifact_id, "text-edit", idempotency_key])
    return PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()


def escape_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@dataclass(frozen=True)
class Planned:
    html: str
    companion: str | None
    companion_state: str


def _context(decoded: str, at: int, size: int) -> str:
    before = decoded[max(0, at - CONTEXT_CHARS) : at]
    after = decoded[at + size : at + size + CONTEXT_CHARS]
    return before + decoded[at : at + size] + after


def _not_found(index: int, old: str, document: str, scan: TextScan) -> ArtifactError:
    if old in scan.plain():
        reason = "crosses_markup"
        message = (
            f"Replacement {index + 1}: the text runs across markup (a tag or a comment); "
            "a text edit changes the text of one element at a time"
        )
        hint = "split it into one replacement per element, for example around bold or linked words"
    elif old in document or escape_text(old) in document:
        reason = "not_editable_here"
        message = (
            f"Replacement {index + 1}: the text appears only where a text edit cannot change it: in markup, "
            "an attribute, a script, a style, a comment, the page title, a form field, a template or an SVG"
        )
        hint = "tell the person this text cannot be changed by a text edit"
    else:
        reason = "missing"
        message = f"Replacement {index + 1}: the text was not found on the page"
        hint = "copy the text exactly as the page shows it, including spaces and punctuation"
    return ArtifactError(
        "text_not_found",
        409,
        message,
        hint=hint,
        extra={"replacement": index, "reason": reason},
    )


def _resolve(document: str, scan: TextScan, index: int, old: str) -> tuple[int, int]:
    found = scan.find(old, SEARCH_CAP)
    if not found:
        raise _not_found(index, old, document, scan)
    if len(found) > 1:
        raise ArtifactError(
            "text_ambiguous",
            409,
            f"Replacement {index + 1}: the text occurs {len(found)}{'+' if len(found) == SEARCH_CAP else ''} "
            "times on the page",
            hint="include more of the surrounding text so it matches exactly once",
            extra={
                "replacement": index,
                "occurrences": len(found),
                "candidates": [_context(node.decoded, at, len(old)) for node, at in found[:MAX_CANDIDATES]],
            },
        )
    node, at = found[0]
    start = node.source_at(at)
    end = node.source_at(at + len(old))
    if start is None or end is None:
        raise ArtifactError(
            "text_cuts_entity",
            409,
            f"Replacement {index + 1}: the text starts or ends inside a character reference such as &NotEqualTilde;",
            hint="include the whole character in old_text",
            extra={"replacement": index},
        )
    return start, end


def _reject_overlaps(spans: list[tuple[int, int, int]], code: str, message: str) -> None:
    ordered = sorted(spans)
    for previous, current in zip(ordered, ordered[1:]):
        if current[0] < previous[1]:
            raise ArtifactError(
                code,
                422 if code == "overlapping_edits" else 409,
                message,
                hint="merge the overlapping replacements into one",
                extra={"replacements": sorted([previous[2], current[2]])},
            )


def _merged(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _markdown_masks(text: str) -> list[tuple[int, int]]:
    from src.artifacts.builder import make_markdown

    starts = [0]
    starts.extend(match.end() for match in re.finditer(r"\r\n|\r|\n", text))

    def offset(line: int) -> int:
        return starts[line] if line < len(starts) else len(text)

    blocks: list[tuple[int, int]] = []
    for token in make_markdown(math=True).parse(text):
        if token.map is not None and token.type in _MD_MASKED_BLOCKS:
            blocks.append((offset(token.map[0]), offset(token.map[1])))
    blocks = _merged(blocks)
    masks = list(blocks)
    masks.extend(_code_spans(text, blocks, [start for start, _ in blocks]))
    for pattern in (_LINK_DEST, _REF_DEF, _AUTOLINK, _INLINE_HTML, _BARE_URL):
        masks.extend((match.start(), match.end()) for match in pattern.finditer(text))
    return _merged(masks)


def _masked(masks: list[tuple[int, int]], starts: list[int], start: int, end: int) -> bool:
    slot = bisect_right(starts, end - 1) - 1
    return slot >= 0 and masks[slot][1] > start


def _companion_conflict(index: int, reason: str, message: str) -> ArtifactError:
    return ArtifactError(
        "companion_conflict",
        409,
        f"Replacement {index + 1}: {message}; nothing was published",
        hint=(
            "the page keeps a Markdown companion (source.md) that agents read; change the text so it matches once "
            "in the companion's prose, or ask the person how to proceed"
        ),
        extra={"replacement": index, "reason": reason},
    )


def escape_markdown(value: str, at_line_start: bool) -> str:
    escaped = "".join("\\" + char if char in _MD_ESCAPED else char for char in value)
    if at_line_start:
        if _LINE_LEAD.match(escaped):
            escaped = "\\" + escaped
        else:
            ordered = _ORDERED_LEAD.match(escaped)
            if ordered:
                escaped = escaped[: ordered.end()] + "\\" + escaped[ordered.end() :]
    return escaped


def patch_companion(text: str, pairs: list[tuple[str, str]]) -> str:
    masks = _markdown_masks(text)
    mask_starts = [start for start, _ in masks]
    edits: list[tuple[int, int, int]] = []
    values: dict[int, str] = {}
    for index, (old, new) in enumerate(pairs):
        if "\n" in new or "\r" in new:
            raise _companion_conflict(index, "line_break", "a new_text with a line break cannot be patched into it")
        if any(char in _MD_MARKUP for char in old):
            raise _companion_conflict(
                index, "unsupported", "the text contains Markdown markup characters, so its prose cannot be located"
            )
        prose: list[int] = []
        seen = 0
        position = text.find(old)
        while position >= 0 and seen < SEARCH_CAP:
            seen += 1
            escaped = position > 0 and text[position - 1] == "\\"
            if not escaped and not _masked(masks, mask_starts, position, position + len(old)):
                prose.append(position)
            position = text.find(old, position + 1)
        if not prose:
            if seen:
                raise _companion_conflict(
                    index, "unsupported", "the text appears in the companion only inside code, a link address or markup"
                )
            raise _companion_conflict(index, "missing", "the text does not appear in the Markdown companion")
        if len(prose) > 1:
            raise _companion_conflict(
                index, "ambiguous", f"the text appears {len(prose)} times in the Markdown companion"
            )
        start = prose[0]
        line = text.rfind("\n", 0, start) + 1
        values[index] = escape_markdown(new, not text[line:start].strip(" \t"))
        edits.append((start, start + len(old), index))
    ordered = sorted(edits)
    for previous, current in zip(ordered, ordered[1:]):
        if current[0] < previous[1]:
            raise _companion_conflict(current[2], "overlapping", "two replacements overlap in the Markdown companion")
    return splice(text, [(start, end, values[index]) for start, end, index in edits])


def plan(document: str, companion: str | None, pairs: list[tuple[str, str]]) -> Planned:
    try:
        scan = scan_text(document)
    except NotConvertible as exc:
        raise ArtifactError(
            "document_not_editable",
            422,
            f"the page cannot take a text edit because it contains {exc.construct}",
            hint="tell the person; publishing a rewritten page is a separate decision",
            extra={"construct": exc.construct},
        ) from exc
    spans: list[tuple[int, int, int]] = []
    for index, (old, _) in enumerate(pairs):
        start, end = _resolve(document, scan, index, old)
        spans.append((start, end, index))
    _reject_overlaps(spans, "overlapping_edits", "Two replacements change overlapping text")
    edited = splice(document, [(start, end, escape_text(pairs[index][1])) for start, end, index in spans])
    if edited == document:
        raise _invalid("The replacements change nothing")
    if companion is None:
        return Planned(edited, None, "none")
    return Planned(edited, patch_companion(companion, pairs), "patched")


def _repo() -> Any:
    from src.repositories import artifact_text_edits_repo

    return artifact_text_edits_repo()


def _refuse_final(artifact: dict) -> None:
    if artifact.get("status") == "final":
        raise Finalized(
            "this artifact is final: its text cannot be edited", hint="set status back to draft to reopen it"
        )


class TextEditor:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts

    def _target(self, actor: Any, artifact_id: str) -> dict:
        from app.artifacts.access import at_least
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self.artifacts.repo.get(artifact_id)
        if artifact is None or not at_least(self.artifacts._level(actor, artifact), "read"):
            raise NotFound("Artifact not found")
        ArtifactContentAccess(self.artifacts).require_edit(actor, artifact)
        return artifact

    def _answer(self, artifact_id: str, record: dict, *, replayed: bool) -> dict:
        parent = self.artifacts.repo.get(artifact_id) or {}
        published = int(record["revision"])
        head = parent.get("head_version")
        pinned = parent.get("head_mode") == "pinned"
        return {
            "artifact_id": artifact_id,
            "published_version": published,
            "replacements": int(record["replacements"]),
            "companion": record["companion"],
            "head_version": head,
            "head_pinned": pinned,
            "pinned_head": head if pinned and head != published else None,
            "replayed": replayed,
            "notice": NOTICE,
        }

    def _replay(self, artifact_id: str, token: str, digest: str) -> dict | None:
        record = _repo().get(artifact_id, token)
        if record is not None:
            if record["request_sha256"] != digest:
                raise ArtifactError(
                    "idempotency_conflict",
                    409,
                    "This idempotency_key was already used for a different text edit",
                    hint="use a fresh idempotency_key for a new text edit",
                )
            return self._answer(artifact_id, record, replayed=True)
        existing = self.artifacts.repo.find_version_by_publish_token(token)
        if existing is None:
            return None
        if existing["state"] != "live":
            raise ArtifactError(
                "publish_in_progress",
                409,
                "This text edit is still being published",
                hint="retry with the same idempotency_key in a moment",
            )
        raise ArtifactError(
            "text_edit_receipt_missing",
            409,
            "This idempotency_key already published a version without a text edit receipt",
            hint="use a fresh idempotency_key",
        )

    def edit(
        self,
        *,
        actor: Any,
        artifact_id: str,
        base_version: Any,
        replacements: Any,
        idempotency_key: Any,
        note: Any = None,
    ) -> dict:
        require_enabled()
        pairs, key, clean_note, base = validate(replacements, idempotency_key, note, base_version)
        artifact = self._target(actor, artifact_id)
        digest = request_digest(pairs, base, clean_note)
        token = publish_token(self.artifacts._actor_key(actor), self.artifacts._agent_id(actor), artifact_id, key)
        replayed = self._replay(artifact_id, token, digest)
        if replayed is not None:
            return replayed
        try:
            return self._edit_once(actor, artifact, base, pairs, clean_note, token, digest)
        except ArtifactError as exc:
            if exc.code not in {"base_not_head", "publish_in_progress"}:
                raise
            replayed = self._replay(artifact_id, token, digest)
            if replayed is None:
                raise
            return replayed
        except sa.exc.IntegrityError:
            replayed = self._replay(artifact_id, token, digest)
            if replayed is None:
                raise
            return replayed

    def _newest(self, artifact_id: str) -> tuple[int | None, int | None]:
        with self.artifacts.repo.engine.connect() as conn:
            live, newest = conn.execute(
                sa.text(
                    "SELECT max(number) FILTER (WHERE state = 'live'), max(number) FROM artifact_versions "
                    "WHERE artifact_id = :id AND state IN ('live', 'reserved')"
                ),
                {"id": artifact_id},
            ).one()
        return live, newest

    def _load(self, row: dict) -> tuple[str, str | None]:
        store = self.artifacts.store
        raw = store.get_bytes(row["html_key"])
        if raw is None:
            raise StorageFailed("The page is unavailable")
        companion = None
        if row.get("source_key"):
            side = store.get_bytes(row["source_key"])
            if side is None:
                raise StorageFailed("The page's Markdown companion is unavailable")
            companion = side.decode("utf-8")
        return raw.decode("utf-8"), companion

    def _edit_once(
        self,
        actor: Any,
        artifact: dict,
        base_version: int,
        pairs: list[tuple[str, str]],
        note: str | None,
        token: str,
        digest: str,
    ) -> dict:
        from src import request_memo
        from src.artifacts.errors import KindMismatch
        from src.workflows.lifecycle import refuse_generic_publish

        artifact_id = artifact["id"]
        self.artifacts._refuse_if_trashed(artifact)
        _refuse_final(artifact)
        if artifact.get("content_kind") == "sheet":
            raise KindMismatch("this artifact is a Sheet; a text edit changes HTML artifacts only")
        refuse_generic_publish(artifact_id)
        live, newest = self._newest(artifact_id)
        if live is None:
            raise NotFound("The artifact has no published version")
        if newest is not None and newest > live:
            raise ArtifactError(
                "publish_in_progress",
                409,
                "Another version of this artifact is being published",
                hint="retry in a moment with the same idempotency_key",
            )
        if base_version > live:
            raise BaseNotHead(
                f"base_version v{base_version} is ahead of the newest version v{live}",
                hint="re-read the current version and edit against it",
                extra={"head_version": live, "base_version": base_version},
            )
        self.artifacts._refuse_stale_base(base_version, int(live))
        row = self.artifacts.repo.get_version(artifact_id, int(live))
        if row is None or row.get("state") != "live":
            raise NotFound("The version was not found")
        if row.get("source_type") != "html":
            raise ArtifactError(
                "not_an_html_version",
                409,
                "a text edit changes HTML artifacts only; this version is Markdown",
                hint="edit a Markdown artifact by publishing a new version or replacing a section",
            )
        document, companion = self._load(row)
        planned = plan(document, companion, pairs)
        request_memo.clear()
        written = self._publish(actor, artifact_id, row, int(live), planned, len(pairs), note, token, digest)
        record = _repo().get(artifact_id, token)
        if record is None or int(record["revision"]) != int(written["number"]):
            raise StorageFailed("The text edit receipt was not recorded")
        return self._answer(artifact_id, record, replayed=False)

    def _publish(
        self,
        actor: Any,
        artifact_id: str,
        row: dict,
        live: int,
        planned: Planned,
        count: int,
        note: str | None,
        token: str,
        digest: str,
    ) -> dict:
        from src import request_memo
        from src.artifacts.content_access import ArtifactContentAccess
        from src.repositories.artifact_text_edits_pg import ReceiptConflict

        expected = hashlib.sha256(planned.html.encode("utf-8")).hexdigest()

        def guard(conn: Any, published_id: str, number: int) -> None:
            request_memo.clear()
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            if not enabled():
                raise TextEditDisabled("Text edit was turned off; nothing was published")
            self.artifacts._refuse_if_trashed(current)
            _refuse_final(current)
            ArtifactContentAccess(self.artifacts).require_edit(actor, current)
            stored = conn.execute(
                sa.text("SELECT html_sha256 FROM artifact_versions WHERE artifact_id = :id AND number = :number"),
                {"id": published_id, "number": number},
            ).scalar()
            if stored != expected:
                raise InvalidState("the stored page differs from the text edit; nothing was published")
            try:
                _repo().store(
                    conn,
                    published_id,
                    token,
                    request_sha256=digest,
                    revision=number,
                    replacements=count,
                    companion=planned.companion_state,
                )
            except ReceiptConflict as exc:
                raise ReceiptReplay(
                    "Another request with this idempotency_key already recorded a different result",
                    hint="use a fresh idempotency_key",
                ) from exc

        content: dict[str, Any] = {"html": planned.html}
        if planned.companion is not None:
            content["markdown_source"] = planned.companion
        kept = row.get("summary") if row.get("summary_source") == "author" else None
        return self.artifacts.submit_version(
            actor=actor,
            artifact_id=artifact_id,
            content=content,
            note=note if note is not None else f"Text edit: {count} replacement{'' if count == 1 else 's'}",
            base_version=live,
            title=None,
            design_system_ref=None,
            summary=kept,
            keywords=list(row.get("keywords") or []),
            publish_token=token,
            in_version_txn=guard,
            revision_title=row["title"],
            inherit_design=True,
        )
