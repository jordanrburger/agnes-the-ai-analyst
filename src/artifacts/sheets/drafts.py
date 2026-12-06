from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any, cast

from sqlalchemy.engine import Connection
from sqlalchemy.exc import NoResultFound

from src.artifacts.errors import (
    ArtifactError,
    BaseNotHead,
    EngineVersionMismatch,
    Finalized,
    InvalidContent,
    InvalidState,
    KindMismatch,
    NoDraft,
    NotFound,
    PublishInProgress,
    SheetsDisabled,
    SheetStaleRevision,
)
from src.artifacts.sheets import engine
from src.artifacts.sheets.errors import SheetEngineBehind, SheetEngineBusy, SheetEngineUnavailable

log = logging.getLogger(__name__)

MAX_LOG_ROWS = 500
MAX_LOG_BYTES = 8 * 1024 * 1024
_MUTATION_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_SEED_ATTEMPTS = 3


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_sheets"))


def require_switch() -> None:
    if not switch_on():
        raise SheetsDisabled(
            "Sheets are turned off on this instance", hint="ask an admin to turn on features.artifact_sheets"
        )


def _limits() -> dict:
    from app.instance_config import artifacts_limits

    return artifacts_limits()


def publish_token(artifact_id: str, generation: int, revision: int) -> str:
    return f"sheet:{artifact_id}:{int(generation)}:{int(revision)}"


def _stale(draft: dict | None, message: str = "the Sheet draft changed since you read it") -> SheetStaleRevision:
    extra = {} if draft is None else {"revision": int(draft["revision"]), "generation": int(draft["generation"])}
    return SheetStaleRevision(message, hint="reload the Sheet draft and make the change again", extra=extra)


def _version_key(version: Any) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(version or "")))


def _same_engine(stored: Any) -> bool:
    return not engine.ENGINE_VERSION or stored == engine.ENGINE_VERSION


def _served_engine(stored: Any) -> str:
    return str(stored) if _same_engine(stored) else engine.ENGINE_VERSION


def _refuse_if_behind(draft: dict) -> None:
    if not _same_engine(draft["engine_version"]) and _version_key(draft["engine_version"]) > _version_key(
        engine.ENGINE_VERSION
    ):
        raise SheetEngineBehind(
            f"This Sheet was saved by engine {draft['engine_version']}; this server runs {engine.ENGINE_VERSION}. "
            "Try again in a moment."
        )


def _tabs(snapshot: Any) -> list[dict[str, Any]]:
    return [dict(tab) for tab in snapshot.tabs]


def _report(report: Any) -> dict:
    return {
        "dropped": list(report.dropped),
        "error_cells": list(report.error_cells),
        "error_cell_count": int(report.error_cell_count),
    }


class _Replayed(Exception):
    pass


def _published_revision(draft: dict) -> int | None:
    published = draft.get("published_revision")
    if published is None or draft.get("published_generation") is None:
        return None
    if int(draft["published_generation"]) != int(draft["generation"]):
        return None
    return int(published)


class SheetDrafts:
    def __init__(self, svc: Any, repo: Any) -> None:
        self.svc = svc
        self.repo = repo

    def _stamp(self, actor: Any) -> tuple[str | None, str | None]:
        return self.svc._user_id(actor, required=False), self.svc._agent_id(actor)

    @staticmethod
    def _check_sheet(artifact: dict | None) -> dict:
        if artifact is None:
            raise NotFound("no such artifact")
        if artifact.get("content_kind") != "sheet":
            raise KindMismatch("this artifact is a document, not a Sheet", hint="open it in the document editor")
        return artifact

    def editable(self, actor: Any, artifact_id: str) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self._check_sheet(self.svc.repo.get(artifact_id))
        ArtifactContentAccess(self.svc).require_edit(actor, artifact)
        return artifact

    def _writable(self, artifact: dict) -> bool:
        try:
            self.svc._refuse_if_trashed(artifact)
            self.svc._refuse_if_finalized(artifact)
        except ArtifactError:
            return False
        return True

    def _locked(self, conn: Connection, actor: Any, artifact_id: str, *, manage: bool = False) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self._check_sheet(self.svc.repo.get_in(conn, artifact_id, for_update=True))
        self.svc._refuse_if_trashed(artifact)
        self.svc._refuse_if_finalized(artifact)
        require_switch()
        ArtifactContentAccess(self.svc).require_edit(actor, artifact)
        if manage:
            self.svc._reauthorize(actor, artifact, "manage")
        return artifact

    def _commit(
        self, actor: Any, artifact_id: str, work: Callable[[Connection, dict], Any], *, manage: bool = False
    ) -> Any:
        with self.svc.repo.engine.begin() as conn:
            artifact = self._locked(conn, actor, artifact_id, manage=manage)
            return work(conn, artifact)

    def _seed(self, actor: Any, artifact_id: str) -> None:
        user_id, agent_id = self._stamp(actor)
        for _ in range(_SEED_ATTEMPTS):
            number = self.svc.latest_live_version_number(artifact_id)
            if number is None:
                raise NoDraft("this Sheet has no published version to start a draft from")
            snapshot = engine.rebuild_native(self.svc.read_workbook(artifact_id, number), _limits())

            def insert(conn: Connection, _artifact: dict, number: int = number, snapshot: Any = snapshot) -> bool:
                if self.svc.repo.newest_version_number(conn, artifact_id, states=("live",)) != number:
                    return False
                self.repo.insert_seed(
                    conn,
                    artifact_id,
                    workbook_xlsx=snapshot.xlsx,
                    workbook_native=snapshot.native,
                    engine_version=engine.ENGINE_VERSION,
                    base_version=number,
                    cell_count=snapshot.cell_count,
                    tabs=_tabs(snapshot),
                    user_id=user_id,
                    agent_id=agent_id,
                )
                return True

            if self._commit(actor, artifact_id, insert):
                return
        raise PublishInProgress("a version of this Sheet is being published", hint="try again in a moment")

    def _migrate(self, actor: Any, artifact_id: str, draft: dict) -> bool:
        snapshot = engine.rebuild_native(draft["workbook_xlsx"], _limits())
        user_id, agent_id = self._stamp(actor)

        def replace(conn: Connection, _artifact: dict) -> bool:
            row = self.repo.replace(
                conn,
                artifact_id,
                expected_revision=draft["revision"],
                generation=draft["generation"],
                user_id=user_id,
                agent_id=agent_id,
                workbook_xlsx=snapshot.xlsx,
                workbook_native=snapshot.native,
                engine_version=engine.ENGINE_VERSION,
                cell_count=snapshot.cell_count,
                tabs=_tabs(snapshot),
            )
            return row is not None

        return bool(self._commit(actor, artifact_id, replace))

    def _draft_for_read(self, actor: Any, artifact: dict, *, workbook: bool) -> dict:
        artifact_id = str(artifact["id"])
        draft = self.repo.get(artifact_id, workbook=workbook)
        if draft is None:
            if not switch_on():
                raise NoDraft("this Sheet has no draft", hint="ask an admin to turn on features.artifact_sheets")
            if not self._writable(artifact):
                raise NoDraft("this Sheet has no draft")
            self._seed(actor, artifact_id)
            draft = self.repo.get(artifact_id, workbook=workbook)
        if draft is None:
            raise NoDraft("this Sheet has no draft")
        return draft

    def _draft_for_write(self, actor: Any, artifact_id: str, *, migrate: bool) -> dict:
        draft = self.repo.get(artifact_id, workbook=True)
        if draft is None:
            self._seed(actor, artifact_id)
            draft = self.repo.get(artifact_id, workbook=True)
        for _ in range(_SEED_ATTEMPTS):
            if draft is None:
                raise NoDraft("this Sheet has no draft")
            _refuse_if_behind(draft)
            if not migrate or _same_engine(draft["engine_version"]):
                return draft
            self._migrate(actor, artifact_id, draft)
            draft = self.repo.get(artifact_id, workbook=True)
        raise _stale(draft)

    def _native(self, draft: dict) -> bytes:
        if _same_engine(draft["engine_version"]):
            return draft["workbook_native"]
        return engine.rebuild_native(draft["workbook_xlsx"], _limits()).native

    def summary(self, actor: Any, artifact_id: str) -> dict:
        artifact = self.editable(actor, artifact_id)
        draft = self._draft_for_read(actor, artifact, workbook=False)
        return {
            "revision": int(draft["revision"]),
            "generation": int(draft["generation"]),
            "base_version": int(draft["base_version"]),
            "engine_version": _served_engine(draft["engine_version"]),
            "tabs": list(draft.get("tabs") or []),
            "cell_count": int(draft["cell_count"]),
            "latest_version": self.svc.latest_live_version_number(artifact_id),
            "published_revision": _published_revision(draft),
        }

    def workbook(self, actor: Any, artifact_id: str, fmt: str) -> dict:
        if fmt not in ("native", "xlsx"):
            raise InvalidContent("format is native or xlsx")
        artifact = self.editable(actor, artifact_id)
        snapshot = self.repo.read_workbook(artifact_id, fmt)
        if snapshot is None:
            self._draft_for_read(actor, artifact, workbook=False)
            snapshot = self.repo.read_workbook(artifact_id, fmt)
        if snapshot is None:
            raise NoDraft("this Sheet has no draft")
        if _same_engine(snapshot["engine_version"]):
            return snapshot
        if fmt == "xlsx" and _version_key(snapshot["engine_version"]) > _version_key(engine.ENGINE_VERSION):
            return snapshot
        try:
            return self._forward_workbook(actor, artifact, snapshot, fmt)
        except (SheetEngineBusy, SheetEngineUnavailable):
            if fmt == "xlsx":
                return snapshot
            raise

    def _forward_workbook(self, actor: Any, artifact: dict, snapshot: dict, fmt: str) -> dict:
        artifact_id = str(artifact["id"])
        if self._move_forward(actor, artifact, snapshot):
            snapshot = self.repo.read_workbook(artifact_id, fmt) or snapshot
            if _same_engine(snapshot["engine_version"]):
                return snapshot
        draft = self.repo.get(artifact_id, workbook=True)
        if draft is None:
            raise NoDraft("this Sheet has no draft")
        return {
            "revision": draft["revision"],
            "generation": draft["generation"],
            "engine_version": engine.ENGINE_VERSION,
            "workbook": self._native(draft) if fmt == "native" else self._xlsx(draft),
        }

    def _xlsx(self, draft: dict) -> bytes:
        if _same_engine(draft["engine_version"]):
            return draft["workbook_xlsx"]
        return engine.rebuild_native(draft["workbook_xlsx"], _limits()).xlsx

    def _move_forward(self, actor: Any, artifact: dict, snapshot: dict) -> bool:
        if not switch_on() or not self._writable(artifact):
            return False
        if _version_key(snapshot["engine_version"]) >= _version_key(engine.ENGINE_VERSION):
            return False
        draft = self.repo.get(str(artifact["id"]), workbook=True)
        if draft is None or draft["engine_version"] != snapshot["engine_version"]:
            return False
        try:
            return self._migrate(actor, str(artifact["id"]), draft)
        except (SheetsDisabled, Finalized, InvalidState):
            self.editable(actor, str(artifact["id"]))
            return False

    def read_range(self, actor: Any, artifact_id: str, sheet: str | int, range_a1: str) -> dict:
        artifact = self.editable(actor, artifact_id)
        draft = self._draft_for_read(actor, artifact, workbook=True)
        result = engine.read_range(self._native(draft), sheet, range_a1, _limits())
        return {
            "sheet": result.sheet,
            "range": result.range,
            "rows": result.rows,
            "revision": int(draft["revision"]),
            "generation": int(draft["generation"]),
        }

    def changes(self, actor: Any, artifact_id: str, *, since: int, generation: int) -> dict:
        self.editable(actor, artifact_id)
        rows = self.repo.changes_since(artifact_id, since)
        if not rows:
            raise NoDraft("this Sheet has no draft")
        head = rows[0]
        to_revision, current_generation = int(head["draft_revision"]), int(head["draft_generation"])
        logged = [r for r in rows if r.get("revision") is not None]
        contiguous = [int(r["revision"]) for r in logged] == list(range(since + 1, to_revision + 1))
        foreign = not _same_engine(head["engine_version"])
        reload = (
            current_generation != int(generation) or since > to_revision or not contiguous or (foreign and bool(logged))
        )
        return {
            "from_revision": int(since),
            "to_revision": to_revision,
            "generation": current_generation,
            "engine_version": _served_engine(head["engine_version"]),
            "reload": reload,
            "diffs": [] if reload else [r["diff"] for r in logged],
        }

    @staticmethod
    def _receipt(prior: dict) -> dict:
        return {
            "revision": int(prior["revision"]),
            "generation": int(prior["generation"]),
            "changed": [],
            "changed_truncated": False,
            "replayed": True,
        }

    def _replay(self, artifact_id: str, mutation_id: str) -> dict | None:
        prior = self.repo.receipt(artifact_id, mutation_id)
        return None if prior is None else self._receipt(prior)

    def apply(
        self,
        actor: Any,
        artifact_id: str,
        *,
        base_revision: int,
        generation: int,
        mutation_id: str,
        cells: list[dict] | None = None,
        diffs: bytes | None = None,
        engine_version: str | None = None,
    ) -> dict:
        require_switch()
        if (cells is None) == (diffs is None):
            raise InvalidContent("send exactly one of cells or diffs")
        if not isinstance(mutation_id, str) or not _MUTATION_ID.match(mutation_id):
            raise InvalidContent("mutation_id is 1 to 128 letters, digits or _ . : -")
        self.editable(actor, artifact_id)
        replay = self._replay(artifact_id, mutation_id)
        if replay is not None:
            return replay
        try:
            draft = self._draft_for_write(actor, artifact_id, migrate=True)
            if diffs is not None and engine_version != draft["engine_version"]:
                raise EngineVersionMismatch(
                    f"the change was made with engine {engine_version or 'unknown'}, "
                    f"the draft uses {draft['engine_version']}",
                    hint="reload the Sheet editor",
                    extra={"engine_version": draft["engine_version"]},
                )
            if int(draft["revision"]) != int(base_revision) or int(draft["generation"]) != int(generation):
                raise _stale(draft)
        except (SheetStaleRevision, EngineVersionMismatch):
            replay = self._replay(artifact_id, mutation_id)
            if replay is not None:
                return replay
            raise
        limits = _limits()
        if cells is not None:
            result = engine.apply_cells(draft["workbook_native"], cast(list[engine.CellInput], cells), limits)
        else:
            result = engine.apply_diffs(draft["workbook_native"], diffs or b"", limits)
        user_id, agent_id = self._stamp(actor)

        def store(conn: Connection, _artifact: dict) -> dict:
            prior = self.repo.find_change(conn, artifact_id, mutation_id)
            if prior is not None:
                return self._receipt(prior)
            revision = self.repo.advance(
                conn,
                artifact_id,
                expected_revision=base_revision,
                generation=generation,
                workbook_xlsx=result.xlsx,
                workbook_native=result.native,
                cell_count=result.cell_count,
                tabs=_tabs(result),
                user_id=user_id,
                agent_id=agent_id,
            )
            if revision is None:
                raise _stale(self.repo.get_in(conn, artifact_id))
            if not self.repo.insert_change(
                conn,
                artifact_id,
                revision=revision,
                generation=generation,
                mutation_id=mutation_id,
                diff=result.diff,
                user_id=user_id,
                agent_id=agent_id,
            ):
                raise _Replayed()
            self.repo.trim_changes(conn, artifact_id, max_rows=MAX_LOG_ROWS, max_bytes=MAX_LOG_BYTES)
            return {
                "revision": revision,
                "generation": int(generation),
                "changed": list(result.changed),
                "changed_truncated": bool(result.changed_truncated),
                "replayed": False,
            }

        try:
            return self._commit(actor, artifact_id, store)
        except _Replayed:
            replay = self._replay(artifact_id, mutation_id)
            if replay is None:
                raise _stale(self.repo.get(artifact_id)) from None
            return replay

    @staticmethod
    def _check_expected(draft: dict, expected_revision: int, generation: int) -> None:
        if int(draft["revision"]) != int(expected_revision) or int(draft["generation"]) != int(generation):
            raise _stale(draft)

    def _replace(
        self,
        actor: Any,
        artifact_id: str,
        expected_revision: int,
        generation: int,
        *,
        manage: bool = False,
        base_latest: bool = False,
        **values: Any,
    ) -> dict:
        user_id, agent_id = self._stamp(actor)

        def replace(conn: Connection, _artifact: dict) -> dict:
            base = self.svc.repo.newest_version_number(conn, artifact_id, states=("live",)) if base_latest else None
            if base_latest and base is None:
                raise NotFound("this Sheet has no published version")
            row = self.repo.replace(
                conn,
                artifact_id,
                expected_revision=expected_revision,
                generation=generation,
                user_id=user_id,
                agent_id=agent_id,
                base_version=base,
                **values,
            )
            if row is None:
                raise _stale(self.repo.get_in(conn, artifact_id))
            return {
                "revision": int(row["revision"]),
                "generation": int(row["generation"]),
                "base_version": int(row["base_version"]),
            }

        return self._commit(actor, artifact_id, replace, manage=manage)

    def import_replace(
        self, actor: Any, artifact_id: str, xlsx: bytes, *, expected_revision: int, generation: int
    ) -> dict:
        require_switch()
        self.editable(actor, artifact_id)
        self._check_expected(self._draft_for_write(actor, artifact_id, migrate=False), expected_revision, generation)
        snapshot, report = engine.import_xlsx(xlsx, _limits())
        out = self._replace(
            actor,
            artifact_id,
            expected_revision,
            generation,
            workbook_xlsx=snapshot.xlsx,
            workbook_native=snapshot.native,
            engine_version=engine.ENGINE_VERSION,
            cell_count=snapshot.cell_count,
            tabs=_tabs(snapshot),
        )
        return {**out, "import_report": _report(report)}

    def reset(self, actor: Any, artifact_id: str, *, to_version: int, expected_revision: int, generation: int) -> dict:
        require_switch()
        artifact = self.editable(actor, artifact_id)
        self.svc._reauthorize(actor, artifact, "manage")
        self._check_expected(self._draft_for_write(actor, artifact_id, migrate=False), expected_revision, generation)
        snapshot = engine.rebuild_native(self.svc.read_workbook(artifact_id, int(to_version)), _limits())
        return self._replace(
            actor,
            artifact_id,
            expected_revision,
            generation,
            manage=True,
            base_latest=True,
            workbook_xlsx=snapshot.xlsx,
            workbook_native=snapshot.native,
            engine_version=engine.ENGINE_VERSION,
            cell_count=snapshot.cell_count,
            tabs=_tabs(snapshot),
        )

    def rebase(self, actor: Any, artifact_id: str, *, expected_revision: int, generation: int) -> dict:
        require_switch()
        self.editable(actor, artifact_id)
        self._check_expected(self._draft_for_write(actor, artifact_id, migrate=False), expected_revision, generation)
        return self._replace(actor, artifact_id, expected_revision, generation, base_latest=True)

    def _published(self, artifact_id: str, version: dict) -> dict:
        from app.instance_config import artifacts_config
        from src.artifacts.service import reader_urls_for

        artifact = self.svc.repo.get(artifact_id) or {}
        number = int(version["number"])
        return {
            "version": number,
            "reader_visible": artifact.get("head_version") == number,
            "url": (reader_urls_for(artifact, artifacts_config()) if artifact else {}).get("url"),
        }

    def _prior_publish(self, artifact_id: str, token: str) -> dict | None:
        prior = self.svc.repo.find_version_by_publish_token(token)
        if prior is None or prior.get("artifact_id") != artifact_id:
            return None
        if prior["state"] != "live":
            raise PublishInProgress("this revision of the Sheet is being published", hint="retry in a few seconds")
        return self._published(artifact_id, prior)

    @staticmethod
    def _newer_than_base(state: dict, draft: dict, exc: BaseNotHead) -> ArtifactError:
        reserved, latest = state["newest_reserved"], state["latest_live"]
        if reserved is not None and (latest is None or reserved > latest):
            return PublishInProgress("someone is publishing this Sheet right now", hint="try again in a moment")
        return BaseNotHead(
            f"the Sheet draft is based on v{draft['base_version']}, but v{latest} was published meanwhile",
            hint="rebase the draft on the latest version, then publish",
            extra={**exc.extra, "latest_version": latest, "base_version": int(draft["base_version"])},
        )

    @staticmethod
    def _advanced_base(state: dict, base: int, expected_revision: int, generation: int) -> int | None:
        latest = state["latest_live"]
        if latest is None or latest <= base:
            return None
        if int(state["generation"]) != int(generation) or int(state["base_version"]) != latest:
            return None
        published = state.get("published_revision")
        if published is not None and int(published) > int(expected_revision):
            raise _stale(state, "a newer revision of this Sheet was published meanwhile")
        return int(latest)

    def _base_gone(self, artifact_id: str, base: int) -> ArtifactError | None:
        if self.svc.repo.get(artifact_id) is None:
            return None
        version = self.svc.repo.get_version(artifact_id, base)
        if version is not None and version.get("state") == "live":
            return None
        latest = self.svc.latest_live_version_number(artifact_id)
        return BaseNotHead(
            f"the Sheet draft is based on v{base}, which is no longer published",
            hint="rebase the draft on the latest version, then publish",
            extra={"latest_version": latest, "base_version": int(base)},
        )

    def publish(self, actor: Any, artifact_id: str, *, expected_revision: int, generation: int) -> dict:
        require_switch()
        artifact = self.editable(actor, artifact_id)
        token = publish_token(artifact_id, generation, expected_revision)
        prior = self._prior_publish(artifact_id, token)
        if prior is not None:
            return prior
        draft = self._draft_for_write(actor, artifact_id, migrate=False)
        self._check_expected(draft, expected_revision, generation)
        rendered = engine.render(self._native(draft), artifact.get("title") or "", _limits())

        def record(conn: Connection, published_id: str, number: int) -> None:
            self._locked(conn, actor, published_id)
            current = self.repo.get_in(conn, published_id, for_update=True)
            if current is None or int(current["generation"]) != int(generation):
                raise _stale(current, "the Sheet draft was reset, replaced or rebased while it was being published")
            self.repo.record_publish(
                conn, published_id, generation=generation, revision=expected_revision, version=number
            )

        base = int(draft["base_version"])
        for attempt in range(2):
            try:
                written = self.svc.submit_version(
                    actor=actor,
                    artifact_id=artifact_id,
                    content={"sheet": {"workbook": rendered.xlsx, "html": rendered.html}},
                    note=None,
                    base_version=base,
                    title=None,
                    design_system_ref=None,
                    require_head=True,
                    publish_token=token,
                    in_version_txn=record,
                )
            except BaseNotHead as exc:
                prior = self._prior_publish(artifact_id, token)
                if prior is not None:
                    return prior
                if attempt:
                    raise PublishInProgress(
                        "another version of this Sheet was published at the same time", hint="try again in a moment"
                    ) from None
                state = self.repo.publish_state(artifact_id)
                if state is None:
                    raise NoDraft("this Sheet has no draft") from None
                advanced = self._advanced_base(state, base, expected_revision, generation)
                if advanced is None:
                    raise self._newer_than_base(state, draft, exc) from None
                base = advanced
                continue
            except NoResultFound:
                if self.svc.repo.get(artifact_id) is not None:
                    raise
                raise NotFound("no such artifact") from None
            except NotFound:
                prior = self._prior_publish(artifact_id, token)
                if prior is not None:
                    return prior
                gone = self._base_gone(artifact_id, base)
                if gone is not None:
                    raise gone from None
                raise
            except ArtifactError:
                prior = self._prior_publish(artifact_id, token)
                if prior is not None:
                    return prior
                raise
            return self._published(artifact_id, written)
        raise PublishInProgress("someone is publishing this Sheet right now", hint="try again in a moment")

    def create(
        self,
        actor: Any,
        *,
        title: str,
        xlsx: bytes | None,
        on_create: Callable[[Connection, str, int], None] | None = None,
    ) -> dict:
        from app.instance_config import artifacts_config

        require_switch()
        limits = _limits()
        report: dict[str, Any] | None = None
        if xlsx is None:
            snapshot = engine.new_workbook(limits)
        else:
            snapshot, imported = engine.import_xlsx(xlsx, limits)
            report = _report(imported)
        rendered = engine.render(snapshot.native, title, limits)
        user_id, agent_id = self._stamp(actor)
        created: dict[str, str] = {}

        def seed(conn: Connection, artifact_id: str, number: int) -> None:
            created["id"] = artifact_id
            self._locked(conn, actor, artifact_id)
            self.repo.insert_seed(
                conn,
                artifact_id,
                workbook_xlsx=snapshot.xlsx,
                workbook_native=snapshot.native,
                engine_version=engine.ENGINE_VERSION,
                base_version=number,
                cell_count=snapshot.cell_count,
                tabs=_tabs(snapshot),
                user_id=user_id,
                agent_id=agent_id,
            )
            if on_create is not None:
                on_create(conn, artifact_id, number)

        try:
            artifact = self.svc.create(
                actor=actor,
                title=title,
                content={"sheet": {"workbook": rendered.xlsx, "html": rendered.html}},
                visibility="instance",
                instance_audience="shared",
                reader_menu=artifacts_config()["reader_menu_default"],
                password=None,
                design_system_ref=None,
                content_kind="sheet",
                in_version_txn=seed,
            )
        except Exception:
            if "id" in created:
                self._discard_unpublished(created["id"])
            raise
        return {"artifact": artifact, "import_report": report}

    def _discard_unpublished(self, artifact_id: str) -> None:
        try:
            with self.svc.repo.engine.begin() as conn:
                if self.svc.repo.get_in(conn, artifact_id, for_update=True) is None:
                    return
                if self.svc.repo.newest_version_number(conn, artifact_id, states=("live",)) is not None:
                    return
                keys = self.svc.repo.delete_in(conn, artifact_id)
                self.svc.repo.enqueue_blob_deletions(conn, artifact_id, [k for k in keys if k])
        except Exception:
            log.exception("sheets: could not remove the unpublished Sheet %s; trash it by hand", artifact_id)


def sheet_drafts() -> SheetDrafts:
    from src.artifacts.service import service
    from src.repositories import artifact_sheet_drafts_repo

    return SheetDrafts(service(), artifact_sheet_drafts_repo())


__all__ = ["SheetDrafts", "publish_token", "require_switch", "sheet_drafts", "switch_on"]
