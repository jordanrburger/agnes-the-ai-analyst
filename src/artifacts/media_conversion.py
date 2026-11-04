from __future__ import annotations

import contextlib
import hashlib
import json
import threading
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts import asset_refs
from src.artifacts import assets as asset_service
from src.artifacts.errors import ArtifactError, BaseNotHead, InvalidContent, InvalidState, NotFound, StorageFailed
from src.artifacts.media_scan import (
    NotConvertible,
    Payload,
    Refused,
    Scan,
    Span,
    TooManyMedia,
    inspect,
    iter_decoded,
    scan_html,
    scan_markdown,
    splice,
)
from src.artifacts.section_edit import SectionEditor

PREFIX = "med:"

_active = 0
_active_lock = threading.Lock()


def media_limits() -> dict[str, int]:
    from app.instance_config import artifacts_limits

    values = artifacts_limits()
    return {
        "max_media_conversions_per_call": int(values["max_media_conversions_per_call"]),
        "max_concurrent_media_conversions": int(values["max_concurrent_media_conversions"]),
    }


@contextlib.contextmanager
def conversion_slot() -> Iterator[None]:
    global _active
    cap = media_limits()["max_concurrent_media_conversions"]
    with _active_lock:
        if _active >= cap:
            raise ArtifactError(
                "too_many_media_conversions",
                429,
                "too many media conversions are running; retry in a moment",
                hint="artifacts.limits.max_concurrent_media_conversions",
            )
        _active += 1
    try:
        yield
    finally:
        with _active_lock:
            _active -= 1


class ReceiptReplay(InvalidState):
    CODE = "publish_in_progress"


@dataclass
class Plan:
    kind: str
    text: str
    companion: str | None
    primary: list[tuple[Span, Payload]]
    secondary: list[tuple[Span, Payload]]
    skipped: Counter

    @property
    def hashes(self) -> list[str]:
        ordered: dict[str, None] = {}
        for _, payload in self.primary:
            ordered.setdefault(payload.sha256, None)
        return list(ordered)

    @property
    def occurrences(self) -> int:
        return len(self.primary) + len(self.secondary)


def _repo() -> Any:
    from src.repositories import artifact_media_conversions_repo

    return artifact_media_conversions_repo()


class MediaConverter:
    def __init__(self, pages: Any):
        self.pages = pages
        self.artifacts = pages.artifacts
        self.editor = SectionEditor(pages)

    @staticmethod
    def _token(actor_key: str, canonical: str, key: str, base_version: int, note: str | None) -> str:
        material = json.dumps([actor_key, canonical, "convert-media", key, base_version, note], sort_keys=True)
        return PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _head(self, artifact_id: str, ref: Any) -> tuple[int | None, bool]:
        parent = self.artifacts.repo.get(artifact_id)
        pinned = bool(ref.is_home and parent and parent.get("head_mode") == "pinned")
        if ref.is_home:
            return (parent["head_version"] if parent else None), pinned
        page = self.pages.repo.get(artifact_id, ref.canonical_id)
        return (page["head_version"] if page else None), pinned

    def _frame(self, artifact_id: str, ref: Any) -> dict:
        head, pinned = self._head(artifact_id, ref)
        return {
            "artifact_id": artifact_id,
            "page_id": self.editor._label(ref),
            "canonical_id": ref.canonical_id,
            "kind": "home" if ref.is_home else "page",
            "head_version": head,
            "head_pinned": pinned,
        }

    def _answer(self, artifact_id: str, ref: Any, record: dict, *, replayed: bool) -> dict:
        frame = self._frame(artifact_id, ref)
        return {
            **frame,
            "published_version": None if record["revision"] is None else int(record["revision"]),
            "converted": int(record["converted"]),
            "uploaded": int(record["uploaded"]),
            "skipped": dict(record["skipped"] or {}),
            "inline_bytes_removed": int(record["inline_bytes_removed"]),
            "replayed": replayed,
        }

    def _replay(self, artifact_id: str, ref: Any, token: str) -> dict | None:
        record = _repo().get(ref.canonical_id, token)
        if record is not None:
            return self._answer(artifact_id, ref, record, replayed=True)
        existing = self.editor._receipt(artifact_id, ref, token)
        if existing is None:
            return None
        if existing["state"] != "live":
            raise ArtifactError(
                "publish_in_progress",
                409,
                "This media conversion is still being published",
                hint="retry with the same idempotency_key in a moment",
            )
        raise ArtifactError(
            "conversion_receipt_missing",
            409,
            "This idempotency_key already published a revision that was not a media conversion",
            hint="use a fresh idempotency_key",
        )

    def convert(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        base_version: int,
        idempotency_key: str,
        note: str | None = None,
    ) -> dict:
        _, ref, _ = self.editor._resolve(actor, artifact_id, page_id, write=True)
        if not idempotency_key or len(idempotency_key) > 200:
            raise InvalidContent("An idempotency_key of 1 to 200 characters is required")
        try:
            idempotency_key.encode("utf-8")
            if note is not None:
                note.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InvalidContent("The idempotency_key and note must be valid UTF-8 text") from exc
        token = self._token(
            f"{self.artifacts._actor_key(actor)}\0{self.artifacts._agent_id(actor) or ''}",
            ref.canonical_id,
            idempotency_key,
            base_version,
            note,
        )
        replayed = self._replay(artifact_id, ref, token)
        if replayed is not None:
            return replayed
        try:
            with conversion_slot():
                return self._convert_once(actor, artifact_id, ref, base_version, note, token)
        except ArtifactError as exc:
            if exc.code not in {"base_not_head", "publish_in_progress"}:
                raise
            replayed = self._replay(artifact_id, ref, token)
            if replayed is None:
                raise
            return replayed
        except sa.exc.IntegrityError:
            replayed = self._replay(artifact_id, ref, token)
            if replayed is None:
                raise
            return replayed

    def _authorizer(self, actor: Any, artifact_id: str) -> Any:
        from src import request_memo
        from src.artifacts.content_access import ArtifactContentAccess

        def check(conn: Any = None) -> None:
            request_memo.clear()
            artifact = (
                self.artifacts.repo.get(artifact_id) if conn is None else self.artifacts.repo.get_in(conn, artifact_id)
            )
            if artifact is None:
                raise NotFound("Artifact not found")
            ArtifactContentAccess(self.artifacts).require_edit(actor, artifact)

        return check

    def _load(self, artifact_id: str, row: dict) -> tuple[str, str, str | None]:
        store = self.artifacts.store
        kind = row.get("source_type", "markdown")
        if kind == "markdown":
            raw = store.get_bytes(row["source_key"])
            if raw is None:
                raise StorageFailed("Page source is unavailable")
            return "markdown", raw.decode("utf-8"), None
        raw = store.get_bytes(row["html_key"])
        if raw is None:
            raise StorageFailed("Page source is unavailable")
        companion = None
        if row.get("source_key"):
            side = store.get_bytes(row["source_key"])
            if side is None:
                raise StorageFailed("Page source is unavailable")
            companion = side.decode("utf-8")
        return "html", raw.decode("utf-8"), companion

    def _plan(self, kind: str, text: str, companion: str | None) -> Plan:
        configured = asset_service.limits()
        max_bytes = configured["max_asset_bytes"]
        cap = media_limits()["max_media_conversions_per_call"]
        try:
            scan: Scan = scan_markdown(text, cap * 10) if kind == "markdown" else scan_html(text, cap * 10)
            side = scan_markdown(companion, cap * 10) if companion is not None else None
        except NotConvertible as exc:
            raise ArtifactError(
                "document_not_convertible",
                422,
                f"the page cannot be converted safely because it contains {exc.construct}",
                hint="rewrite that part of the page, or upload the media and reference it with agnes-asset: markers",
                extra={"construct": exc.construct},
            ) from exc
        except TooManyMedia as exc:
            raise self._too_many(cap) from exc
        skipped: Counter = Counter(scan.skipped)
        memo: dict[tuple[str, str], Payload | Refused] = {}

        def judge(span: Span) -> Payload | Refused:
            key = (span.value, span.position)
            if key not in memo:
                memo[key] = inspect(span, max_bytes)
            return memo[key]

        primary: list[tuple[Span, Payload]] = []
        for span in scan.spans:
            outcome = judge(span)
            if isinstance(outcome, Refused):
                skipped[outcome.reason] += 1
            else:
                primary.append((span, outcome))
        secondary: list[tuple[Span, Payload]] = []
        if side is not None:
            skipped.update(side.skipped)
            referenced = {payload.sha256 for _, payload in primary}
            referenced.update(asset_refs.extract(text, strict=False, limit=None))
            for span in side.spans:
                outcome = judge(span)
                if isinstance(outcome, Refused):
                    skipped[outcome.reason] += 1
                elif outcome.sha256 in referenced:
                    secondary.append((span, outcome))
                else:
                    skipped["companion_only"] += 1
        plan = Plan(kind, text, companion, primary, secondary, skipped)
        if plan.occurrences > cap:
            raise self._too_many(cap)
        return plan

    @staticmethod
    def _too_many(cap: int) -> ArtifactError:
        return ArtifactError(
            "too_many_media",
            413,
            f"the page has more inline media than the limit of {cap} per call",
            hint="split the page, or raise artifacts.limits.max_media_conversions_per_call in /admin/server-config",
        )

    def _existing_refs(self, plan: Plan) -> list[str]:
        if plan.kind == "markdown":
            found = asset_refs.draft_hashes(plan.text)
            if found is None:
                raise ArtifactError(
                    "document_not_convertible",
                    422,
                    "the page cannot be converted safely because its Markdown is nested too deeply",
                    extra={"construct": "deeply nested Markdown"},
                )
            return found
        return asset_refs.extract(plan.text, strict=False, limit=None)

    def _preflight(self, artifact_id: str, plan: Plan) -> None:
        hashes = plan.hashes
        if not hashes:
            return
        resulting = set(self._existing_refs(plan)) | set(hashes)
        if len(resulting) > asset_refs.MAX_MARKERS:
            raise ArtifactError(
                "too_many_media",
                413,
                f"the converted page would reference {len(resulting)} distinct assets, over the limit of "
                f"{asset_refs.MAX_MARKERS}",
                hint="split the page into pages",
            )
        repo = assets_repository()
        configured = asset_service.limits()
        usage = repo.usage(artifact_id)
        sizes: dict[str, int] = {}
        for _, payload in plan.primary:
            sizes[payload.sha256] = payload.size
        add_count = add_bytes = 0
        for sha in hashes:
            known = repo.get(artifact_id, sha)
            if known is None or known.get("state") != "ready":
                add_count += 1
                add_bytes += sizes[sha]
        if usage["count"] + add_count > configured["max_assets_per_artifact"]:
            raise ArtifactError(
                "asset_count_exceeded",
                413,
                f"the artifact already holds {usage['count']} of {configured['max_assets_per_artifact']} assets",
                hint="delete unused assets or raise artifacts.limits.max_assets_per_artifact in /admin/server-config",
            )
        if usage["bytes"] + add_bytes > configured["max_asset_bytes_per_artifact"]:
            raise ArtifactError(
                "asset_quota_exceeded",
                413,
                "the artifact's assets would pass the size limit",
                hint="delete unused assets or raise artifacts.limits.max_asset_bytes_per_artifact in /admin/server-config",
            )

    def _upload(self, actor: Any, artifact_id: str, plan: Plan) -> None:
        configured = asset_service.limits()
        authorize = self._authorizer(actor, artifact_id)
        actor_id = self.artifacts._actor_key(actor)
        first: dict[str, Span] = {}
        for span, payload in plan.primary:
            first.setdefault(payload.sha256, span)
        for sha, span in first.items():
            spool = asset_service.AssetSpool(configured["max_asset_bytes"])
            try:
                for chunk in iter_decoded(span.value):
                    spool.write(chunk)
                if spool.sha256 != sha:
                    raise ArtifactError("media_changed", 409, "an inline media payload changed while converting")
                asset_service.upload(
                    artifact_id=artifact_id,
                    actor_id=actor_id,
                    spool=spool,
                    filename=None,
                    authorize=authorize,
                    store=self.artifacts.store,
                )
            finally:
                spool.discard()

    def _convert_once(
        self, actor: Any, artifact_id: str, ref: Any, base_version: int, note: str | None, token: str
    ) -> dict:
        live, newest = self.editor._newest(artifact_id, ref)
        if live is None:
            raise NotFound("Page not found")
        if newest is not None and newest > live:
            raise ArtifactError(
                "publish_in_progress",
                409,
                "Another revision of this page is being published",
                hint="retry in a moment with the same idempotency_key",
            )
        if base_version < 1:
            raise InvalidContent("The base version does not exist")
        if base_version > live:
            raise BaseNotHead(
                f"base_version v{base_version} is ahead of the newest revision v{live}",
                hint="re-read the current head and convert against that version",
                extra={"head_version": live, "base_version": base_version},
            )
        self.artifacts._refuse_stale_base(int(base_version), int(live))
        row = self.editor._row(artifact_id, ref, live)
        kind, text, companion = self._load(artifact_id, row)
        plan = self._plan(kind, text, companion)
        if plan.occurrences == 0:
            repo = _repo()
            with repo.engine.begin() as conn:
                self._guard_receipt(conn, actor, artifact_id, ref, int(base_version))
                self._remember(
                    conn,
                    artifact_id,
                    ref,
                    token,
                    None,
                    {
                        "converted": 0,
                        "uploaded": 0,
                        "skipped": dict(plan.skipped),
                        "inline_bytes_removed": 0,
                    },
                )
            record = repo.get(ref.canonical_id, token)
            if record is None:
                raise StorageFailed("The conversion receipt was not recorded")
            return self._answer(artifact_id, ref, record, replayed=False)
        self._preflight(artifact_id, plan)
        self._upload(actor, artifact_id, plan)
        replacements = [(span.start, span.end, asset_refs.PREFIX + payload.sha256) for span, payload in plan.primary]
        new_text = splice(plan.text, replacements)
        new_companion = plan.companion
        if plan.companion is not None and plan.secondary:
            side = [(span.start, span.end, asset_refs.PREFIX + payload.sha256) for span, payload in plan.secondary]
            new_companion = splice(plan.companion, side)
        removed = len(plan.text.encode("utf-8")) - len(new_text.encode("utf-8"))
        if plan.companion is not None and new_companion is not None:
            removed += len(plan.companion.encode("utf-8")) - len(new_companion.encode("utf-8"))
        receipt = {
            "converted": plan.occurrences,
            "uploaded": len(plan.hashes),
            "skipped": dict(plan.skipped),
            "inline_bytes_removed": removed,
        }
        written = self._publish(
            actor, artifact_id, ref, row, int(live), plan.kind, new_text, new_companion, note, token, receipt
        )
        record = _repo().get(ref.canonical_id, token)
        if record is None or record["revision"] != int(written["number"]):
            raise StorageFailed("The conversion receipt was not recorded")
        return self._answer(artifact_id, ref, record, replayed=False)

    def _guard_receipt(self, conn: Any, actor: Any, artifact_id: str, ref: Any, base_version: int) -> None:
        from app.artifacts.knowledge import enabled
        from src import request_memo
        from src.artifacts.content_access import ArtifactContentAccess

        request_memo.clear()
        current = self.artifacts.repo.get_in(conn, artifact_id, for_update=True)
        if current is None or current.get("status") == "trashed" or not enabled():
            raise NotFound("Artifact not found")
        self.artifacts._refuse_if_finalized(current)
        ArtifactContentAccess(self.artifacts).require_edit(actor, current)
        if ref.is_home:
            statement = (
                "SELECT max(number) FROM artifact_versions WHERE artifact_id = :id AND state IN ('live', 'reserved')"
            )
            owner = artifact_id
        else:
            statement = (
                "SELECT max(number) FROM artifact_page_versions WHERE page_id = :id AND state IN ('live', 'reserved')"
            )
            owner = ref.canonical_id
        newest = conn.execute(sa.text(statement), {"id": owner}).scalar()
        if newest is not None:
            self.artifacts._refuse_stale_base(base_version, int(newest))

    @staticmethod
    def _remember(conn: Any, artifact_id: str, ref: Any, token: str, number: int | None, receipt: dict) -> None:
        from src.repositories.artifact_media_conversions_pg import ReceiptConflict

        try:
            _repo().store(conn, artifact_id, ref.canonical_id, token, number, **receipt)
        except ReceiptConflict as exc:
            raise ReceiptReplay(
                "Another request with this idempotency_key already recorded a result",
                hint="retry with the same idempotency_key",
            ) from exc

    def _publish(
        self,
        actor: Any,
        artifact_id: str,
        ref: Any,
        row: dict,
        live: int,
        kind: str,
        text: str,
        companion: str | None,
        note: str | None,
        token: str,
        receipt: dict,
    ) -> dict:
        def remember(conn: Any, published_id: str, number: int) -> None:
            self._remember(conn, published_id, ref, token, number, receipt)

        content: dict[str, Any] = {"markdown": text} if kind == "markdown" else {"html": text}
        if companion is not None:
            content["markdown_source"] = companion
        if ref.is_home:
            return self._publish_home(actor, artifact_id, row, live, content, note, token, remember)
        carried = row.get("summary")
        return self.pages.publish(
            actor=actor,
            artifact_id=artifact_id,
            page_id=ref.canonical_id,
            markdown=content.get("markdown"),
            html=content.get("html"),
            markdown_source=content.get("markdown_source"),
            base_version=live,
            title=None,
            note=note,
            publish_token=token,
            summary=carried,
            keywords=list(row.get("keywords") or []),
            summary_source=row.get("summary_source"),
            in_version_txn=remember,
        )

    def _publish_home(
        self,
        actor: Any,
        artifact_id: str,
        row: dict,
        live: int,
        content: dict,
        note: str | None,
        token: str,
        remember: Any,
    ) -> dict:
        from app.artifacts.knowledge import enabled
        from src.artifacts.content_access import ArtifactContentAccess
        from src.workflows.lifecycle import refuse_generic_publish

        refuse_generic_publish(artifact_id)

        def guard(conn: Any, published_id: str, number: int) -> None:
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None or current.get("status") == "trashed" or not enabled():
                raise NotFound("Artifact not found")
            self.artifacts._refuse_if_finalized(current)
            ArtifactContentAccess(self.artifacts).require_edit(actor, current)
            try:
                remember(conn, published_id, number)
            except ArtifactError:
                raise
            except Exception as exc:
                raise InvalidState(
                    "the conversion receipt could not be recorded; nothing was published",
                    hint="retry with the same idempotency_key",
                ) from exc

        kept = row.get("summary") if row.get("summary_source") == "author" else None
        return self.artifacts.submit_version(
            actor=actor,
            artifact_id=artifact_id,
            content=content,
            note=note,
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


def assets_repository() -> Any:
    from src.repositories import artifact_assets_repo

    return artifact_assets_repo()
