from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import uuid
from typing import Any

import sqlalchemy as sa

from src.artifacts import text_edit
from src.artifacts.edit_ops import (
    MAX_KEYWORD_CHARS,
    MAX_KEYWORDS,
    MAX_OPS,
    MAX_SPAN_CHARS,
    MAX_TEXT_CHARS,
    META_FIELDS,
    SUPPORTED_OPS,
    accepted,
    error_extra,
    example,
)
from src.artifacts.errors import ArtifactError, BaseNotHead, Finalized, InvalidState, NotFound, StorageFailed
from src.artifacts.text_edit import Planned, Replacement
from src.artifacts.text_scan import SEPARATOR

SWITCH = "artifact_content_and_design_separation"
PREFIX = "txt:"
TARGETS = ("version", "working_copy")
MAX_KEY_CHARS = 200
MAX_OUTLINE_LIMIT = 500
NOTICE = (
    "Only the selected text changed; markup, styles and scripts are unchanged. How the page looks has not been checked."
)
log = logging.getLogger(__name__)


class EditDisabled(NotFound):
    CODE = "artifact_content_and_design_separation_disabled"
    STATUS = 404


class ReceiptReplay(InvalidState):
    CODE = "publish_in_progress"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled() -> None:
    if not enabled():
        raise EditDisabled("Editing artifacts this way is turned off on this instance")


def _invalid(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError("invalid_edit", 422, message, extra=extra or None)


def _storable(value: str, label: str) -> None:
    if SEPARATOR in value:
        raise _invalid(f"{label} contains a NUL character, which cannot be stored")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _invalid(f"{label} is not valid UTF-8 text") from exc


def _version_number(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _invalid(f"{label} must be a version number from 1")
    return value


def _op(index: int, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict) or item.get("op") not in SUPPORTED_OPS:
        raise ArtifactError(
            "unsupported_op",
            422,
            f"Operation {index + 1} is not a supported operation; send one of {', '.join(SUPPORTED_OPS)}, "
            f"for example {example('replace_text')}",
            hint="every operation is an object whose op field names one of the supported operations",
            extra={"operation": index, "supported_ops": list(SUPPORTED_OPS)},
        )
    if item["op"] == "set_meta":
        return _meta(index, item)
    if item["op"] != "replace_text":
        from src.artifacts.composed_edit import validate_op

        return validate_op(index, item)
    old, span, new = item.get("old"), item.get("span"), item.get("new")
    unknown = sorted(set(item) - {"op", "old", "span", "new"})
    if unknown:
        raise _invalid(
            f"Operation {index + 1} has fields replace_text does not take: {', '.join(unknown)}. "
            f"{accepted('replace_text')}, for example {example('replace_text')}",
            **error_extra(index, "replace_text"),
        )
    if not isinstance(new, str) or (old is None) == (span is None):
        raise _invalid(
            f"Operation {index + 1} needs new and exactly one of old or span, for example {example('replace_text')}",
            **error_extra(index, "replace_text"),
        )
    if old is not None and (not isinstance(old, str) or not old):
        raise _invalid(f"Operation {index + 1} has an empty or non-text old", operation=index)
    if span is not None and (not isinstance(span, str) or not 1 <= len(span) <= MAX_SPAN_CHARS):
        raise _invalid(f"Operation {index + 1} has an invalid span id", operation=index)
    target = old if isinstance(old, str) else str(span)
    if len(target) > MAX_TEXT_CHARS or len(new) > MAX_TEXT_CHARS:
        raise _invalid(f"Operation {index + 1} is longer than {MAX_TEXT_CHARS} characters", operation=index)
    _storable(target, f"Operation {index + 1}")
    _storable(new, f"Operation {index + 1} new")
    return {"op": "replace_text", "new": new, ("old" if isinstance(old, str) else "span"): target}


def _meta(index: int, item: dict) -> dict[str, Any]:
    from src.artifacts.errors import InvalidContent
    from src.artifacts.service import MAX_TITLE_CHARS
    from src.artifacts.summaries import MAX_SUMMARY_CHARS, normalize_summary

    unknown = sorted(set(item) - {"op", *META_FIELDS})
    if unknown:
        raise _invalid(
            f"Operation {index + 1} has fields set_meta does not take: {', '.join(unknown)}; "
            f"it never changes access, data, mode or design. {accepted('set_meta')}, "
            f"for example {example('set_meta')}",
            **error_extra(index, "set_meta"),
        )
    if not any(name in item for name in META_FIELDS):
        raise _invalid(
            f"Operation {index + 1} needs at least one field. {accepted('set_meta')}, for example {example('set_meta')}",
            **error_extra(index, "set_meta"),
        )
    out: dict[str, Any] = {"op": "set_meta"}
    if "title" in item:
        title = item["title"]
        if not isinstance(title, str) or not title.strip():
            raise _invalid(f"Operation {index + 1}: the title cannot be empty", operation=index, field="title")
        _storable(title, f"Operation {index + 1} title")
        if len(title) > MAX_TITLE_CHARS:
            raise _invalid(
                f"Operation {index + 1}: the title is over {MAX_TITLE_CHARS} characters", operation=index, field="title"
            )
        out["title"] = " ".join(title.split())
    if "summary" in item:
        summary = item["summary"]
        if not isinstance(summary, str):
            raise _invalid(
                f"Operation {index + 1}: the summary must be text; an empty string clears it",
                operation=index,
                field="summary",
            )
        _storable(summary, f"Operation {index + 1} summary")
        if len(summary) > MAX_SUMMARY_CHARS:
            raise _invalid(
                f"Operation {index + 1}: the summary is over {MAX_SUMMARY_CHARS} characters",
                operation=index,
                field="summary",
            )
        try:
            out["summary"] = normalize_summary(summary) or ""
        except InvalidContent as exc:
            raise _invalid(f"Operation {index + 1}: {exc.message}", operation=index, field="summary") from exc
    if "keywords" in item:
        out["keywords"] = _meta_keywords(index, item["keywords"])
    return out


def _meta_keywords(index: int, keywords: Any) -> list[str]:
    from src.artifacts.errors import InvalidContent
    from src.artifacts.summaries import normalize_keywords

    if keywords == "":
        return []
    if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
        raise _invalid(
            f"Operation {index + 1}: keywords must be a list of text, or an empty string to clear them",
            operation=index,
            field="keywords",
        )
    if len(keywords) > MAX_KEYWORDS:
        raise _invalid(f"Operation {index + 1}: at most {MAX_KEYWORDS} keywords", operation=index, field="keywords")
    for word in keywords:
        _storable(word, f"Operation {index + 1} keywords")
        if "," in word or len(word) > MAX_KEYWORD_CHARS:
            raise _invalid(
                f"Operation {index + 1}: each keyword is one word or phrase of at most {MAX_KEYWORD_CHARS} "
                "characters without commas",
                operation=index,
                field="keywords",
            )
    try:
        return normalize_keywords(keywords) or []
    except InvalidContent as exc:
        raise _invalid(f"Operation {index + 1}: {exc.message}", operation=index, field="keywords") from exc


def split_meta(ops: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    meta = next((op for op in ops if op["op"] == "set_meta"), None)
    return [op for op in ops if op["op"] != "set_meta"], meta


def meta_changes(meta: dict[str, Any] | None, row: dict) -> list[str]:
    if meta is None:
        return []
    current = {
        "title": row.get("title"),
        "summary": row.get("summary") or "",
        "keywords": list(row.get("keywords") or []),
    }
    return [name for name in META_FIELDS if name in meta and meta[name] != current[name]]


def meta_publish(meta: dict[str, Any] | None, row: dict) -> dict[str, Any]:
    source = row.get("summary_source")
    values: dict[str, Any] = {
        "title": None,
        "summary": row.get("summary") if source == "author" else None,
        "summary_source": "author" if source == "author" else None,
        "keywords": list(row.get("keywords") or []),
    }
    if meta is None:
        return values
    if "title" in meta:
        values["title"] = meta["title"]
    if "summary" in meta:
        values["summary"] = meta["summary"] or None
        values["summary_source"] = "author" if meta["summary"] else None
    else:
        values["summary"] = row.get("summary")
        values["summary_source"] = source
    if "keywords" in meta:
        values["keywords"] = list(meta["keywords"])
    return values


def require_title_authority(artifacts: Any, actor: Any, current: dict, meta: dict[str, Any] | None) -> None:
    if meta is not None and "title" in meta:
        artifacts._reauthorize(fresh_actor(actor), current, "manage")


def validate(
    ops: Any, idempotency_key: Any, note: Any, base_version: Any, from_version: Any, *, allow_empty: bool = False
) -> tuple[list[dict[str, Any]], str, str | None, int, int]:
    if not isinstance(ops, list) or (not ops and not allow_empty):
        raise _invalid("Send at least one operation, or take with no operations")
    if len(ops) > MAX_OPS:
        raise _invalid(f"Send at most {MAX_OPS} operations in one edit")
    clean = [_op(index, item) for index, item in enumerate(ops)]
    if sum(1 for op in clean if op["op"] == "set_meta") > 1:
        raise _invalid("Send at most one set_meta operation in one edit")
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= MAX_KEY_CHARS:
        raise _invalid(f"An idempotency_key of 1 to {MAX_KEY_CHARS} characters is required")
    _storable(idempotency_key, "The idempotency_key")
    if note is not None:
        from src.artifacts.service import MAX_NOTE_CHARS

        if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
            raise _invalid(f"The note must be text of at most {MAX_NOTE_CHARS} characters")
        _storable(note, "The note")
    base = _version_number(base_version, "base_version")
    source = base if from_version is None else _version_number(from_version, "from_version")
    return clean, idempotency_key, note, base, source


def request_digest(
    ops: list[dict[str, Any]],
    base_version: int,
    from_version: int,
    note: str | None,
    take: dict[str, int] | None = None,
) -> str:
    request: dict[str, Any] = {"base_version": base_version, "from_version": from_version, "note": note, "ops": ops}
    if take is not None:
        request["take"] = take
    material = json.dumps(request, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def key_digest(actor_key: str, agent_id: str | None, artifact_id: str, idempotency_key: str) -> str:
    material = json.dumps([actor_key, agent_id or "", artifact_id, "edit", idempotency_key])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def publish_token(key_sha256: str) -> str:
    return f"{PREFIX}{key_sha256}:{uuid.uuid4().hex}"


def _default_note(planned: Planned, meta: list[str] | None = None) -> str:
    from src.artifacts.version_notes import edit_note

    if not planned.text_changes and meta:
        return f"Changed {', '.join(meta)}"
    changes = [{"old": old, "new": new} for old, new in planned.replacements]
    if not changes:
        changes = [{"old": "", "new": ""}] * int(planned.text_changes)
    return edit_note(changes, 0, agnes=False)


def _replacements(ops: list[dict[str, Any]]) -> list[Replacement]:
    return [Replacement(new=op["new"], old=op.get("old"), span=op.get("span")) for op in ops]


def fresh_actor(actor: Any) -> Any:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal

    if not isinstance(actor, dict):
        return actor
    fresh = {key: value for key, value in actor.items() if key != "level"}
    principal = fresh.get("principal")
    if isinstance(principal, AgentPrincipal):
        from src.agent_scope_intersection import resolve_caller_authority

        caller = principal.caller_user_id or principal.owner_user_id
        authority = dict(resolve_caller_authority(principal.agent_id, caller))
        if principal.channel_answer:
            from src.source_access.channel_reach import narrow_to_channel

            authority = narrow_to_channel(authority)
        fresh["principal"] = dataclasses.replace(principal, intersection=authority)
    elif isinstance(principal, ChannelAnswerPrincipal):
        from src.source_access.channel_reach import mentioner_channel_reach

        fresh["principal"] = dataclasses.replace(
            principal, intersection=mentioner_channel_reach(principal.participant_user_ids)
        )
    return fresh


def _repo() -> Any:
    from src.repositories import artifact_text_edits_repo

    return artifact_text_edits_repo()


def _refuse_final(artifact: dict) -> None:
    from src.artifacts.lifecycle import content_frozen

    if content_frozen(artifact):
        raise Finalized("this artifact is final: it cannot be edited", hint="set status back to draft to reopen it")


def render_step(artifact_id: str, version: int) -> str:
    return (
        f"Check it with artifact_render (CLI: agnes render {artifact_id} --version {version}) "
        "and report its outcome and every error it lists."
    )


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def receipt_summary(receipt: dict[str, Any]) -> str:
    source = receipt.get("from_version")
    head = f"v{receipt['version']}" + (f" from v{source}" if source is not None else "")
    facts = [_count(int(receipt["text_changes"]), "text change")]
    if receipt.get("kind") == "composed":
        for label in ("design", "behaviour", "structure"):
            facts.append(f"{label} {'unchanged' if receipt.get(f'{label}_unchanged') else 'changed'}")
        changed = receipt.get("data_changed") or []
        facts.append(f"data changed: {', '.join(changed)}" if changed else "data unchanged")
    else:
        facts.append("markup unchanged" if receipt.get("markup_unchanged") else "markup changed")
        companion = (receipt.get("parts") or {}).get("companion") or {}
        if companion.get("state") == "patched":
            facts.append("Markdown companion patched")
    meta = receipt.get("metadata_changed")
    if meta is not None:
        facts.append(f"metadata changed: {', '.join(meta)}" if meta else "metadata unchanged")
    tail = "; the look was not checked"
    if receipt.get("pinned_head") is not None:
        tail += f"; readers still see v{receipt['pinned_head']}"
    return f"{head}: {', '.join(facts)}{tail}."


def _sha(value: str | None) -> str | None:
    return None if value is None else hashlib.sha256(value.encode("utf-8")).hexdigest()


def _not_html() -> ArtifactError:
    return ArtifactError(
        "not_an_html_version",
        409,
        "this operation works on versions published as HTML; this version is Markdown",
        hint="edit a Markdown artifact by publishing a new version or replacing a section",
    )


def _refuse_composed_only(ops: list[dict[str, Any]], take: dict[str, int] | None) -> None:
    if take:
        raise ArtifactError(
            "take_not_composed",
            409,
            "take works on composed versions only; this version is a single HTML page",
            hint="use from_version to edit an older version directly",
        )
    other = sorted({op["op"] for op in ops if op["op"] != "replace_text"})
    if other:
        raise ArtifactError(
            "not_composed",
            409,
            f"{', '.join(other)} work on composed versions only; this version is a single HTML page",
            hint="use replace_text on this version",
        )


class ArtifactEditor:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts

    def _readable(self, actor: Any, artifact_id: str) -> dict:
        from app.artifacts.access import at_least

        artifact = self.artifacts.repo.get(artifact_id)
        if artifact is None or not at_least(self.artifacts._level(actor, artifact), "read"):
            raise NotFound("Artifact not found")
        return artifact

    def _target(self, actor: Any, artifact_id: str) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self._readable(actor, artifact_id)
        ArtifactContentAccess(self.artifacts).require_edit(actor, artifact)
        return artifact

    def _version(self, artifact_id: str, number: int) -> dict:
        row = self.artifacts.repo.get_version(artifact_id, number)
        if row is None:
            raise ArtifactError("version_not_found", 404, f"v{number} is not a version of this artifact")
        if row.get("state") != "live":
            raise ArtifactError("version_not_live", 409, f"v{number} is not a published version")
        return row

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

    def outline(
        self, *, actor: Any, artifact_id: str, version: int, cursor: str | None = None, limit: int = 200
    ) -> dict:
        require_enabled()
        if not 1 <= limit <= MAX_OUTLINE_LIMIT:
            raise _invalid(f"limit must be 1 to {MAX_OUTLINE_LIMIT}")
        artifact = self._readable(actor, artifact_id)
        self.artifacts._refuse_if_trashed(artifact)
        row = self._version(artifact_id, version)
        if row.get("source_type") != "html":
            raise _not_html()
        from src.artifacts.composed_publish import ComposedArtifacts
        from src.artifacts.sections import COMPOSED_READING, HTML_COMPANION
        from src.artifacts.span_sections import section_rows

        composed = ComposedArtifacts(self.artifacts)
        loaded = composed.load(artifact_id, version)
        if loaded is not None:
            self.artifacts.charge_export(artifact_id, self.artifacts._actor_key(actor), once_per=f"v{version}:outline")
            rows = section_rows(self.artifacts, actor, artifact, version, COMPOSED_READING)
            return composed.outline(artifact_id, version, loaded, row.get("html_sha256"), cursor, limit, rows)
        document, _ = self._load(row)
        rows = section_rows(self.artifacts, actor, artifact, version, HTML_COMPANION)
        result = text_edit.outline(document, cursor, limit, version=version, sections=rows)
        self.artifacts.charge_export(artifact_id, self.artifacts._actor_key(actor), once_per=f"v{version}:outline")
        return {"artifact_id": artifact_id, "version": version, "kind": "html", **result}

    def _answer(self, artifact_id: str, record: dict, *, replayed: bool) -> dict:
        parent = self.artifacts.repo.get(artifact_id) or {}
        published = int(record["revision"])
        head = parent.get("head_version")
        pinned = parent.get("head_mode") == "pinned"
        details = dict(record.get("details") or {})
        receipt: dict[str, Any] = {
            "version": published,
            "from_version": details.get("from_version"),
            "base_version": details.get("base_version"),
            "pinned_head": head if pinned and head != published else None,
            "parts": details.get("parts") or {},
            "markup_unchanged": bool(details.get("markup_unchanged")),
            "text_changes": int(record["replacements"]),
            "notice": f"{NOTICE} {render_step(artifact_id, published)}",
        }
        if "metadata_changed" in details:
            receipt["metadata_changed"] = list(details.get("metadata_changed") or [])
        if details.get("kind") == "composed":
            from src.artifacts.composed_edit import NOTICE as COMPOSED_NOTICE

            receipt.update(
                kind="composed",
                design_unchanged=bool(details.get("design_unchanged")),
                behaviour_unchanged=bool(details.get("behaviour_unchanged")),
                structure_unchanged=bool(details.get("structure_unchanged")),
                data_changed=list(details.get("data_changed") or []),
                taken=details.get("taken"),
                against_base=details.get("against_base"),
                warnings=list(details.get("warnings") or []),
                notice=f"{COMPOSED_NOTICE} {render_step(artifact_id, published)}",
            )
        receipt["summary"] = receipt_summary(receipt)
        return {
            "artifact_id": artifact_id,
            "published_version": published,
            "head_version": head,
            "head_pinned": pinned,
            "replayed": replayed,
            "receipt": receipt,
        }

    def _replayed(self, artifact_id: str, record: dict, digest: str) -> dict:
        if record["request_sha256"] != digest:
            raise ArtifactError(
                "idempotency_conflict",
                409,
                "This idempotency_key was already used for a different edit",
                hint="use a fresh idempotency_key for a new edit",
            )
        return self._answer(artifact_id, record, replayed=True)

    def _replay(self, artifact_id: str, key: str, digest: str) -> dict | None:
        record = _repo().get_by_key(artifact_id, key)
        if record is not None:
            return self._replayed(artifact_id, record, digest)
        with self.artifacts.repo.engine.connect() as conn:
            states = {
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT state FROM artifact_versions WHERE artifact_id = :id AND publish_token LIKE :prefix"
                    ),
                    {"id": artifact_id, "prefix": f"{PREFIX}{key}:%"},
                )
            }
        if "reserved" in states:
            raise ArtifactError(
                "publish_in_progress",
                409,
                "This edit is still being published",
                hint="retry with the same idempotency_key in a moment",
            )
        if states:
            committed = _repo().get_by_key(artifact_id, key)
            if committed is not None:
                return self._replayed(artifact_id, committed, digest)
            raise ArtifactError(
                "edit_receipt_missing",
                409,
                "This idempotency_key already published a version without an edit receipt",
                hint="use a fresh idempotency_key",
            )
        return None

    def edit(
        self,
        *,
        actor: Any,
        artifact_id: str,
        base_version: Any,
        ops: Any,
        idempotency_key: Any,
        from_version: Any = None,
        note: Any = None,
        take: Any = None,
        to: Any = "version",
        chat_session_id: str | None = None,
        turn_id: str | None = None,
    ) -> dict:
        from src.artifacts.composed_edit import validate_take

        require_enabled()
        if to not in TARGETS:
            raise _invalid(f"to must be one of {', '.join(TARGETS)}")
        clean_take = validate_take(take)
        clean, raw_key, clean_note, base, source = validate(
            ops, idempotency_key, note, base_version, from_version, allow_empty=clean_take is not None
        )
        artifact = self._target(actor, artifact_id)
        digest = request_digest(clean, base, source, clean_note, clean_take)
        key = key_digest(self.artifacts._actor_key(actor), self.artifacts._agent_id(actor), artifact_id, raw_key)
        if to == "working_copy":
            if any(op["op"] == "set_meta" for op in clean):
                raise _invalid(
                    "set_meta changes a published version; a working copy keeps the metadata of the version "
                    "it is published as",
                    hint="send set_meta with to=version",
                )
            return self._edit_working_copy(
                actor, artifact_id, base, source, clean, clean_take, key, digest, chat_session_id, turn_id
            )
        replayed = self._replay(artifact_id, key, digest)
        if replayed is not None:
            return replayed
        token = publish_token(key)
        try:
            return self._edit_once(actor, artifact, base, source, clean, clean_note, key, token, digest, clean_take)
        except ArtifactError as exc:
            if exc.code not in {"base_not_head", "publish_in_progress"}:
                raise
            replayed = self._replay(artifact_id, key, digest)
            if replayed is None:
                raise
            return replayed
        except Exception:
            self._settle(token)
            raise

    def _edit_working_copy(
        self,
        actor: Any,
        artifact_id: str,
        base: int,
        source: int,
        ops: list[dict[str, Any]],
        take: dict[str, int] | None,
        key: str,
        digest: str,
        chat_session_id: str | None,
        turn_id: str | None,
    ) -> dict:
        from src.artifacts.agnes_working_copy import AgnesWorkingCopies
        from src.artifacts.html_working_copies import require_enabled as require_working_copies

        require_working_copies()
        if take is not None or source != base:
            raise _invalid("A working copy is edited from its own current content; take and from_version do not apply")
        return AgnesWorkingCopies(self.artifacts).apply(
            actor=actor,
            artifact_id=artifact_id,
            base_version=base,
            ops=ops,
            key_sha256=key,
            request_sha256=digest,
            chat_session_id=chat_session_id,
            turn_id=turn_id,
        )

    def _settle(self, token: str) -> None:
        row = self.artifacts.repo.find_version_by_publish_token(token)
        if row is None or row.get("state") != "reserved":
            return
        try:
            with self.artifacts.repo.engine.begin() as conn:
                removed = self.artifacts.repo.delete_reserved_version(conn, row["artifact_id"], int(row["number"]))
        except Exception:
            log.exception("artifacts: could not remove the failed edit reservation %s", row["number"])
            return
        if not removed:
            return
        for name in (row.get("html_key"), row.get("source_key")):
            if not name:
                continue
            try:
                self.artifacts.store.delete_object(name)
            except Exception:
                log.exception("artifacts: cleanup of %s failed; reconcile will collect it", name)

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

    def _edit_once(
        self,
        actor: Any,
        artifact: dict,
        base_version: int,
        from_version: int,
        ops: list[dict[str, Any]],
        note: str | None,
        key: str,
        token: str,
        digest: str,
        take: dict[str, int] | None = None,
    ) -> dict:
        from src import request_memo
        from src.artifacts.composed_publish import ComposedArtifacts
        from src.artifacts.errors import KindMismatch
        from src.workflows.lifecycle import refuse_generic_publish

        artifact_id = artifact["id"]
        self.artifacts._refuse_if_trashed(artifact)
        _refuse_final(artifact)
        if artifact.get("content_kind") == "sheet":
            raise KindMismatch("this artifact is a Sheet; these edits change HTML artifacts only")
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
        base_row = self._version(artifact_id, int(live))
        source_row = base_row if from_version == live else self._version(artifact_id, from_version)
        if source_row.get("source_type") != "html":
            raise _not_html()
        content_ops, meta = split_meta(ops)
        changes = meta_changes(meta, base_row)
        loaded = ComposedArtifacts(self.artifacts).load(artifact_id, from_version)
        if loaded is not None:
            from src.artifacts.composed_edit import ComposedEdit

            return ComposedEdit(self).run(
                actor=actor,
                artifact_id=artifact_id,
                base_row=base_row,
                live=int(live),
                source=loaded,
                base_version=base_version,
                from_version=from_version,
                ops=content_ops,
                take=take,
                note=note,
                key=key,
                token=token,
                digest=digest,
                meta=meta,
                changes=changes,
            )
        _refuse_composed_only(content_ops, take)
        document, companion = self._load(source_row)
        if content_ops:
            planned = text_edit.plan(document, companion, _replacements(content_ops), allow_unchanged=bool(changes))
        elif changes:
            planned = Planned(document, companion, "none", True, 0)
        else:
            raise _invalid("The edit changes nothing")
        request_memo.clear()
        details = {
            "from_version": from_version,
            "base_version": base_version,
            "parts": {
                "html": {"before_sha256": _sha(document), "after_sha256": _sha(planned.html)},
                "companion": {
                    "state": planned.companion_state,
                    "before_sha256": _sha(companion),
                    "after_sha256": _sha(planned.companion),
                },
            },
            "markup_unchanged": planned.markup_unchanged,
        }
        if meta is not None:
            details["metadata_changed"] = changes
        written = self._publish(
            actor, artifact_id, base_row, int(live), planned, note, key, token, digest, details, meta, changes
        )
        record = _repo().get(artifact_id, token)
        if record is None or int(record["revision"]) != int(written["number"]):
            raise StorageFailed("The edit receipt was not recorded")
        return self._answer(artifact_id, record, replayed=False)

    def _publish(
        self,
        actor: Any,
        artifact_id: str,
        row: dict,
        live: int,
        planned: Planned,
        note: str | None,
        key: str,
        token: str,
        digest: str,
        details: dict[str, Any],
        meta: dict[str, Any] | None = None,
        changes: list[str] | None = None,
    ) -> dict:
        from src import request_memo
        from src.artifacts.content_access import ArtifactContentAccess
        from src.repositories.artifact_text_edits_pg import ReceiptConflict

        expected = hashlib.sha256(planned.html.encode("utf-8")).hexdigest()
        count = planned.text_changes

        def check(conn: Any, published_id: str, number: int) -> None:
            request_memo.clear()
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            if not enabled():
                raise EditDisabled("Editing was turned off; nothing was published")
            self.artifacts._refuse_if_trashed(current)
            _refuse_final(current)
            ArtifactContentAccess(self.artifacts).require_edit(fresh_actor(actor), current)
            require_title_authority(self.artifacts, actor, current, meta)
            stored = conn.execute(
                sa.text("SELECT html_sha256 FROM artifact_versions WHERE artifact_id = :id AND number = :number"),
                {"id": published_id, "number": number},
            ).scalar()
            if stored != expected:
                raise InvalidState("the stored page differs from the edit; nothing was published")
            try:
                _repo().store(
                    conn,
                    published_id,
                    token,
                    key_sha256=key,
                    request_sha256=digest,
                    revision=number,
                    replacements=count,
                    companion=planned.companion_state,
                    details=details,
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
                    "the edit could not be recorded; nothing was published",
                    hint="retry with the same idempotency_key",
                ) from exc

        content: dict[str, Any] = {"html": planned.html}
        if planned.companion is not None:
            content["markdown_source"] = planned.companion
        values = meta_publish(meta, row)
        return self.artifacts.submit_version(
            actor=actor,
            artifact_id=artifact_id,
            content=content,
            note=note if note is not None else _default_note(planned, changes or []),
            base_version=live,
            title=values["title"],
            design_system_ref=None,
            summary=values["summary"],
            summary_source=values["summary_source"],
            keywords=values["keywords"],
            publish_token=token,
            in_version_txn=guard,
            revision_title=row["title"],
            inherit_design=True,
        )
