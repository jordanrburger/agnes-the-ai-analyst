from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts.errors import ArtifactError, BaseNotHead, InvalidContent, NotFound, StorageFailed
from src.artifacts.sections import (
    COMPOSED_READING,
    MARKDOWN,
    NO_SOURCE,
    OK,
    PARSER_VERSION,
    TOO_MANY,
    Outline,
    SectionHint,
    build_rows,
    current_settings,
    effective,
    max_sections,
    outline_of,
    rows_of,
    source_kind,
    splice,
)

OMITTED: Any = object()
SECTION_ID = re.compile(r"sec_[0-9a-f]{16}")
SHA256 = re.compile(r"[0-9a-f]{64}")
ATTEMPTS = 3
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutlineWrite:
    outline: Outline
    hint: SectionHint | None
    base_rows: tuple[dict, ...] = ()


def resolve_kind(
    artifacts: Any, artifact_id: str, is_home: bool, row: dict, kind_hint: str | None = None
) -> str | None:
    source_type = row.get("source_type", "markdown")
    has_source = bool(row.get("source_key"))
    composed = kind_hint == COMPOSED_READING
    if kind_hint is None and has_source and is_home and source_type == "html":
        from src.artifacts.composed_publish import ComposedArtifacts

        composed = ComposedArtifacts(artifacts).is_composed(artifact_id, int(row["number"]))
    return source_kind(source_type, has_source, composed)


def section_source(
    artifacts: Any, artifact_id: str, is_home: bool, row: dict, kind_hint: str | None = None
) -> tuple[bytes | None, str | None]:
    kind = resolve_kind(artifacts, artifact_id, is_home, row, kind_hint)
    if kind is None:
        return None, None
    raw = artifacts.store.get_bytes(row["source_key"])
    if raw is None:
        raise StorageFailed("Page source is unavailable")
    return raw, kind


def checked_source(artifacts: Any, row: dict, outline: dict) -> bytes:
    raw = artifacts.store.get_bytes(row["source_key"]) if row.get("source_key") else None
    if raw is None:
        raise StorageFailed("Page source is unavailable")
    if hashlib.sha256(raw).hexdigest() != outline["source_sha256"]:
        raise StorageFailed("Page source does not match its outline")
    return raw


def _repo() -> Any:
    from src.repositories import artifact_revision_outlines_repo

    return artifact_revision_outlines_repo()


def maps_and_repairs(keys: list[tuple[str, int]]) -> tuple[dict[tuple[str, int], dict], set[tuple[str, int]]]:
    from src.repository_errors import RequiresPostgresBackend

    try:
        stored = _repo().get_many(keys)
    except RequiresPostgresBackend:
        return {}, set()
    found: dict[tuple[str, int], dict] = {}
    repairs: set[tuple[str, int]] = set()
    for key in keys:
        row = stored.get(key)
        current = effective(row)
        if current is not None:
            found[key] = current
        elif row is None or int(row["parser_version"]) <= PARSER_VERSION:
            repairs.add(key)
    return found, repairs


def lookup_maps(keys: list[tuple[str, int]]) -> dict[tuple[str, int], dict]:
    return maps_and_repairs(keys)[0]


def _fresh(stored: dict | None) -> bool:
    return (
        stored is not None
        and stored["parser_version"] == PARSER_VERSION
        and not (stored["status"] == TOO_MANY and stored["section_count"] <= max_sections())
    )


def _unavailable() -> ArtifactError:
    return ArtifactError(
        "outline_unavailable",
        503,
        "This revision's outline was written by a newer Agnes version",
        hint="retry once this instance runs that Agnes version, or ask an admin to finish the upgrade",
    )


def _carried_rows(outline: Outline, stored: dict | None, page_id: str, number: int) -> list[dict]:
    older = stored is not None and stored["parser_version"] < PARSER_VERSION and stored["status"] == OK
    old = list(stored["sections"]) if older and stored is not None else []
    if (
        old
        and stored is not None
        and outline.status == OK
        and outline.source_sha256 == stored["source_sha256"]
        and len(old) == len(outline.sections)
        and all(
            (section.level, section.start, section.end, section.sha256)
            == (entry["level"], entry["start"], entry["end"], entry["sha256"])
            for section, entry in zip(outline.sections, old, strict=True)
        )
    ):
        return rows_of(outline.sections, [entry["id"] for entry in old])
    return build_rows(outline, old, None, page_id, number, True)


def ensure_map(
    artifacts: Any,
    artifact_id: str,
    page_id: str,
    is_home: bool,
    number: int,
    row: dict,
    kind_hint: str | None = None,
) -> dict:
    repo = _repo()
    stored = repo.get(page_id, number)
    if stored is not None and stored["parser_version"] > PARSER_VERSION:
        raise _unavailable()
    if _fresh(stored):
        current = effective(stored)
        assert current is not None
        return current
    raw, kind = section_source(artifacts, artifact_id, is_home, row, kind_hint)
    same = stored is not None and stored["parser_version"] == PARSER_VERSION
    recorded = stored.get("parser_settings") if same and stored is not None else None
    settings = recorded if isinstance(recorded, dict) else current_settings()
    outline = outline_of(raw, kind, settings)
    replace = stored is not None
    for _ in range(2):
        rows = _carried_rows(outline, stored, page_id, number)
        with repo.engine.begin() as conn:
            repo.store(
                conn,
                artifact_id,
                page_id,
                number,
                status=outline.status,
                source_sha256=outline.source_sha256,
                parser_version=PARSER_VERSION,
                section_count=outline.section_count,
                sections=rows,
                source_kind=outline.source_kind,
                parser_settings=outline.settings,
                replace_stale=replace,
            )
        found = repo.get(page_id, number)
        if found is None:
            raise NotFound("Page version not found")
        current = effective(found)
        if current is not None:
            return current
        if found["parser_version"] > PARSER_VERSION:
            raise _unavailable()
        stored, replace = found, True
    raise _unavailable()


def _lazy_base_rows(
    page_id: str, base_version: int, version_row: Any, store: Any, settings: dict, kind_of: Any
) -> tuple[dict, ...]:
    from src.repository_errors import RequiresPostgresBackend

    try:
        raw_stored = _repo().get(page_id, base_version)
        stored = effective(raw_stored)
        if stored is not None and stored["status"] == OK:
            return ()
        row = version_row(base_version)
        if row is None or row.get("state") != "live" or not row.get("source_key"):
            return ()
        kind = kind_of(row)
        if kind is None:
            return ()
        raw = store.get_bytes(row["source_key"])
        outline = outline_of(raw, kind, settings)
        return tuple(_carried_rows(outline, raw_stored, page_id, base_version))
    except RequiresPostgresBackend:
        return ()
    except Exception:
        log.exception("artifacts: could not outline base revision %s of %s", base_version, page_id)
        return ()


def prepare_outline(
    source: bytes | None,
    source_type: str,
    hint: SectionHint | None = None,
    *,
    kind_hint: str | None = None,
    base_version: int | None = None,
    page_id: str | None = None,
    version_row: Any = None,
    store: Any = None,
    kind_of: Any = None,
) -> OutlineWrite | None:
    from app.artifacts.knowledge import enabled

    if not enabled():
        return None
    settings = hint.settings if hint is not None and hint.settings is not None else current_settings()
    kind = source_kind(source_type, source is not None, kind_hint == COMPOSED_READING)
    outline = outline_of(source, kind, settings)
    base: tuple[dict, ...] = ()
    if outline.status == OK and base_version and page_id and version_row is not None and store is not None:
        resolver = kind_of or (lambda row: source_kind(row.get("source_type", "markdown"), True))
        base = _lazy_base_rows(page_id, int(base_version), version_row, store, settings, resolver)
    return OutlineWrite(outline, hint, base)


def record_outline(
    conn: Any, artifact_id: str, page_id: str, revision: int, base_revision: int | None, write: OutlineWrite | None
) -> None:
    if write is None:
        return
    from src.repository_errors import RequiresPostgresBackend

    try:
        repo = _repo()
    except RequiresPostgresBackend:
        return
    base: list[dict] = list(write.base_rows)
    if base_revision:
        row = effective(repo.get(page_id, int(base_revision), conn=conn))
        if row is not None and row["status"] == OK:
            base = list(row["sections"])
    outline = write.outline
    rows = build_rows(outline, base, write.hint, page_id, revision)
    repo.store(
        conn,
        artifact_id,
        page_id,
        revision,
        status=outline.status,
        source_sha256=outline.source_sha256,
        parser_version=PARSER_VERSION,
        section_count=outline.section_count,
        sections=rows,
        source_kind=outline.source_kind,
        parser_settings=outline.settings,
    )


def _public(entry: dict) -> dict:
    return {
        key: entry[key]
        for key in (
            "id",
            "ordinal",
            "level",
            "heading",
            "parent_id",
            "start",
            "end",
            "size",
            "sha256",
            "content_sha256",
        )
    }


def _conflict(message: str, revision: int | None, entry: dict | None) -> ArtifactError:
    return ArtifactError(
        "section_conflict",
        409,
        message,
        hint="read the section again from the current revision and reapply your change",
        extra={"current_revision": revision, "current_sha256": entry["sha256"] if entry else None},
    )


class SectionEditor:
    def __init__(self, pages: Any):
        self.pages = pages
        self.artifacts = pages.artifacts

    def _resolve(self, actor: Any, artifact_id: str, page_id: str, *, write: bool) -> tuple[dict, Any, dict]:
        from src.artifacts.pages import resolve_page

        parent = self.pages._parent(actor, artifact_id, write=write)
        ref = resolve_page(parent, page_id, repo=self.pages.repo)
        page = self.pages.get(actor=actor, artifact_id=artifact_id, page_id=page_id)
        return parent, ref, page

    @staticmethod
    def _label(ref: Any) -> str:
        return "home" if ref.is_home else ref.canonical_id

    def _row(self, artifact_id: str, ref: Any, number: int) -> dict:
        row = (
            self.artifacts.repo.get_version(artifact_id, number)
            if ref.is_home
            else self.pages.repo.version(ref.canonical_id, number)
        )
        if row is None or row["state"] != "live":
            raise NotFound("Page version not found")
        return row

    def _newest(self, artifact_id: str, ref: Any) -> tuple[int | None, int | None]:
        if ref.is_home:
            statement = (
                "SELECT max(number) FILTER (WHERE state = 'live'), max(number) FROM artifact_versions "
                "WHERE artifact_id = :id AND state IN ('live', 'reserved')"
            )
            params = {"id": artifact_id}
        else:
            statement = (
                "SELECT max(number) FILTER (WHERE state = 'live'), max(number) FROM artifact_page_versions "
                "WHERE page_id = :id AND state IN ('live', 'reserved')"
            )
            params = {"id": ref.canonical_id}
        with self.pages.repo.engine.connect() as conn:
            live, newest = conn.execute(sa.text(statement), params).one()
        return live, newest

    def _outline(self, artifact_id: str, ref: Any, number: int, row: dict) -> dict:
        return ensure_map(self.artifacts, artifact_id, ref.canonical_id, ref.is_home, number, row)

    @staticmethod
    def _find(outline: dict, section_id: str) -> tuple[int, dict] | None:
        for index, entry in enumerate(outline["sections"]):
            if entry["id"] == section_id:
                return index, entry
        return None

    def _frame(self, parent: dict, ref: Any, page: dict, number: int, outline: dict) -> dict:
        return {
            "artifact_id": parent["id"],
            "page_id": self._label(ref),
            "canonical_id": ref.canonical_id,
            "kind": "home" if ref.is_home else "page",
            "version": number,
            "head_version": page["head_version"],
            "head_pinned": bool(ref.is_home and parent.get("head_mode") == "pinned"),
            "status": outline["status"],
            "source_sha256": outline["source_sha256"],
            "parser_version": outline["parser_version"],
            "source_kind": outline.get("source_kind"),
        }

    def _require_source_access(self, actor: Any, parent: dict, ref: Any) -> None:
        from src.artifacts.section_access import may_address_sections

        if may_address_sections(self.artifacts, actor, parent, ref):
            return
        if not ref.is_home:
            raise NotFound("Page not found")
        raise ArtifactError(
            "insufficient_level",
            403,
            "reading the retained source needs Editor access",
            hint="ask the artifact's owner for Editor access, or read the agent representation instead",
        )

    def _read_target(self, actor: Any, artifact_id: str, page_id: str, version: int | None) -> tuple:
        parent, ref, page = self._resolve(actor, artifact_id, page_id, write=False)
        number = version if version is not None else page["head_version"]
        if number is None:
            raise NotFound("Page version not found")
        self._require_source_access(actor, parent, ref)
        row = self._row(artifact_id, ref, int(number))
        outline = self._outline(artifact_id, ref, int(number), row)
        self.artifacts.charge_export(
            artifact_id, self.artifacts._actor_key(actor), once_per=f"page:{self._label(ref)}:{number}:agent"
        )
        return parent, ref, page, int(number), row, outline

    def outline(self, *, actor: Any, artifact_id: str, page_id: str, version: int | None = None) -> dict:
        parent, ref, page, number, _, outline = self._read_target(actor, artifact_id, page_id, version)
        return {
            **self._frame(parent, ref, page, number, outline),
            "section_count": outline["section_count"],
            "sections": [_public(entry) for entry in outline["sections"]],
        }

    def read(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        section_id: str,
        version: int | None = None,
        offset: int = 0,
        limit: int = 40000,
    ) -> dict:
        if offset < 0 or not 1 <= limit <= 200000:
            raise InvalidContent("Invalid section read offset or limit")
        parent, ref, page, number, row, outline = self._read_target(actor, artifact_id, page_id, version)
        found = self._find(outline, section_id) if SECTION_ID.fullmatch(section_id) else None
        if found is None:
            raise NotFound("Section not found")
        _, entry = found
        raw = checked_source(self.artifacts, row, outline)
        text = raw.decode("utf-8")[entry["start"] : entry["end"]]
        end = min(len(text), offset + limit)
        return {
            **self._frame(parent, ref, page, number, outline),
            "section": _public(entry),
            "total_chars": len(text),
            "offset": offset,
            "truncated": end < len(text),
            "next_offset": end if end < len(text) else None,
            "content": text[offset:end],
        }

    @staticmethod
    def _token(
        actor_key: str, canonical: str, section_id: str, key: str, markdown: str, expected: str, fields: dict
    ) -> str:
        material = json.dumps(
            [
                actor_key,
                canonical,
                section_id,
                key,
                hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                expected,
                {name: None if value is OMITTED else [value] for name, value in sorted(fields.items())},
            ],
            sort_keys=True,
        )
        return "sec:" + hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _receipt(self, artifact_id: str, ref: Any, token: str) -> dict | None:
        if ref.is_home:
            return self.artifacts.repo.find_version_by_publish_token(token)
        return self.pages.repo.receipt(ref.canonical_id, token)

    def _saved(self, artifact_id: str, ref: Any, saved: dict, section_id: str, replayed: bool) -> dict:
        parent = self.artifacts.repo.get(artifact_id)
        number = int(saved["number"])
        row = self._row(artifact_id, ref, number)
        outline = self._outline(artifact_id, ref, number, row)
        found = self._find(outline, section_id)
        head = (
            parent["head_version"]
            if ref.is_home
            else self.pages.repo.get(artifact_id, ref.canonical_id)["head_version"]
        )
        return {
            "artifact_id": artifact_id,
            "page_id": self._label(ref),
            "canonical_id": ref.canonical_id,
            "kind": "home" if ref.is_home else "page",
            "revision": number,
            "published_version": number,
            "title": row["title"],
            "head_version": head,
            "head_pinned": bool(ref.is_home and parent.get("head_mode") == "pinned"),
            "replayed": replayed,
            "source_sha256": outline["source_sha256"],
            "section": _public(found[1]) if found else None,
        }

    def _replay(self, artifact_id: str, ref: Any, token: str, section_id: str) -> dict | None:
        existing = self._receipt(artifact_id, ref, token)
        if existing is None:
            return None
        if existing["state"] != "live":
            raise ArtifactError(
                "publish_in_progress",
                409,
                "This section replacement is still being published",
                hint="retry with the same idempotency_key in a moment",
            )
        return self._saved(artifact_id, ref, existing, section_id, True)

    def replace(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        section_id: str,
        expected_sha256: str,
        markdown: str,
        base_version: int,
        idempotency_key: str,
        note: str | None = None,
        title: Any = OMITTED,
        summary: Any = OMITTED,
        keywords: Any = OMITTED,
    ) -> dict:
        _, ref, _ = self._resolve(actor, artifact_id, page_id, write=True)
        if not SECTION_ID.fullmatch(section_id) or not SHA256.fullmatch(expected_sha256):
            raise InvalidContent("Send a section id and the sha256 of the section you read")
        if not idempotency_key or len(idempotency_key) > 200:
            raise InvalidContent("An idempotency_key of 1 to 200 characters is required")
        try:
            markdown.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InvalidContent("The replacement is not valid UTF-8 text") from exc
        token = self._token(
            f"{self.artifacts._actor_key(actor)}\0{self.artifacts._agent_id(actor) or ''}",
            ref.canonical_id,
            section_id,
            idempotency_key,
            markdown,
            expected_sha256,
            {
                "base_version": base_version,
                "note": note,
                "title": title,
                "summary": summary,
                "keywords": keywords,
            },
        )
        replayed = self._replay(artifact_id, ref, token, section_id)
        if replayed is not None:
            return replayed
        try:
            return self._replace_once(
                actor,
                artifact_id,
                ref,
                section_id,
                expected_sha256,
                markdown,
                base_version,
                note,
                title,
                summary,
                keywords,
                token,
            )
        except ArtifactError as exc:
            if exc.code not in {"section_conflict", "publish_in_progress"}:
                raise
            replayed = self._replay(artifact_id, ref, token, section_id)
            if replayed is None:
                raise
            return replayed

    def _replace_once(
        self,
        actor: Any,
        artifact_id: str,
        ref: Any,
        section_id: str,
        expected_sha256: str,
        markdown: str,
        base_version: int,
        note: str | None,
        title: Any,
        summary: Any,
        keywords: Any,
        token: str,
    ) -> dict:
        last: dict | None = None
        for _ in range(ATTEMPTS):
            live, newest = self._newest(artifact_id, ref)
            if live is None:
                raise NotFound("Page not found")
            if newest is not None and newest > live:
                raise ArtifactError(
                    "publish_in_progress",
                    409,
                    "Another revision of this page is being published",
                    hint="retry in a moment with the same idempotency_key",
                )
            if base_version < 1 or base_version > live:
                raise InvalidContent("The base version does not exist")
            row = self._row(artifact_id, ref, live)
            outline = self._outline(artifact_id, ref, live, row)
            self._require_replaceable(ref, outline)
            if outline["status"] == TOO_MANY:
                raise ArtifactError(
                    "section_limit", 409, "This page has more sections than artifacts.limits.max_sections_per_revision"
                )
            if outline["status"] == NO_SOURCE:
                raise ArtifactError("no_sections", 409, "This page has no Markdown sections to edit")
            found = self._find(outline, section_id)
            if found is None:
                raise _conflict("The section no longer exists in the current revision", live, None)
            index, entry = found
            if entry["sha256"] != expected_sha256:
                raise _conflict("The section changed since you read it", live, entry)
            if base_version != live:
                self._require_same_place(artifact_id, ref, base_version, section_id, entry, live)
            raw = checked_source(self.artifacts, row, outline)
            settings = outline.get("parser_settings")
            if not isinstance(settings, dict):
                raise StorageFailed("Page outline has no parser settings")
            text, _ = splice(raw.decode("utf-8"), list(outline["sections"]), index, markdown, settings)
            hint = SectionHint(section_id, index, settings)
            try:
                last = self._publish(
                    actor, artifact_id, ref, row, live, text, hint, note, title, summary, keywords, token
                )
                break
            except BaseNotHead:
                continue
            except sa.exc.IntegrityError:
                replayed = self._replay(artifact_id, ref, token, section_id)
                if replayed is not None:
                    return replayed
                raise
        if last is None:
            raise ArtifactError(
                "section_conflict",
                409,
                "The page kept changing while the section was replaced",
                hint="read the section again and retry",
            )
        return self._saved(artifact_id, ref, last, section_id, False)

    @staticmethod
    def _require_replaceable(ref: Any, outline: dict) -> None:
        kind = outline.get("source_kind")
        if outline["status"] == NO_SOURCE or kind in (None, MARKDOWN):
            return
        if ref.is_home:
            hint = (
                "this revision is HTML; list its span or block ids with `agnes artifact outline` and change them "
                "with `agnes artifact edit`"
            )
        else:
            hint = "this Page is HTML; publish a new revision of the Page with its HTML and Markdown companion"
        raise ArtifactError(
            "section_replace_unsupported",
            409,
            "Sections of this revision can be read but not replaced",
            hint=hint,
            extra={"source_kind": kind},
        )

    def _require_same_place(
        self, artifact_id: str, ref: Any, base_version: int, section_id: str, entry: dict, live: int
    ) -> None:
        try:
            base_row = self._row(artifact_id, ref, base_version)
        except NotFound:
            raise _conflict("The revision you edited is gone", live, entry) from None
        before = self._find(self._outline(artifact_id, ref, base_version, base_row), section_id)
        if before is None or before[1]["parent_id"] != entry["parent_id"] or before[1]["level"] != entry["level"]:
            raise _conflict("The section moved to another place in the page", live, entry)

    def _publish(
        self,
        actor: Any,
        artifact_id: str,
        ref: Any,
        row: dict,
        live: int,
        text: str,
        hint: SectionHint,
        note: str | None,
        title: Any,
        summary: Any,
        keywords: Any,
        token: str,
    ) -> dict:
        from src.artifacts.summaries import normalize_summary

        explicit_title = None if title is OMITTED else title
        if ref.is_home:
            return self._publish_home(
                actor, artifact_id, row, live, text, hint, note, explicit_title, summary, keywords, token
            )
        carried = summary is OMITTED
        kept = row.get("summary") if carried else normalize_summary(summary)
        return self.pages.publish(
            actor=actor,
            artifact_id=artifact_id,
            page_id=ref.canonical_id,
            markdown=text,
            base_version=live,
            title=explicit_title,
            note=note,
            publish_token=token,
            summary=kept,
            keywords=list(row.get("keywords") or []) if keywords is OMITTED else keywords,
            summary_source=(row.get("summary_source") if carried else "author"),
            section_hint=hint,
        )

    def _publish_home(
        self,
        actor: Any,
        artifact_id: str,
        row: dict,
        live: int,
        text: str,
        hint: SectionHint,
        note: str | None,
        title: str | None,
        summary: Any,
        keywords: Any,
        token: str,
    ) -> dict:
        from app.artifacts.knowledge import enabled
        from src.artifacts.content_access import ArtifactContentAccess
        from src.artifacts.summaries import normalize_summary
        from src.workflows.lifecycle import refuse_generic_publish

        refuse_generic_publish(artifact_id)

        def guard(conn: Any, published_id: str, number: int) -> None:
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None or current.get("status") == "trashed" or not enabled():
                raise NotFound("Artifact not found")
            self.artifacts._refuse_if_finalized(current)
            ArtifactContentAccess(self.artifacts).require_edit(actor, current)

        if summary is OMITTED:
            kept = row.get("summary") if row.get("summary_source") == "author" else None
        else:
            kept = normalize_summary(summary)
        return self.artifacts.submit_version(
            actor=actor,
            artifact_id=artifact_id,
            content={"markdown": text},
            note=note,
            base_version=live,
            title=title,
            design_system_ref=None,
            summary=kept,
            keywords=list(row.get("keywords") or []) if keywords is OMITTED else keywords,
            publish_token=token,
            in_version_txn=guard,
            section_hint=hint,
            revision_title=row["title"],
        )
