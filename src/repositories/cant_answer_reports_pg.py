from __future__ import annotations

import builtins
import hashlib
import json
import re
import secrets
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.context import stamp_value
from src.brain_testing.visibility import visible_sql, with_run
from src.repositories.improvement_proposals_pg import (
    OPEN_STATUSES,
    STATUS_APPLIED,
    STATUS_MERGED,
    STATUS_REJECTED,
    TARGET_KIND_DATA_REQUEST,
)
from src.repositories.session_taxonomy_pg import not_private_sql

DESTINATION_DATA_REQUEST = "data_request"
DESTINATION_SEMANTIC_FEEDBACK = "semantic_feedback"
USER_HINT = "user_hint"
SESSION_ANALYSIS_SURFACE = "session_analysis"
SESSION_ANALYSIS_OPENER = "system:session-analysis"
CHAT_SESSION = "chat"
PERSON_FILED = f"r.surface <> '{SESSION_ANALYSIS_SURFACE}'"
IN_PROGRESS = "in_progress"
RESOLUTIONS = {"added": STATUS_APPLIED, "duplicate": STATUS_MERGED, "declined": STATUS_REJECTED}
STATES = {STATUS_APPLIED: "added", STATUS_MERGED: "duplicate", STATUS_REJECTED: "declined"}
OPEN_SQL = "(" + ", ".join(f"'{status}'" for status in OPEN_STATUSES) + ")"
OPEN_DATA_REQUEST = f"target_kind = '{TARGET_KIND_DATA_REQUEST}' AND status IN {OPEN_SQL}"
_NON_WORD = re.compile(r"[^\w\s]")
_FILE_RETRIES = 3
_RUN_LOCK = "session-data-requests"
ANALYST_SOURCE = "analyst"
REMOVED_REQUEST_NAME = "Removed with a private conversation"
_REPORT_FIELDS = (
    "id",
    "user_id",
    "agent_id",
    "credential",
    "surface",
    "session_kind",
    "session_id",
    "missing",
    "question",
    "question_key",
    "what",
    "request_key",
    "detail",
    "table_ids",
    "connector",
    "sources",
    "destination_kind",
    "destination_id",
)
_REQUEST_SELECT = f"""
SELECT p.id, p.subject, p.status, p.payload, p.support_distinct_users AS people, p.created_at, p.updated_at,
       p.decided_by, p.decided_at, p.decision_note,
       (SELECT count(*) FROM cant_answer_reports r
         WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = p.id) AS reports,
       (SELECT count(DISTINCT r.user_id) FROM cant_answer_reports r
         WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = p.id
           AND {PERSON_FILED}) AS asked,
       (SELECT count(*) FROM cant_answer_reports r
         WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = p.id
           AND r.surface = '{SESSION_ANALYSIS_SURFACE}') AS found
  FROM improvement_proposals p
 WHERE {visible_sql('p')} AND p.target_kind = '{TARGET_KIND_DATA_REQUEST}'
"""


class RateLimited(Exception):
    def __init__(self, scope: str) -> None:
        super().__init__(scope)
        self.scope = scope


class ResolutionRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def normalise_key(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", str(text or "").lower()).split())


def key_digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _conversation_lock(chat: bool, session_id: str) -> str:
    return f"cant_answer_conversation:{'chat' if chat else 'laptop'}:{session_id}"


def _report_id() -> str:
    return "car_" + secrets.token_hex(8)


def _request_id() -> str:
    return "prop_" + secrets.token_hex(8)


def _state(status: str, in_progress_at: Any = None) -> str:
    if status in OPEN_STATUSES:
        return IN_PROGRESS if in_progress_at else "open"
    return STATES.get(status, status)


def source_hints_of(sources: Any) -> builtins.list[dict[str, str]]:
    hints = []
    for source in sources or []:
        if isinstance(source, dict) and source.get("kind") == USER_HINT:
            hints.append({key: str(source.get(key) or "") for key in ("system", "location", "report", "quote")})
    return hints


def _request_view(row: Any) -> dict[str, Any]:
    payload = dict(row["payload"] or {})
    return {
        "id": row["id"],
        "what": row["subject"],
        "state": _state(row["status"], payload.get("in_progress_at")),
        "people": int(row["people"] or 0),
        "reports": int(row["reports"] or 0),
        "asked": int(row["asked"] or 0),
        "found": int(row["found"] or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_by": row["decided_by"],
        "resolved_at": row["decided_at"],
        "resolution_note": row["decision_note"],
        "merged_into": payload.get("merged_into"),
        "added_table_ids": list(payload.get("added_table_ids") or []),
        "in_progress_at": payload.get("in_progress_at"),
        "in_progress_by": payload.get("in_progress_by"),
    }


class CantAnswerReportsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _insert_report(self, conn: Connection, report: dict[str, Any]) -> dict[str, Any]:
        values = {field: report.get(field) for field in _REPORT_FIELDS}
        values["id"] = values["id"] or _report_id()
        values["detail"] = values["detail"] or ""
        values["table_ids"] = json.dumps(list(values["table_ids"] or []))
        values["sources"] = json.dumps(list(values["sources"] or []))
        columns = ", ".join(_REPORT_FIELDS)
        params = ", ".join(
            f"CAST(:{field} AS jsonb)" if field in ("table_ids", "sources") else f":{field}" for field in _REPORT_FIELDS
        )
        row = (
            conn.execute(
                sa.text(f"INSERT INTO cant_answer_reports ({columns}) VALUES ({params}) RETURNING *"),
                values,
            )
            .mappings()
            .one()
        )
        return dict(row)

    @staticmethod
    def _refresh_people(conn: Connection, request_id: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE improvement_proposals SET support_distinct_users = ("
                "SELECT count(DISTINCT r.user_id) FROM cant_answer_reports r "
                f"WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = :id), "
                "updated_at = now() WHERE id = :id"
            ),
            {"id": request_id},
        )

    def _open_request(self, conn: Connection, report: dict[str, Any]) -> tuple[str | None, bool]:
        key = report["request_key"]
        created = conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals "
                "(id, target_kind, action, status, subject, payload, created_by, created_at, updated_at, test_run_id) "
                f"VALUES (:id, '{TARGET_KIND_DATA_REQUEST}', 'request', 'unverified', :subject, "
                "CAST(:payload AS jsonb), :created_by, now(), now(), :test_run_id) "
                f"ON CONFLICT ((payload ->> 'request_key')) WHERE {OPEN_DATA_REQUEST} DO NOTHING RETURNING id"
            ),
            {
                "id": _request_id(),
                "subject": report["what"],
                "payload": json.dumps(
                    {
                        "request_key": key,
                        **({"opened_from": report["opened_from"]} if report.get("opened_from") else {}),
                    }
                ),
                "created_by": report.get("opened_by") or report["user_id"],
                "test_run_id": stamp_value(),
            },
        ).scalar()
        if created:
            return created, True
        joined = conn.execute(
            sa.text(
                f"SELECT id FROM improvement_proposals p WHERE {visible_sql('p')} "
                f"AND payload ->> 'request_key' = :key AND {OPEN_DATA_REQUEST} FOR UPDATE"
            ),
            with_run({"key": key}),
        ).scalar()
        return joined, False

    @staticmethod
    def _semantic_report(conn: Connection, report: dict[str, Any], comment: str, created_by: str) -> str:
        feedback_id = f"sfb_{secrets.token_hex(8)}"
        conn.execute(
            sa.text(
                "INSERT INTO semantic_feedback (id, question, comment, status, created_by, created_at) "
                "VALUES (:id, :question, :comment, 'open', :created_by, current_timestamp)"
            ),
            {"id": feedback_id, "question": report["question"], "comment": comment, "created_by": created_by},
        )
        return feedback_id

    def file(
        self,
        report: dict[str, Any],
        *,
        since: datetime,
        per_hour: int,
        per_session: int,
        definition_comment: str = "",
        created_by: str = "",
    ) -> dict[str, Any]:
        user_id = report["user_id"]
        session_id = report.get("session_id")
        for _ in range(_FILE_RETRIES):
            with self._engine.begin() as conn:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"cant_answer:{user_id}"})
                if session_id:
                    earlier = (
                        conn.execute(
                            sa.text(
                                "SELECT * FROM cant_answer_reports r WHERE r.user_id = :u AND r.session_id = :s "
                                f"AND r.question_key = :k AND {PERSON_FILED} ORDER BY r.created_at, r.id LIMIT 1"
                            ),
                            {"u": user_id, "s": session_id, "k": report["question_key"]},
                        )
                        .mappings()
                        .first()
                    )
                    if earlier is not None:
                        return dict(earlier)
                hourly = conn.execute(
                    sa.text(
                        "SELECT count(*) FROM cant_answer_reports r "
                        f"WHERE r.user_id = :u AND r.created_at >= :since AND {PERSON_FILED}"
                    ),
                    {"u": user_id, "since": since},
                ).scalar_one()
                if hourly >= per_hour:
                    raise RateLimited("hour")
                if session_id:
                    in_session = conn.execute(
                        sa.text(
                            "SELECT count(*) FROM cant_answer_reports r "
                            f"WHERE r.user_id = :u AND r.session_id = :s AND {PERSON_FILED}"
                        ),
                        {"u": user_id, "s": session_id},
                    ).scalar_one()
                    if in_session >= per_session:
                        raise RateLimited("session")
                if report["missing"] == "data":
                    request_id, _opened = self._open_request(conn, report)
                    if request_id is None:
                        continue
                    row = self._insert_report(
                        conn, {**report, "destination_kind": DESTINATION_DATA_REQUEST, "destination_id": request_id}
                    )
                    self._refresh_people(conn, request_id)
                    return row
                feedback_id = self._semantic_report(conn, report, definition_comment, created_by or user_id)
                return self._insert_report(
                    conn,
                    {**report, "destination_kind": DESTINATION_SEMANTIC_FEEDBACK, "destination_id": feedback_id},
                )
        raise RuntimeError("Can't-Answer Report filing did not settle")

    @contextmanager
    def exclusive_session_analysis_run(self) -> Iterator[bool]:
        conn = self._engine.connect()
        try:
            acquired = bool(
                conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": _RUN_LOCK}).scalar()
            )
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": _RUN_LOCK})
                    conn.commit()
        finally:
            conn.close()

    def delete_found_for_threads(self, keys: Sequence[tuple[str, str]]) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        deleted = 0
        with self._engine.begin() as conn:
            for source, thread_id in wanted:
                deleted += self._delete_found(conn, source == CHAT_SESSION, thread_id)
        return deleted

    def _delete_found(self, conn: Connection, chat: bool, thread_id: str) -> int:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _conversation_lock(chat, thread_id)})
        same_corpus = "session_kind = :chat" if chat else "session_kind <> :chat"
        params = {"s": thread_id, "chat": CHAT_SESSION}
        locked: set[str] = set()
        report_ids: builtins.list[str] = []
        while True:
            found = conn.execute(
                sa.text(
                    "SELECT id, destination_kind, destination_id FROM cant_answer_reports "
                    f"WHERE surface = '{SESSION_ANALYSIS_SURFACE}' AND session_id = :s AND {same_corpus}"
                ),
                params,
            ).all()
            report_ids = [row[0] for row in found]
            if not report_ids:
                return 0
            requests = {row[2] for row in found if row[1] == DESTINATION_DATA_REQUEST and row[2]}
            requests.update(
                conn.execute(
                    sa.text(
                        f"SELECT id FROM improvement_proposals p WHERE {visible_sql('p')} "
                        f"AND target_kind = '{TARGET_KIND_DATA_REQUEST}' "
                        "AND payload ->> 'opened_from' IN :ids"
                    ).bindparams(sa.bindparam("ids", expanding=True)),
                    with_run({"ids": report_ids}),
                ).scalars()
            )
            unlocked = sorted(requests - locked)
            if not unlocked:
                break
            for request_id in unlocked:
                self._request_row(conn, request_id, lock=True)
            locked.update(unlocked)
        conn.execute(
            sa.text("DELETE FROM cant_answer_reports WHERE id IN :ids").bindparams(sa.bindparam("ids", expanding=True)),
            {"ids": report_ids},
        )
        for request_id in sorted(locked):
            self._settle_found_request(conn, request_id, set(report_ids))
        return len(report_ids)

    def _settle_found_request(self, conn: Connection, request_id: str, purged: set[str]) -> None:
        row = self._request_row(conn, request_id)
        if row is None:
            return
        payload = dict(row["payload"] or {})
        opener = payload.get("opened_from")
        opener_gone = (
            conn.execute(
                sa.text(
                    f"SELECT created_by = :opener FROM improvement_proposals p WHERE {visible_sql('p')} AND id = :id"
                ),
                with_run({"opener": SESSION_ANALYSIS_OPENER, "id": request_id}),
            ).scalar()
            and conn.execute(sa.text("SELECT 1 FROM cant_answer_reports WHERE id = :id"), {"id": opener}).first()
            is None
        )
        if opener in purged or opener_gone:
            remaining = conn.execute(
                sa.text(
                    "SELECT id, what, surface FROM cant_answer_reports "
                    f"WHERE destination_kind = '{DESTINATION_DATA_REQUEST}' AND destination_id = :id "
                    "ORDER BY created_at, id LIMIT 1"
                ),
                {"id": request_id},
            ).first()
            if remaining is None and row["status"] in OPEN_STATUSES:
                conn.execute(sa.text("DELETE FROM improvement_proposals WHERE id = :id"), {"id": request_id})
                return
            if remaining is None:
                key = str(payload.pop("request_key", "") or "")
                payload.pop("opened_from", None)
                payload["request_key_digest"] = key_digest(key)
                subject = REMOVED_REQUEST_NAME
            else:
                payload.pop("opened_from", None)
                if remaining[2] == SESSION_ANALYSIS_SURFACE:
                    payload["opened_from"] = remaining[0]
                subject = remaining[1]
            conn.execute(
                sa.text(
                    "UPDATE improvement_proposals SET subject = :subject, payload = CAST(:payload AS jsonb), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"subject": subject, "payload": json.dumps(payload), "id": request_id},
            )
        self._refresh_people(conn, request_id)

    def file_found(
        self,
        report: dict[str, Any],
        *,
        ended_at: datetime | None,
        day_since: datetime,
        per_day: int,
        user_since: datetime,
        per_user: int,
    ) -> tuple[str, dict[str, Any] | None]:
        user_id = report["user_id"]
        session_id = report["session_id"]
        chat = report["session_kind"] == CHAT_SESSION
        same_corpus = "r.session_kind = :chat" if chat else "r.session_kind <> :chat"
        for _ in range(_FILE_RETRIES):
            with self._engine.begin() as conn:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"cant_answer:{user_id}"})
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _conversation_lock(chat, session_id)}
                )
                visible = conn.execute(
                    sa.text(
                        f"SELECT 1 FROM session_facets f WHERE {visible_sql('f')} AND f.source = :source "
                        f"AND f.thread_id = :s AND {not_private_sql('f')} LIMIT 1"
                    ),
                    with_run({"source": CHAT_SESSION if chat else ANALYST_SOURCE, "s": session_id}),
                ).first()
                if visible is None:
                    return "private", None
                reported = conn.execute(
                    sa.text(f"SELECT 1 FROM cant_answer_reports r WHERE r.session_id = :s AND {same_corpus} LIMIT 1"),
                    {"s": session_id, "chat": CHAT_SESSION},
                ).first()
                if reported is not None:
                    return "already_reported", None
                found_today = conn.execute(
                    sa.text(
                        "SELECT count(*) FROM cant_answer_reports r "
                        f"WHERE r.surface = '{SESSION_ANALYSIS_SURFACE}' AND r.created_at >= :since"
                    ),
                    {"since": day_since},
                ).scalar_one()
                if found_today >= per_day:
                    return "over_instance_cap", None
                found_for_user = conn.execute(
                    sa.text(
                        "SELECT count(*) FROM cant_answer_reports r "
                        f"WHERE r.surface = '{SESSION_ANALYSIS_SURFACE}' AND r.user_id = :u AND r.created_at >= :since"
                    ),
                    {"u": user_id, "since": user_since},
                ).scalar_one()
                if found_for_user >= per_user:
                    return "over_user_cap", None
                decided_since = (
                    ended_at is not None
                    and conn.execute(
                        sa.text(
                            f"SELECT 1 FROM improvement_proposals p WHERE {visible_sql('p')} "
                            f"AND target_kind = '{TARGET_KIND_DATA_REQUEST}' AND status NOT IN {OPEN_SQL} "
                            "AND (payload ->> 'request_key' = :key OR payload ->> 'request_key_digest' = :digest) "
                            "AND decided_at >= :ended LIMIT 1"
                        ),
                        with_run(
                            {
                                "key": report["request_key"],
                                "digest": key_digest(report["request_key"]),
                                "ended": ended_at,
                            }
                        ),
                    ).first()
                )
                if decided_since:
                    return "decided_since", None
                report_id = _report_id()
                request_id, opened = self._open_request(
                    conn, {**report, "opened_by": SESSION_ANALYSIS_OPENER, "opened_from": report_id}
                )
                if request_id is None:
                    continue
                row = self._insert_report(
                    conn,
                    {
                        **report,
                        "id": report_id,
                        "surface": SESSION_ANALYSIS_SURFACE,
                        "destination_kind": DESTINATION_DATA_REQUEST,
                        "destination_id": request_id,
                    },
                )
                self._refresh_people(conn, request_id)
                return ("opened" if opened else "joined"), row
        raise RuntimeError("Session-analysis Data Request filing did not settle")

    def list_requests(
        self, *, state: str, limit: int, offset: int, q: str = ""
    ) -> tuple[builtins.list[dict[str, Any]], bool]:
        clause = {
            "open": f" AND p.status IN {OPEN_SQL}",
            "closed": f" AND p.status NOT IN {OPEN_SQL}",
            "all": "",
        }[state]
        terms = _fold(q).split()
        order = (
            f"ORDER BY (p.status IN {OPEN_SQL}) DESC, p.support_distinct_users DESC, p.created_at ASC, p.id ASC"
        )
        with self._engine.connect() as conn:
            if not terms:
                rows = (
                    conn.execute(
                        sa.text(f"{_REQUEST_SELECT}{clause} {order} LIMIT :limit OFFSET :offset"),
                        with_run({"limit": limit + 1, "offset": offset}),
                    )
                    .mappings()
                    .all()
                )
            else:
                subjects = conn.execute(
                    sa.text(
                        f"SELECT p.id, p.subject FROM improvement_proposals p WHERE {visible_sql('p')} "
                        f"AND p.target_kind = '{TARGET_KIND_DATA_REQUEST}'{clause} {order}"
                    ),
                    with_run(),
                ).all()
                matched = [row.id for row in subjects if all(term in _fold(row.subject) for term in terms)]
                wanted = matched[offset : offset + limit + 1]
                found = (
                    {
                        row["id"]: row
                        for row in conn.execute(
                            sa.text(f"{_REQUEST_SELECT} AND p.id = ANY(CAST(:ids AS text[]))"),
                            with_run({"ids": wanted}),
                        )
                        .mappings()
                        .all()
                    }
                    if wanted
                    else {}
                )
                rows = [found[request_id] for request_id in wanted if request_id in found]
        items = [_request_view(row) for row in rows[:limit]]
        return items, len(rows) > limit

    def _request_row(self, conn: Connection, request_id: str, *, lock: bool = False) -> Any:
        suffix = " FOR UPDATE OF p" if lock else ""
        return (
            conn.execute(sa.text(f"{_REQUEST_SELECT} AND p.id = :id{suffix}"), with_run({"id": request_id}))
            .mappings()
            .first()
        )

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = self._request_row(conn, request_id)
            if row is None:
                return None
            reports = (
                conn.execute(
                    sa.text(
                        "SELECT r.*, COALESCE(NULLIF(u.name, ''), u.email) AS reporter "
                        "FROM cant_answer_reports r LEFT JOIN users u ON u.id = r.user_id "
                        f"WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = :id "
                        "ORDER BY r.created_at, r.id"
                    ),
                    {"id": request_id},
                )
                .mappings()
                .all()
            )
        return {**_request_view(row), "request_reports": [dict(report) for report in reports]}

    def resolve(
        self,
        request_id: str,
        *,
        resolution: str,
        actor: str,
        note: str | None,
        added_table_ids: builtins.list[str],
        duplicate_of: str | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            if resolution == "duplicate" and duplicate_of and duplicate_of != request_id:
                for locked_id in sorted((request_id, duplicate_of)):
                    self._request_row(conn, locked_id, lock=True)
            row = self._request_row(conn, request_id, lock=True)
            if row is None:
                raise ResolutionRefused("data_request_not_found", "No data request has this id.")
            if row["status"] not in OPEN_STATUSES:
                raise ResolutionRefused("data_request_closed", "This data request is already resolved.")
            payload = dict(row["payload"] or {})
            if resolution == "duplicate":
                if not duplicate_of or duplicate_of == request_id:
                    raise ResolutionRefused("duplicate_of_required", "Name the other open data request this repeats.")
                target = self._request_row(conn, duplicate_of, lock=True)
                if target is None or target["status"] not in OPEN_STATUSES:
                    raise ResolutionRefused("duplicate_target_not_open", "The other data request must be open.")
                conn.execute(
                    sa.text(
                        "UPDATE cant_answer_reports SET destination_id = :into "
                        f"WHERE destination_kind = '{DESTINATION_DATA_REQUEST}' AND destination_id = :id"
                    ),
                    {"into": duplicate_of, "id": request_id},
                )
                self._refresh_people(conn, duplicate_of)
                self._refresh_people(conn, request_id)
                payload["merged_into"] = duplicate_of
            if resolution == "added" and added_table_ids:
                payload["added_table_ids"] = added_table_ids
            conn.execute(
                sa.text(
                    "UPDATE improvement_proposals SET status = :status, decided_by = :actor, decided_at = now(), "
                    "decision_note = :note, payload = CAST(:payload AS jsonb), updated_at = now() WHERE id = :id"
                ),
                {
                    "status": RESOLUTIONS[resolution],
                    "actor": actor,
                    "note": note,
                    "payload": json.dumps(payload),
                    "id": request_id,
                },
            )
        resolved = self.get_request(request_id)
        assert resolved is not None
        return resolved

    def mark_in_progress(self, request_id: str, *, actor: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = self._request_row(conn, request_id, lock=True)
            if row is None:
                raise ResolutionRefused("data_request_not_found", "No data request has this id.")
            if row["status"] not in OPEN_STATUSES:
                raise ResolutionRefused("data_request_closed", "This data request is already resolved.")
            payload = dict(row["payload"] or {})
            if not payload.get("in_progress_at"):
                conn.execute(
                    sa.text(
                        "UPDATE improvement_proposals SET payload = payload || jsonb_build_object("
                        "'in_progress_at', to_jsonb(now()), 'in_progress_by', CAST(:actor AS text)), "
                        "updated_at = now() WHERE id = :id"
                    ),
                    {"actor": actor, "id": request_id},
                )
        marked = self.get_request(request_id)
        assert marked is not None
        return marked

    def reports_of_user(self, user_id: str, *, limit: int, offset: int) -> tuple[builtins.list[dict[str, Any]], bool]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT r.id, r.missing, r.question, r.what, r.detail, r.table_ids, r.connector, "
                        "r.created_at, r.destination_kind, p.status AS request_status, p.decided_at, "
                        "p.payload ->> 'in_progress_at' AS in_progress_at, "
                        "p.decision_note, f.status AS feedback_status, f.resolved_at AS feedback_resolved_at "
                        "FROM cant_answer_reports r "
                        "LEFT JOIN improvement_proposals p "
                        f"ON r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND p.id = r.destination_id "
                        f"AND {visible_sql('p')} "
                        "LEFT JOIN semantic_feedback f "
                        f"ON r.destination_kind = '{DESTINATION_SEMANTIC_FEEDBACK}' AND f.id = r.destination_id "
                        f"WHERE r.user_id = :u AND {PERSON_FILED} "
                        "ORDER BY r.created_at DESC, r.id DESC LIMIT :limit OFFSET :offset"
                    ),
                    with_run({"u": user_id, "limit": limit + 1, "offset": offset}),
                )
                .mappings()
                .all()
            )
        items = []
        for row in rows[:limit]:
            data = row["destination_kind"] == DESTINATION_DATA_REQUEST
            if data:
                state = _state(row["request_status"], row["in_progress_at"]) if row["request_status"] else "open"
                resolved_at = row["decided_at"] if state not in ("open", IN_PROGRESS) else None
            else:
                state = "resolved" if row["feedback_status"] == "resolved" else "open"
                resolved_at = row["feedback_resolved_at"] if state == "resolved" else None
            items.append(
                {
                    "id": row["id"],
                    "missing": row["missing"],
                    "question": row["question"],
                    "what": row["what"],
                    "detail": row["detail"],
                    "table_ids": list(row["table_ids"] or []),
                    "connector": row["connector"],
                    "created_at": row["created_at"],
                    "state": state,
                    "resolved_at": resolved_at,
                    "closing_note": row["decision_note"] if data and resolved_at is not None else None,
                }
            )
        return items, len(rows) > limit

    def reporters_of(self, request_id: str) -> builtins.list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT DISTINCT ON (r.user_id) r.user_id, r.what FROM cant_answer_reports r "
                        f"WHERE r.destination_kind = '{DESTINATION_DATA_REQUEST}' AND r.destination_id = :id "
                        f"AND {PERSON_FILED} ORDER BY r.user_id, r.created_at, r.id"
                    ),
                    {"id": request_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]


__all__ = [
    "CHAT_SESSION",
    "DESTINATION_DATA_REQUEST",
    "DESTINATION_SEMANTIC_FEEDBACK",
    "IN_PROGRESS",
    "OPEN_DATA_REQUEST",
    "PERSON_FILED",
    "SESSION_ANALYSIS_OPENER",
    "SESSION_ANALYSIS_SURFACE",
    "RESOLUTIONS",
    "TARGET_KIND_DATA_REQUEST",
    "USER_HINT",
    "CantAnswerReportsPgRepository",
    "RateLimited",
    "ResolutionRefused",
    "normalise_key",
    "source_hints_of",
]
