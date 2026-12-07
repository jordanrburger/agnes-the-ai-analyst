from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.brain_score import BrainScoreAttempt, BrainScoreQuestion, BrainScoreRun


class StaleExpectation(Exception):
    def __init__(self, persona_id: str) -> None:
        super().__init__(persona_id)
        self.persona_id = persona_id


class ActiveRunExists(Exception):
    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _row(row: Any) -> dict:
    return dict(row._mapping)


def _rows(result: Any) -> list[dict]:
    return [_row(r) for r in result]


def _one(result: Any) -> dict | None:
    row = result.first()
    return None if row is None else _row(row)


def _advisory_key(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


_PIN_LOCK_KEY = _advisory_key("brain_score_pin")
RESERVED = "reserved"
OVER_BUDGET = "over_budget"
CLAIM_LOST = "claim_lost"
_SET_FIELDS = frozenset({"title", "description"})
_QUESTION_FIELDS = frozenset({"question", "repeats", "trusted_path"})
_RUN_FIELDS = frozenset(
    {
        "score",
        "coverage",
        "breakdown",
        "job_id",
        "stop_reason",
        "finished_at",
        "started_at",
        "plan",
        "estimate_usd",
        "budget_usd",
        "cost_usd",
    }
)
_ATTEMPT_FIELDS = frozenset(
    {
        "status",
        "chat_id",
        "answer",
        "answer_grade",
        "original_answer_grade",
        "path_grade",
        "points",
        "leak",
        "steps",
        "cost_usd",
        "tools",
        "diagnosis",
        "drift",
        "answer_detail",
        "drift_state",
        "error",
        "error_message",
        "started_at",
        "finished_at",
    }
)


def _recent_costs(statuses: str) -> str:
    return (
        "SELECT a.cost_usd FROM brain_score_attempts a JOIN brain_score_runs r ON r.id = a.run_id "
        f"WHERE r.set_id = :s AND a.status IN ({statuses}) AND a.cost_usd > 0 "
        "ORDER BY a.finished_at DESC NULLS LAST, a.id DESC LIMIT :limit"
    )


_MEDIAN_COST_SQL = (
    "SELECT CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY cost_usd) AS numeric(12, 6)) FROM ("
    + _recent_costs("'done'")
    + ") recent"
)
_HIGHEST_COST_SQL = "SELECT max(cost_usd) FROM (" + _recent_costs("'done', 'error'") + ") recent"

_SETTLE_SQL = sa.text(
    "UPDATE brain_score_runs SET reserved_usd = GREATEST(reserved_usd - :reserved, 0), "
    "cost_usd = cost_usd + :actual WHERE id = :id"
)


def _checked(fields: dict, allowed: frozenset[str]) -> dict:
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unknown_fields:{','.join(sorted(unknown))}")
    return fields


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


class BrainScoreRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._questions = cast(sa.Table, BrainScoreQuestion.__table__)
        self._runs = cast(sa.Table, BrainScoreRun.__table__)
        self._attempts = cast(sa.Table, BrainScoreAttempt.__table__)

    def create_set(self, title: str, created_by: str) -> dict:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("INSERT INTO brain_score_sets (id, title, created_by) VALUES (:id, :title, :by) RETURNING *"),
                {"id": _new_id("bss"), "title": title, "by": created_by},
            )
            return _row(row.one())

    def get_set(self, set_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(conn.execute(sa.text("SELECT * FROM brain_score_sets WHERE id = :id"), {"id": set_id}))

    def count_sets(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text("SELECT count(*) FROM brain_score_sets")).scalar_one())

    def list_sets(self, archived: bool = False) -> list[dict]:
        archived_clause = "s.archived_at IS NOT NULL" if archived else "s.archived_at IS NULL"
        sql = f"""
            SELECT s.*,
              (SELECT count(*) FROM brain_score_questions q
                 WHERE q.set_id = s.id AND q.archived_at IS NULL) AS question_count,
              (SELECT count(*) FROM brain_score_personas p
                 WHERE p.set_id = s.id AND p.archived_at IS NULL) AS persona_count,
              (SELECT count(*) FROM brain_score_attempts a
                 JOIN brain_score_runs r ON r.id = a.run_id
                 WHERE r.set_id = s.id AND a.drift_state = 'open') AS open_drifts
            FROM brain_score_sets s
            WHERE {archived_clause}
            ORDER BY s.created_at, s.id
        """
        with self._engine.connect() as conn:
            sets = _rows(conn.execute(sa.text(sql)))
            if not sets:
                return sets
            last = conn.execute(
                sa.text(
                    "SELECT DISTINCT ON (set_id) set_id, id, status, score, breakdown, cost_usd, "
                    "started_at, finished_at FROM brain_score_runs WHERE set_id = ANY(:ids) "
                    "ORDER BY set_id, started_at DESC, id DESC"
                ),
                {"ids": [s["id"] for s in sets]},
            )
            runs = {r["set_id"]: {k: v for k, v in r.items() if k != "set_id"} for r in _rows(last)}
        for s in sets:
            s["last_run"] = runs.get(s["id"])
        return sets

    def update_set(self, set_id: str, **fields: Any) -> dict:
        values = _checked(fields, _SET_FIELDS)
        sets = sa.table(
            "brain_score_sets",
            sa.column("id"),
            sa.column("title"),
            sa.column("description"),
            sa.column("updated_at"),
        )
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.update(sets)
                .where(sets.c.id == set_id)
                .values(**values, updated_at=sa.func.now())
                .returning(sa.text("brain_score_sets.*"))
            )
            result = _one(row)
        if result is None:
            raise ValueError("set_not_found")
        return result

    def archive_set(self, set_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE brain_score_sets SET archived_at = now(), pinned = false, updated_at = now() "
                    "WHERE id = :id AND archived_at IS NULL"
                ),
                {"id": set_id},
            )

    def unarchive_set(self, set_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE brain_score_sets SET archived_at = NULL, updated_at = now() "
                    "WHERE id = :id AND archived_at IS NOT NULL"
                ),
                {"id": set_id},
            )

    def pin_set(self, set_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PIN_LOCK_KEY})
            found = conn.execute(
                sa.text("SELECT archived_at IS NOT NULL AS archived FROM brain_score_sets WHERE id = :id FOR UPDATE"),
                {"id": set_id},
            ).first()
            if found is None:
                raise ValueError("set_not_found")
            if found.archived:
                raise ValueError("set_archived")
            conn.execute(sa.text("UPDATE brain_score_sets SET pinned = false WHERE pinned"))
            conn.execute(sa.text("UPDATE brain_score_sets SET pinned = true WHERE id = :id"), {"id": set_id})

    def headline_set(self) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(
                    sa.text(
                        "SELECT s.* FROM brain_score_sets s WHERE s.archived_at IS NULL "
                        "ORDER BY s.pinned DESC, "
                        "(SELECT max(r.finished_at) FROM brain_score_runs r "
                        "WHERE r.set_id = s.id AND r.status = 'finished') DESC NULLS LAST, "
                        "s.created_at, s.id LIMIT 1"
                    )
                )
            )

    def add_question(
        self,
        set_id: str,
        question: str,
        trusted_path: dict | None,
        position: int | None = None,
        repeats: int = 1,
        created_by: str | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            return self._insert_question(conn, set_id, question, trusted_path, position, repeats, created_by)

    def _insert_question(
        self,
        conn: Connection,
        set_id: str,
        question: str,
        trusted_path: dict | None,
        position: int | None,
        repeats: int,
        created_by: str | None,
    ) -> dict:
        row = conn.execute(
            sa.text(
                "INSERT INTO brain_score_questions "
                "(id, set_id, position, question, repeats, trusted_path, created_by) "
                "SELECT :id, s.id, "
                "COALESCE(:position, (SELECT COALESCE(max(q.position), 0) + 1 FROM brain_score_questions q "
                "WHERE q.set_id = s.id AND q.archived_at IS NULL)), "
                ":question, :repeats, CAST(:trusted_path AS jsonb), COALESCE(:by, s.created_by) "
                "FROM brain_score_sets s WHERE s.id = :set_id RETURNING *"
            ),
            {
                "id": _new_id("bsq"),
                "set_id": set_id,
                "position": position,
                "question": question,
                "repeats": repeats,
                "trusted_path": _json(trusted_path),
                "by": created_by,
            },
        ).first()
        if row is None:
            raise ValueError("set_not_found")
        return _row(row)

    def _update_question(self, conn: Connection, question_id: str, fields: dict) -> dict:
        values = dict(_checked(fields, _QUESTION_FIELDS))
        if "trusted_path" in values and values["trusted_path"] is None:
            values["trusted_path"] = sa.null()
        row = conn.execute(
            sa.update(self._questions)
            .where(self._questions.c.id == question_id)
            .values(**values, updated_at=sa.func.now())
            .returning(*self._questions.c)
        ).first()
        if row is None:
            raise ValueError("question_not_found")
        return _row(row)

    def update_question(self, question_id: str, **fields: Any) -> dict:
        with self._engine.begin() as conn:
            return self._update_question(conn, question_id, fields)

    def save_question(
        self,
        set_id: str,
        question_id: str | None,
        fields: dict,
        expectations: list[dict],
        removed_persona_ids: list[str],
        changed_by: str,
    ) -> dict:
        with self._engine.begin() as conn:
            if question_id is None:
                _checked(fields, _QUESTION_FIELDS)
                saved = self._insert_question(
                    conn,
                    set_id,
                    fields["question"],
                    fields.get("trusted_path"),
                    None,
                    fields.get("repeats", 1),
                    changed_by,
                )
            elif fields:
                saved = self._update_question(conn, question_id, fields)
                if "question" in fields:
                    conn.execute(
                        sa.text(
                            "UPDATE brain_score_expectations e SET removed_at = now(), updated_at = now() "
                            "FROM brain_score_personas p WHERE p.id = e.persona_id AND e.question_id = :q "
                            "AND p.archived_at IS NOT NULL AND e.removed_at IS NULL"
                        ),
                        {"q": question_id},
                    )
            else:
                found = _one(
                    conn.execute(sa.text("SELECT * FROM brain_score_questions WHERE id = :id"), {"id": question_id})
                )
                if found is None:
                    raise ValueError("question_not_found")
                saved = found
            written = [
                self._upsert_expectation(
                    conn,
                    saved["id"],
                    item["persona_id"],
                    item["expected_text"],
                    item["checks"],
                    item["checks_summary"],
                    changed_by,
                    "edited",
                    item.get("expected_version"),
                    None,
                )
                for item in expectations
            ]
            if removed_persona_ids:
                conn.execute(
                    sa.text(
                        "UPDATE brain_score_expectations SET removed_at = now(), updated_at = now() "
                        "WHERE question_id = :q AND persona_id = ANY(:ids) AND removed_at IS NULL"
                    ),
                    {"q": saved["id"], "ids": list(removed_persona_ids)},
                )
        saved["expectations"] = written
        return saved

    def reorder_questions(self, set_id: str, ordered_ids: list[str]) -> None:
        with self._engine.begin() as conn:
            active = [
                r.id
                for r in conn.execute(
                    sa.text(
                        "SELECT id FROM brain_score_questions WHERE set_id = :s AND archived_at IS NULL FOR UPDATE"
                    ),
                    {"s": set_id},
                )
            ]
            if len(ordered_ids) != len(set(ordered_ids)) or set(ordered_ids) != set(active):
                raise ValueError("ids_mismatch")
            conn.execute(
                sa.text("UPDATE brain_score_questions SET position = :pos, updated_at = now() WHERE id = :id"),
                [{"id": qid, "pos": i} for i, qid in enumerate(ordered_ids, start=1)],
            )

    def archive_question(self, question_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE brain_score_questions SET archived_at = now(), updated_at = now() "
                    "WHERE id = :id AND archived_at IS NULL"
                ),
                {"id": question_id},
            )

    def get_question(self, question_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(sa.text("SELECT * FROM brain_score_questions WHERE id = :id"), {"id": question_id})
            )

    def list_questions(self, set_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT * FROM brain_score_questions WHERE set_id = :s AND archived_at IS NULL "
                        "ORDER BY position, id"
                    ),
                    {"s": set_id},
                )
            )

    def add_persona(
        self,
        set_id: str,
        user_id: str,
        label: str,
        reach_note: str | None,
        created_by: str | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            existing = conn.execute(
                sa.text(
                    "SELECT id, archived_at IS NULL AS active FROM brain_score_personas "
                    "WHERE set_id = :s AND user_id = :u FOR UPDATE"
                ),
                {"s": set_id, "u": user_id},
            ).first()
            if existing is not None:
                if existing.active:
                    raise ValueError("persona_exists")
                return _row(
                    conn.execute(
                        sa.text(
                            "UPDATE brain_score_personas SET archived_at = NULL, label = :label, "
                            "reach_note = :note WHERE id = :id RETURNING *"
                        ),
                        {"id": existing.id, "label": label, "note": reach_note},
                    ).one()
                )
            row = conn.execute(
                sa.text(
                    "INSERT INTO brain_score_personas (id, set_id, user_id, label, reach_note, created_by) "
                    "SELECT :id, s.id, :u, :label, :note, COALESCE(:by, s.created_by) "
                    "FROM brain_score_sets s WHERE s.id = :s RETURNING *"
                ),
                {
                    "id": _new_id("bsp"),
                    "s": set_id,
                    "u": user_id,
                    "label": label,
                    "note": reach_note,
                    "by": created_by,
                },
            ).first()
            if row is None:
                raise ValueError("set_not_found")
            return _row(row)

    def remove_persona(self, persona_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE brain_score_personas SET archived_at = now() WHERE id = :id AND archived_at IS NULL"),
                {"id": persona_id},
            )

    def get_persona(self, persona_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(conn.execute(sa.text("SELECT * FROM brain_score_personas WHERE id = :id"), {"id": persona_id}))

    def list_personas(self, set_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT * FROM brain_score_personas WHERE set_id = :s AND archived_at IS NULL "
                        "ORDER BY created_at, id"
                    ),
                    {"s": set_id},
                )
            )

    def get_story(self, set_id: str) -> dict | None:
        with self._engine.connect() as conn:
            story = _one(conn.execute(sa.text("SELECT * FROM brain_score_stories WHERE set_id = :s"), {"s": set_id}))
            if story is None:
                return None
            steps = _rows(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_story_steps WHERE set_id = :s ORDER BY position"),
                    {"s": set_id},
                )
            )
        return {**story, "steps": steps}

    def replace_story(self, set_id: str, *, digest: str, steps: list[dict], updated_by: str) -> dict:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM brain_score_story_steps WHERE set_id = :s"), {"s": set_id})
            conn.execute(
                sa.text(
                    "INSERT INTO brain_score_stories (set_id, digest, updated_by, updated_at) "
                    "VALUES (:s, :d, :by, now()) ON CONFLICT (set_id) DO UPDATE SET "
                    "digest = EXCLUDED.digest, updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at"
                ),
                {"s": set_id, "d": digest, "by": updated_by},
            )
            for position, step in enumerate(steps):
                conn.execute(
                    sa.text(
                        "INSERT INTO brain_score_story_steps "
                        "(id, set_id, position, kind, persona_id, messages, stretch_to, checks) "
                        "VALUES (:id, :s, :p, :k, :persona, CAST(:m AS jsonb), :to, CAST(:c AS jsonb))"
                    ),
                    {
                        "id": _new_id("bsy"),
                        "s": set_id,
                        "p": position,
                        "k": step["kind"],
                        "persona": step.get("persona_id"),
                        "m": json.dumps(step["messages"]) if step.get("messages") is not None else None,
                        "to": step.get("stretch_to"),
                        "c": json.dumps(step.get("checks") or []),
                    },
                )
        return self.get_story(set_id) or {}

    def raise_cost_to(self, run_id: str, total_usd: Decimal) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE brain_score_runs SET cost_usd = GREATEST(cost_usd, :total) WHERE id = :id"),
                {"id": run_id, "total": total_usd},
            )

    def story_results(self, run_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_story_results WHERE run_id = :r ORDER BY position"),
                    {"r": run_id},
                )
            )

    def record_story_result(self, run_id: str, position: int, *, kind: str, outcome: dict, checks: list) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO brain_score_story_results (run_id, position, kind, outcome, checks) "
                    "VALUES (:r, :p, :k, CAST(:o AS jsonb), CAST(:c AS jsonb)) ON CONFLICT (run_id, position) "
                    "DO UPDATE SET outcome = EXCLUDED.outcome, checks = EXCLUDED.checks, finished_at = now()"
                ),
                {"r": run_id, "p": position, "k": kind, "o": json.dumps(outcome), "c": json.dumps(checks)},
            )

    def story_recording(self, set_id: str) -> dict | None:
        with self._engine.connect() as conn:
            rows = _rows(
                conn.execute(sa.text("SELECT * FROM brain_score_story_recordings WHERE set_id = :s"), {"s": set_id})
            )
        return rows[0] if rows else None

    def save_story_recording(
        self,
        set_id: str,
        *,
        digest: str,
        run_id: str,
        code_version: str,
        calls: list[dict],
        clocks: dict[str, list[str]],
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO brain_score_story_recordings (set_id, digest, run_id, code_version, calls, clocks) "
                    "SELECT s.set_id, :d, :r, :v, CAST(:c AS jsonb), CAST(:k AS jsonb) FROM brain_score_stories s "
                    "JOIN brain_score_runs r ON r.id = :r AND r.status = 'running' AND r.stop_reason IS NULL "
                    "WHERE s.set_id = :s "
                    "ON CONFLICT (set_id) DO UPDATE SET digest = EXCLUDED.digest, run_id = EXCLUDED.run_id, "
                    "code_version = EXCLUDED.code_version, calls = EXCLUDED.calls, clocks = EXCLUDED.clocks, "
                    "recorded_at = now()"
                ),
                {
                    "s": set_id,
                    "d": digest,
                    "r": run_id,
                    "v": code_version,
                    "c": json.dumps(calls),
                    "k": json.dumps(clocks),
                },
            )

    def remove_story(self, set_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM brain_score_stories WHERE set_id = :s"), {"s": set_id})
        return bool(result.rowcount)

    def _upsert_expectation(
        self,
        conn: Connection,
        question_id: str,
        persona_id: str,
        expected_text: str,
        checks: dict,
        checks_summary: str,
        changed_by: str,
        reason: str,
        expected_version: int | None,
        evidence_attempt_id: str | None,
    ) -> dict:
        params = {
            "q": question_id,
            "p": persona_id,
            "text": expected_text,
            "checks": json.dumps(checks),
            "summary": checks_summary,
            "by": changed_by,
        }
        if expected_version is None:
            row = conn.execute(
                sa.text(
                    "INSERT INTO brain_score_expectations "
                    "(id, question_id, persona_id, expected_text, checks, checks_summary, version, updated_by) "
                    "VALUES (:id, :q, :p, :text, CAST(:checks AS jsonb), :summary, 1, :by) "
                    "ON CONFLICT (question_id, persona_id) DO UPDATE SET expected_text = EXCLUDED.expected_text, "
                    "checks = EXCLUDED.checks, checks_summary = EXCLUDED.checks_summary, "
                    "version = brain_score_expectations.version + 1, updated_by = EXCLUDED.updated_by, "
                    "updated_at = now(), removed_at = NULL "
                    "WHERE brain_score_expectations.removed_at IS NOT NULL RETURNING *"
                ),
                {**params, "id": _new_id("bse")},
            ).first()
        else:
            row = conn.execute(
                sa.text(
                    "UPDATE brain_score_expectations SET expected_text = :text, checks = CAST(:checks AS jsonb), "
                    "checks_summary = :summary, version = version + 1, updated_by = :by, updated_at = now() "
                    "WHERE question_id = :q AND persona_id = :p AND version = :v AND removed_at IS NULL "
                    "RETURNING *"
                ),
                {**params, "v": expected_version},
            ).first()
        if row is None:
            raise StaleExpectation(persona_id)
        saved = _row(row)
        conn.execute(
            sa.text(
                "INSERT INTO brain_score_expectation_history "
                "(id, expectation_id, expected_text, checks, checks_summary, version, changed_by, reason, "
                "evidence_attempt_id) "
                "VALUES (:id, :e, :text, CAST(:checks AS jsonb), :summary, :version, :by, :reason, :evidence)"
            ),
            {
                "id": _new_id("bsh"),
                "e": saved["id"],
                "text": expected_text,
                "checks": params["checks"],
                "summary": checks_summary,
                "version": saved["version"],
                "by": changed_by,
                "reason": reason,
                "evidence": evidence_attempt_id,
            },
        )
        return saved

    def upsert_expectation(
        self,
        question_id: str,
        persona_id: str,
        expected_text: str,
        checks: dict,
        checks_summary: str,
        changed_by: str,
        reason: str,
        expected_version: int | None = None,
        evidence_attempt_id: str | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            return self._upsert_expectation(
                conn,
                question_id,
                persona_id,
                expected_text,
                checks,
                checks_summary,
                changed_by,
                reason,
                expected_version,
                evidence_attempt_id,
            )

    def remove_expectation(self, question_id: str, persona_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE brain_score_expectations SET removed_at = now(), updated_at = now() "
                    "WHERE question_id = :q AND persona_id = :p AND removed_at IS NULL"
                ),
                {"q": question_id, "p": persona_id},
            )

    def list_expectations(self, set_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT e.* FROM brain_score_expectations e "
                        "JOIN brain_score_questions q ON q.id = e.question_id "
                        "JOIN brain_score_personas p ON p.id = e.persona_id "
                        "WHERE q.set_id = :s AND q.archived_at IS NULL AND p.archived_at IS NULL "
                        "AND e.removed_at IS NULL "
                        "ORDER BY q.position, q.id, p.created_at, p.id"
                    ),
                    {"s": set_id},
                )
            )

    def get_expectation(self, question_id: str, persona_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_expectations WHERE question_id = :q AND persona_id = :p"),
                    {"q": question_id, "p": persona_id},
                )
            )

    def expectation_history(self, expectation_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_expectation_history WHERE expectation_id = :e ORDER BY version"),
                    {"e": expectation_id},
                )
            )

    def create_run(
        self,
        set_id: str,
        started_by: str,
        started_by_token_kind: str,
        plan: dict,
        plan_hash: str,
        estimate_usd: Decimal,
        budget_usd: Decimal,
        idempotency_key: str | None,
        agnes_version: str,
    ) -> tuple[dict, bool]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _advisory_key(f"brain_score_set_runs:{set_id}")}
            )
            earlier = _one(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_runs WHERE set_id = :s AND idempotency_key = :k"),
                    {"s": set_id, "k": idempotency_key},
                )
            )
            if earlier is not None:
                return earlier, False
            active = _one(
                conn.execute(
                    sa.text(
                        "SELECT id FROM brain_score_runs WHERE set_id = :s AND status IN ('queued', 'running') "
                        "ORDER BY started_at DESC, id DESC LIMIT 1"
                    ),
                    {"s": set_id},
                )
            )
            if active is not None:
                raise ActiveRunExists(active["id"])
            row = conn.execute(
                pg_insert(self._runs)
                .values(
                    id=_new_id("bsr"),
                    set_id=set_id,
                    started_by=started_by,
                    started_by_token_kind=started_by_token_kind,
                    plan=plan,
                    plan_hash=plan_hash,
                    estimate_usd=estimate_usd,
                    budget_usd=budget_usd,
                    idempotency_key=idempotency_key,
                    agnes_version=agnes_version,
                )
                .returning(*self._runs.c)
            ).one()
            return _row(row), True

    def get_run(self, run_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(conn.execute(sa.text("SELECT * FROM brain_score_runs WHERE id = :id"), {"id": run_id}))

    def latest_finished_run(self, set_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(
                    sa.text(
                        "SELECT * FROM brain_score_runs WHERE set_id = :s AND status = 'finished' "
                        "ORDER BY finished_at DESC NULLS LAST, started_at DESC, id DESC LIMIT 1"
                    ),
                    {"s": set_id},
                )
            )

    def run_by_idempotency_key(self, set_id: str, idempotency_key: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_runs WHERE set_id = :s AND idempotency_key = :k"),
                    {"s": set_id, "k": idempotency_key},
                )
            )

    def list_runs(self, set_id: str, limit: int = 20, cursor: str | None = None) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT r.* FROM brain_score_runs r "
                        "WHERE r.set_id = :s AND (CAST(:cursor AS varchar) IS NULL OR "
                        "(r.started_at, r.id) < (SELECT c.started_at, c.id FROM brain_score_runs c "
                        "WHERE c.id = :cursor)) "
                        "ORDER BY r.started_at DESC, r.id DESC LIMIT :limit"
                    ),
                    {"s": set_id, "cursor": cursor, "limit": limit},
                )
            )

    def open_drift_counts(self, run_ids: list[str]) -> dict[str, int]:
        if not run_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT run_id, count(*) AS open_drifts FROM brain_score_attempts "
                    "WHERE run_id = ANY(:ids) AND drift_state = 'open' GROUP BY run_id"
                ),
                {"ids": list(run_ids)},
            )
            return {r.run_id: int(r.open_drifts) for r in rows}

    def set_run_status(self, run_id: str, status: str, **fields: Any) -> None:
        values = _checked(fields, _RUN_FIELDS)
        with self._engine.begin() as conn:
            conn.execute(sa.update(self._runs).where(self._runs.c.id == run_id).values(status=status, **values))

    def transition_run(self, run_id: str, from_statuses: tuple[str, ...], to_status: str, **fields: Any) -> bool:
        values = _checked(fields, _RUN_FIELDS)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.update(self._runs)
                .where(self._runs.c.id == run_id, self._runs.c.status.in_(list(from_statuses)))
                .values(status=to_status, **values)
                .returning(self._runs.c.id)
            ).first()
        return row is not None

    def median_attempt_cost_usd(self, set_id: str, limit: int = 200) -> Decimal | None:
        with self._engine.connect() as conn:
            value = conn.execute(sa.text(_MEDIAN_COST_SQL), {"s": set_id, "limit": limit}).scalar_one()
        return None if value is None else Decimal(value)

    def highest_attempt_cost_usd(self, set_id: str, limit: int = 200) -> Decimal | None:
        with self._engine.connect() as conn:
            value = conn.execute(sa.text(_HIGHEST_COST_SQL), {"s": set_id, "limit": limit}).scalar_one()
        return None if value is None else Decimal(value)

    def reserve(self, run_id: str, usd: Decimal) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE brain_score_runs SET reserved_usd = reserved_usd + :usd "
                    "WHERE id = :id AND cost_usd + reserved_usd + :usd <= budget_usd RETURNING id"
                ),
                {"id": run_id, "usd": usd},
            ).first()
            return row is not None

    def reserve_for_attempt(self, attempt_id: str, *, claimed_at: Any, usd: Decimal) -> str:
        with self._engine.connect() as conn, conn.begin() as tx:
            held = self._claimed(conn, attempt_id, claimed_at)
            if held is None:
                return CLAIM_LOST
            reserved = conn.execute(
                sa.text(
                    "UPDATE brain_score_runs SET reserved_usd = reserved_usd + :usd "
                    "WHERE id = :id AND cost_usd + reserved_usd + :usd <= budget_usd RETURNING id"
                ),
                {"id": held["run_id"], "usd": usd},
            ).first()
            if reserved is None:
                tx.rollback()
                return OVER_BUDGET
            conn.execute(
                sa.text("UPDATE brain_score_attempts SET reserved_usd = reserved_usd + :usd WHERE id = :id"),
                {"id": attempt_id, "usd": usd},
            )
        return RESERVED

    @staticmethod
    def _claimed(conn: Connection, attempt_id: str, claimed_at: Any) -> dict | None:
        return _one(
            conn.execute(
                sa.text(
                    "SELECT id, run_id, reserved_usd FROM brain_score_attempts "
                    "WHERE id = :id AND status = 'running' AND answer_grade IS NULL AND started_at = :claimed "
                    "FOR UPDATE"
                ),
                {"id": attempt_id, "claimed": claimed_at},
            )
        )

    def settle(self, run_id: str, reserved: Decimal, actual: Decimal) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                _SETTLE_SQL,
                {"id": run_id, "reserved": reserved, "actual": actual},
            )

    def month_cost_usd(self) -> Decimal:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT COALESCE(sum(cost_usd), 0) FROM brain_score_runs "
                    "WHERE started_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
                )
            ).scalar_one()
        return Decimal(value)

    def create_slots(self, run_id: str, slots: list[tuple[str, str, int]]) -> None:
        if not slots:
            return
        rows = [
            {
                "id": _new_id("bsa"),
                "run_id": run_id,
                "question_id": question_id,
                "persona_id": persona_id,
                "repeat_index": repeat_index,
                "slot_order": order,
            }
            for order, (question_id, persona_id, repeat_index) in enumerate(slots)
        ]
        with self._engine.begin() as conn:
            conn.execute(pg_insert(self._attempts).on_conflict_do_nothing(), rows)

    def claim_next_slot(self, run_id: str) -> dict | None:
        with self._engine.begin() as conn:
            return _one(
                conn.execute(
                    sa.text(
                        "UPDATE brain_score_attempts SET status = 'running', started_at = now() "
                        "WHERE id = (SELECT id FROM brain_score_attempts "
                        "WHERE run_id = :r AND status = 'pending' "
                        "ORDER BY slot_order LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *"
                    ),
                    {"r": run_id},
                )
            )

    def finish_attempt(self, attempt_id: str, *, claimed_at: Any, actual: Decimal, **fields: Any) -> bool:
        values = _checked(fields, _ATTEMPT_FIELDS)
        with self._engine.begin() as conn:
            held = self._claimed(conn, attempt_id, claimed_at)
            if held is None:
                return False
            conn.execute(
                sa.update(self._attempts)
                .where(self._attempts.c.id == attempt_id)
                .values(cost_usd=actual, reserved_usd=0, **values)
            )
            conn.execute(_SETTLE_SQL, {"id": held["run_id"], "reserved": held["reserved_usd"], "actual": actual})
        return True

    def release_slot(self, attempt_id: str, *, claimed_at: Any, spent: Decimal = Decimal(0)) -> bool:
        with self._engine.begin() as conn:
            held = self._claimed(conn, attempt_id, claimed_at)
            if held is None:
                return False
            conn.execute(
                sa.text(
                    "UPDATE brain_score_attempts SET status = 'pending', started_at = NULL, chat_id = NULL, "
                    "reserved_usd = 0 WHERE id = :id"
                ),
                {"id": attempt_id},
            )
            conn.execute(_SETTLE_SQL, {"id": held["run_id"], "reserved": held["reserved_usd"], "actual": spent})
        return True

    def scrub_sessions(self, chat_ids: list[str]) -> int:
        if not chat_ids:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE brain_score_attempts SET answer = NULL, answer_detail = NULL, tools = NULL, "
                    "drift = NULL, diagnosis = NULL, error_message = NULL WHERE chat_id = ANY(:ids)"
                ),
                {"ids": list(chat_ids)},
            )
            return int(result.rowcount or 0)

    def record_attempt(self, attempt_id: str, **fields: Any) -> None:
        values = _checked(fields, _ATTEMPT_FIELDS)
        if not values:
            return
        with self._engine.begin() as conn:
            conn.execute(sa.update(self._attempts).where(self._attempts.c.id == attempt_id).values(**values))

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            yield conn

    def claim_review(self, attempt_id: str, *, conn: Connection) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE brain_score_attempts SET review_proposal_id = '' WHERE id = :id AND review_proposal_id IS NULL"
            ),
            {"id": attempt_id},
        )
        return bool(result.rowcount)

    def set_review_proposal(self, attempt_id: str, proposal_id: str, *, conn: Connection) -> None:
        conn.execute(
            sa.text("UPDATE brain_score_attempts SET review_proposal_id = :p WHERE id = :id"),
            {"id": attempt_id, "p": proposal_id},
        )

    def get_attempt(self, attempt_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(conn.execute(sa.text("SELECT * FROM brain_score_attempts WHERE id = :id"), {"id": attempt_id}))

    def list_attempts(self, run_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text("SELECT * FROM brain_score_attempts WHERE run_id = :r ORDER BY slot_order, id"),
                    {"r": run_id},
                )
            )

    def decide_drift(
        self, attempt_id: str, *, state: str, decided_by: str, answer_grade: str, points: float | None
    ) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE brain_score_attempts SET drift_state = :state, drift_decided_by = :by, "
                    "drift_decided_at = now(), answer_grade = :grade, points = :points "
                    "WHERE id = :id AND drift_state = 'open' RETURNING id"
                ),
                {"id": attempt_id, "state": state, "by": decided_by, "grade": answer_grade, "points": points},
            ).first()
        return row is not None

    def confirm_drift(
        self,
        attempt_id: str,
        *,
        decided_by: str,
        points: float | None,
        question_id: str,
        persona_id: str,
        text: str,
        checks: dict,
        summary: str,
        expected_version: int,
        evidence_attempt_id: str,
    ) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE brain_score_attempts SET drift_state = 'confirmed', drift_decided_by = :by, "
                    "drift_decided_at = now(), answer_grade = 'right', points = :points "
                    "WHERE id = :id AND drift_state = 'open' RETURNING id"
                ),
                {"id": attempt_id, "by": decided_by, "points": points},
            ).first()
            if row is None:
                return False
            self._upsert_expectation(
                conn,
                question_id,
                persona_id,
                text,
                checks,
                summary,
                decided_by,
                "confirmed_drift",
                expected_version,
                evidence_attempt_id,
            )
        return True

    @contextmanager
    def run_lock(self, run_id: str) -> Iterator[None]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _advisory_key(f"brain_score_run:{run_id}")})
            yield

    def reopen_drift(self, attempt_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE brain_score_attempts SET drift_state = 'open', answer_grade = 'changed', points = NULL, "
                    "drift_decided_by = NULL, drift_decided_at = NULL WHERE id = :id AND drift IS NOT NULL"
                ),
                {"id": attempt_id},
            )

    def last_right_attempt(self, question_id: str, persona_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _one(
                conn.execute(
                    sa.text(
                        "SELECT * FROM brain_score_attempts "
                        "WHERE question_id = :q AND persona_id = :p AND answer_grade = 'right' "
                        "ORDER BY finished_at DESC NULLS LAST, started_at DESC NULLS LAST, id DESC LIMIT 1"
                    ),
                    {"q": question_id, "p": persona_id},
                )
            )
