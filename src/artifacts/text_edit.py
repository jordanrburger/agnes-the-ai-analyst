from __future__ import annotations

import dataclasses
import hashlib
import html
import json
import logging
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts.errors import ArtifactError, BaseNotHead, Finalized, InvalidState, NotFound, StorageFailed
from src.artifacts.media_scan import NotConvertible, splice
from src.artifacts.text_edit_companion import patch_companion
from src.artifacts.text_scan import SEPARATOR, TextNode, TextScan, scan_text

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
log = logging.getLogger(__name__)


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
    middle = decoded[at : at + size]
    if len(middle) > 2 * CONTEXT_CHARS:
        middle = middle[:CONTEXT_CHARS] + "\u2026" + middle[-CONTEXT_CHARS:]
    return before + middle + decoded[at + size : at + size + CONTEXT_CHARS]


def _not_found(index: int, old: str, document: str, scan: TextScan) -> ArtifactError:
    decoded = html.unescape(old)
    if decoded != old and scan.find(decoded, 1):
        reason = "source_form"
        message = (
            f"Replacement {index + 1}: the text is written the way the page source spells it, "
            "with character references such as &amp;"
        )
        hint = "send old_text as a reader sees it, decoded: write & instead of &amp; and < instead of &lt;"
    elif old in scan.plain():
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


@dataclass(frozen=True)
class _Match:
    index: int
    node: TextNode
    at: int
    start: int
    end: int


def _resolve(document: str, scan: TextScan, index: int, old: str) -> _Match:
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
    return _Match(index, node, at, start, end)


def _scan(document: str) -> TextScan:
    try:
        return scan_text(document)
    except NotConvertible as exc:
        raise ArtifactError(
            "document_not_editable",
            422,
            f"the page cannot take a text edit because it contains {exc.construct}",
            hint="tell the person; publishing a rewritten page is a separate decision",
            extra={"construct": exc.construct},
        ) from exc


def _neighbours_changed() -> ArtifactError:
    return ArtifactError(
        "neighbouring_text_changed",
        409,
        "the new text would change how the text or markup next to it is read, for example by extending a "
        "character reference such as &#65; or &not",
        hint="include the neighbouring character reference in old_text, or start new_text differently",
    )


def _verify(document: str, scan: TextScan, edited: str, matches: list[_Match], pairs: list[tuple[str, str]]) -> None:
    try:
        after = scan_text(edited)
    except NotConvertible as exc:
        raise _neighbours_changed() from exc
    texts = [node.decoded for node in scan.nodes]
    for match in sorted(matches, key=lambda item: (item.node.index, item.at), reverse=True):
        old, new = pairs[match.index]
        content = texts[match.node.index]
        texts[match.node.index] = content[: match.at] + new + content[match.at + len(old) :]
    expected = [content for content in texts if content]
    actual = [node.decoded for node in after.nodes if node.decoded]
    if expected != actual or scan.markup(document) != after.markup(edited):
        raise _neighbours_changed()


def plan(document: str, companion: str | None, pairs: list[tuple[str, str]]) -> Planned:
    scan = _scan(document)
    matches = [_resolve(document, scan, index, old) for index, (old, _) in enumerate(pairs)]
    ordered = sorted(matches, key=lambda match: (match.start, match.end))
    for previous, current in zip(ordered, ordered[1:]):
        if current.start < previous.end:
            raise ArtifactError(
                "overlapping_edits",
                422,
                "Two replacements change overlapping text",
                hint="merge the overlapping replacements into one",
                extra={"replacements": sorted([previous.index, current.index])},
            )
    edited = splice(document, [(match.start, match.end, escape_text(pairs[match.index][1])) for match in matches])
    if edited == document:
        raise _invalid("The replacements change nothing")
    _verify(document, scan, edited, matches, pairs)
    if companion is None:
        return Planned(edited, None, "none")
    return Planned(edited, patch_companion(companion, pairs), "patched")


def _duplicate_reservation(exc: sa.exc.IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == "uq_artifact_versions_publish_token"


def fresh_actor(actor: Any) -> Any:
    from app.auth.session_principal import AgentPrincipal, SessionPrincipal

    if not isinstance(actor, dict):
        return actor
    fresh = {key: value for key, value in actor.items() if key != "level"}
    principal = fresh.get("principal")
    if isinstance(principal, AgentPrincipal):
        from src.agent_scope_intersection import resolve_caller_authority

        caller = principal.caller_user_id or principal.owner_user_id
        fresh["principal"] = dataclasses.replace(
            principal, intersection=resolve_caller_authority(principal.agent_id, caller)
        )
    elif isinstance(principal, SessionPrincipal):
        from src.grant_intersection import compute_grant_intersection

        fresh["principal"] = dataclasses.replace(
            principal, intersection=compute_grant_intersection(list(principal.participant_emails))
        )
    return fresh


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
        except sa.exc.IntegrityError as exc:
            if not _duplicate_reservation(exc):
                self._settle(token)
                raise
            replayed = self._replay(artifact_id, token, digest)
            if replayed is None:
                raise
            return replayed
        except Exception:
            self._settle(token)
            raise

    def _settle(self, token: str) -> None:
        row = self.artifacts.repo.find_version_by_publish_token(token)
        if row is None or row.get("state") != "reserved":
            return
        try:
            with self.artifacts.repo.engine.begin() as conn:
                removed = self.artifacts.repo.delete_reserved_version(conn, row["artifact_id"], int(row["number"]))
        except Exception:
            log.exception("artifacts: could not remove the failed text edit reservation %s", row["number"])
            return
        if not removed:
            return
        for key in (row.get("html_key"), row.get("source_key")):
            if not key:
                continue
            try:
                self.artifacts.store.delete_object(key)
            except Exception:
                log.exception("artifacts: cleanup of %s failed; reconcile will collect it", key)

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

        def check(conn: Any, published_id: str, number: int) -> None:
            request_memo.clear()
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            if not enabled():
                raise TextEditDisabled("Text edit was turned off; nothing was published")
            self.artifacts._refuse_if_trashed(current)
            _refuse_final(current)
            ArtifactContentAccess(self.artifacts).require_edit(fresh_actor(actor), current)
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

        def guard(conn: Any, published_id: str, number: int) -> None:
            try:
                check(conn, published_id, number)
            except ArtifactError:
                raise
            except Exception as exc:
                raise InvalidState(
                    "the text edit could not be recorded; nothing was published",
                    hint="retry with the same idempotency_key",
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
