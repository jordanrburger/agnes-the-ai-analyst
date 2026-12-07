from __future__ import annotations

import json
import secrets
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible_sql, with_run
from src.chat_channels.context_cache import invalidates_context

STATUS_PENDING = "pending"
STATUS_ACTIVE = "active"
STATUS_WITHDRAWN = "withdrawn"
STATUS_REMOVED = "removed"
STATUS_BLOCKED = "blocked"
STATUS_REJECTED = "rejected"
LIVE_STATUSES = (STATUS_PENDING, STATUS_ACTIVE)
MODE_FLOOR = "floor"
MODE_CONTRIBUTED = "contributed"
CONTRIBUTORS_MEMBERS = "members"
CONTRIBUTORS_MANAGERS = "managers"


class ContributionNotFound(LookupError):
    pass


class ContributionDuplicate(Exception):
    def __init__(self, existing_id: str, *, index: int = 0) -> None:
        super().__init__(existing_id)
        self.existing_id = existing_id
        self.index = index


class ContributionLimitReached(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"contribution limit reached: {limit}")
        self.limit = limit


class ContributionNotLive(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


def _contribution(row: Any) -> dict:
    out = dict(row)
    options = out.get("options")
    if isinstance(options, str):
        out["options"] = json.loads(options) if options else {}
    elif options is None:
        out["options"] = {}
    return out


def _question(row: Any) -> dict:
    out = dict(row)
    if isinstance(out.get("request"), str):
        out["request"] = json.loads(out["request"]) if out["request"] else {}
    return out


def _rail(row: Any) -> dict:
    out = dict(row)
    enforce = out.get("enforce")
    if isinstance(enforce, str):
        out["enforce"] = json.loads(enforce) if enforce else []
    elif enforce is None:
        out["enforce"] = []
    return out


def _policy(row: Any, channel_id: str) -> dict:
    if row is None:
        return {
            "channel_id": channel_id,
            "allowed_kinds": None,
            "contributors": CONTRIBUTORS_MEMBERS,
            "approval_required": False,
            "updated_by_user_id": None,
            "updated_at": None,
        }
    out = dict(row)
    kinds = out.get("allowed_kinds")
    if isinstance(kinds, str):
        out["allowed_kinds"] = json.loads(kinds) if kinds else None
    return out


class ChatChannelContributionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def channel_mode(self, channel_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT context_mode FROM chat_channels WHERE id = :id"), {"id": channel_id}
            ).first()
        return str(row[0]) if row else None

    @invalidates_context
    def set_channel_mode(self, channel_id: str, mode: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_channels SET context_mode = :m, updated_at = now() WHERE id = :id"),
                {"m": mode, "id": channel_id},
            )

    def modes_for(self, channel_ids: Iterable[str]) -> dict[str, str]:
        ids = sorted(set(channel_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, context_mode FROM chat_channels WHERE id = ANY(:ids)"), {"ids": ids}
            ).all()
        return {r[0]: str(r[1]) for r in rows}

    def get_policy(self, channel_id: str) -> dict:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_context_policy WHERE channel_id = :c"), {"c": channel_id}
                )
                .mappings()
                .first()
            )
        return _policy(row, channel_id)

    @invalidates_context
    def put_policy(
        self,
        channel_id: str,
        *,
        allowed_kinds: list[str] | None,
        contributors: str,
        approval_required: bool,
        updated_by_user_id: str,
    ) -> dict:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_context_policy "
                    "(channel_id, allowed_kinds, contributors, approval_required, updated_by_user_id, updated_at) "
                    "VALUES (:c, CAST(:kinds AS jsonb), :who, :approval, :by, now()) "
                    "ON CONFLICT (channel_id) DO UPDATE SET allowed_kinds = EXCLUDED.allowed_kinds, "
                    "contributors = EXCLUDED.contributors, approval_required = EXCLUDED.approval_required, "
                    "updated_by_user_id = EXCLUDED.updated_by_user_id, updated_at = now()"
                ),
                {
                    "c": channel_id,
                    "kinds": json.dumps(allowed_kinds) if allowed_kinds is not None else None,
                    "who": contributors,
                    "approval": bool(approval_required),
                    "by": updated_by_user_id,
                },
            )
        return self.get_policy(channel_id)

    def list_blocks(self, channel_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_context_blocks WHERE channel_id = :c ORDER BY created_at, kind, ref_id"
                    ),
                    {"c": channel_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    @invalidates_context
    def add_block(self, channel_id: str, *, kind: str, ref_id: str, reason: str | None, by_user_id: str) -> list[dict]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_context_blocks (channel_id, kind, ref_id, reason, blocked_by_user_id) "
                    "VALUES (:c, :k, :r, :reason, :by) ON CONFLICT (channel_id, kind, ref_id) DO UPDATE SET "
                    "reason = EXCLUDED.reason, blocked_by_user_id = EXCLUDED.blocked_by_user_id"
                ),
                {"c": channel_id, "k": kind, "r": ref_id, "reason": reason, "by": by_user_id},
            )
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'blocked', status_reason = 'blocked_by_policy', "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND kind = :k AND ref_id = :r AND status IN ('pending', 'active') "
                        "RETURNING *"
                    ),
                    {"c": channel_id, "k": kind, "r": ref_id, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    @invalidates_context
    def remove_block(self, channel_id: str, *, kind: str, ref_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM chat_channel_context_blocks WHERE channel_id = :c AND kind = :k AND ref_id = :r"),
                {"c": channel_id, "k": kind, "r": ref_id},
            )
        return bool(result.rowcount)

    def is_blocked(self, channel_id: str, kind: str, ref_id: str | None) -> bool:
        if not ref_id:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_channel_context_blocks WHERE channel_id = :c AND kind = :k AND ref_id = :r"
                ),
                {"c": channel_id, "k": kind, "r": ref_id},
            ).first()
        return row is not None

    @invalidates_context
    def add(
        self,
        channel_id: str,
        *,
        kind: str,
        ref_id: str | None,
        title: str,
        body: str | None,
        options: dict,
        contributed_by_user_id: str,
        status: str,
        max_live: int,
        guard_rails: list[dict] | None = None,
    ) -> dict:
        rows = self.add_many(
            channel_id,
            [{"kind": kind, "ref_id": ref_id, "title": title, "body": body, "options": options}],
            contributed_by_user_id=contributed_by_user_id,
            status=status,
            max_live=max_live,
            guard_rails=guard_rails,
        )
        return rows[0]

    @invalidates_context
    def add_many(
        self,
        channel_id: str,
        items: list[dict],
        *,
        contributed_by_user_id: str,
        status: str,
        max_live: int,
        guard_rails: list[dict] | None = None,
    ) -> list[dict]:
        ids = [f"cc_{secrets.token_hex(8)}" for _ in items]
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM chat_channels WHERE id = :c FOR UPDATE"), {"c": channel_id})
            seen: set[tuple[str, str]] = set()
            for index, item in enumerate(items):
                ref_id = item.get("ref_id")
                if not ref_id:
                    continue
                key = (item["kind"], ref_id)
                existing = conn.execute(
                    sa.text(
                        "SELECT id FROM chat_channel_contributions WHERE channel_id = :c AND kind = :k AND ref_id = :r "
                        "AND status IN ('pending', 'active')"
                    ),
                    {"c": channel_id, "k": item["kind"], "r": ref_id},
                ).first()
                if existing is not None or key in seen:
                    raise ContributionDuplicate(existing[0] if existing is not None else f"item {index}", index=index)
                seen.add(key)
            live = conn.execute(
                sa.text(
                    "SELECT count(*) FROM chat_channel_contributions WHERE channel_id = :c "
                    "AND status IN ('pending', 'active')"
                ),
                {"c": channel_id},
            ).scalar_one()
            if int(live) + len(items) > max_live:
                raise ContributionLimitReached(max_live)
            for contribution_id, item in zip(ids, items, strict=True):
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_contributions "
                        "(id, channel_id, kind, ref_id, title, body, options, contributed_by_user_id, status) "
                        "VALUES (:id, :c, :k, :r, :title, :body, CAST(:options AS jsonb), :by, :status)"
                    ),
                    {
                        "id": contribution_id,
                        "c": channel_id,
                        "k": item["kind"],
                        "r": item.get("ref_id"),
                        "title": item["title"],
                        "body": item.get("body"),
                        "options": json.dumps(item.get("options") or {}),
                        "by": contributed_by_user_id,
                        "status": status,
                    },
                )
                rails = item["guard_rails"] if item.get("guard_rails") is not None else (guard_rails or [])
                self._write_rails(conn, contribution_id, rails)
        out = []
        for contribution_id in ids:
            found = self.get(contribution_id)
            assert found is not None
            out.append(found)
        return out

    @staticmethod
    def _write_rails(conn: Any, contribution_id: str, rails: list[dict]) -> None:
        conn.execute(
            sa.text("DELETE FROM chat_channel_contribution_guard_rails WHERE contribution_id = :c"),
            {"c": contribution_id},
        )
        for position, rail in enumerate(rails):
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_contribution_guard_rails "
                    "(contribution_id, position, guard_rail_id, text, enforce) "
                    "VALUES (:c, :p, :g, :t, CAST(:e AS jsonb))"
                ),
                {
                    "c": contribution_id,
                    "p": position,
                    "g": rail.get("guard_rail_id"),
                    "t": rail["text"],
                    "e": json.dumps(list(rail.get("enforce") or [])),
                },
            )

    @invalidates_context
    def set_contribution_guard_rails(
        self,
        contribution_id: str,
        rails: list[dict],
        *,
        pending_reason: str | None = None,
        by_user_id: str | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("SELECT status FROM chat_channel_contributions WHERE id = :id FOR UPDATE"),
                {"id": contribution_id},
            ).first()
            if row is None:
                raise ContributionNotFound(contribution_id)
            if row[0] not in LIVE_STATUSES:
                raise ContributionNotLive(str(row[0]))
            self._write_rails(conn, contribution_id, rails)
            conn.execute(
                sa.text("UPDATE chat_channel_contributions SET updated_at = now() WHERE id = :id"),
                {"id": contribution_id},
            )
            if pending_reason and row[0] == STATUS_ACTIVE:
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = :s, status_reason = :reason, "
                        "status_changed_by_user_id = :by, status_changed_at = now() WHERE id = :id"
                    ),
                    {"id": contribution_id, "s": STATUS_PENDING, "reason": pending_reason, "by": by_user_id},
                )

    def guard_rails_for(self, contribution_ids: Iterable[str]) -> dict[str, list[dict]]:
        ids = sorted(set(contribution_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT contribution_id, position, guard_rail_id, text, enforce "
                        "FROM chat_channel_contribution_guard_rails WHERE contribution_id = ANY(:ids) "
                        "ORDER BY contribution_id, position"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict]] = {}
        for r in rows:
            enforce = r["enforce"]
            if isinstance(enforce, str):
                enforce = json.loads(enforce) if enforce else []
            out.setdefault(r["contribution_id"], []).append(
                {"guard_rail_id": r["guard_rail_id"], "text": r["text"], "enforce": list(enforce or [])}
            )
        return out

    def list_guard_rails(self, user_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_guard_rails WHERE user_id = :u AND retired_at IS NULL "
                        "ORDER BY updated_at DESC, id"
                    ),
                    {"u": user_id},
                )
                .mappings()
                .all()
            )
        return [_rail(r) for r in rows]

    def get_guard_rail(self, rail_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_guard_rails WHERE id = :id"), {"id": rail_id})
                .mappings()
                .first()
            )
        return _rail(row) if row else None

    def create_guard_rail(self, user_id: str, *, text: str, enforce: list[str]) -> dict:
        rail_id = f"gr_{secrets.token_hex(8)}"
        with self._engine.begin() as conn:
            existing = (
                conn.execute(
                    sa.text(
                        "SELECT id FROM chat_channel_guard_rails WHERE user_id = :u AND retired_at IS NULL "
                        "AND text = :t AND enforce = CAST(:e AS jsonb)"
                    ),
                    {"u": user_id, "t": text, "e": json.dumps(enforce)},
                )
                .scalars()
                .first()
            )
            if existing is not None:
                rail_id = existing
            else:
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_guard_rails (id, user_id, text, enforce) "
                        "VALUES (:id, :u, :t, CAST(:e AS jsonb))"
                    ),
                    {"id": rail_id, "u": user_id, "t": text, "e": json.dumps(enforce)},
                )
        found = self.get_guard_rail(rail_id)
        assert found is not None
        return found

    @invalidates_context
    def update_guard_rail(self, rail_id: str, *, text: str | None, enforce: list[str] | None) -> dict:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_guard_rails SET text = COALESCE(:t, text), "
                    "enforce = COALESCE(CAST(:e AS jsonb), enforce), updated_at = now() "
                    "WHERE id = :id AND retired_at IS NULL"
                ),
                {"id": rail_id, "t": text, "e": json.dumps(enforce) if enforce is not None else None},
            )
        found = self.get_guard_rail(rail_id)
        assert found is not None
        return found

    @invalidates_context
    def retire_guard_rail(self, rail_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_channel_guard_rails SET retired_at = now(), updated_at = now() WHERE id = :id"),
                {"id": rail_id},
            )

    def record_tool_call(
        self,
        *,
        channel_id: str,
        turn_id: str | None,
        contribution_id: str | None,
        contributor_user_id: str | None,
        actor_user_id: str | None,
        tool: str,
        arguments: dict,
        status: str,
        result_summary: str | None,
        guard_rails: list[str],
        blocked_by: str | None,
        classifier_decision: str | None = None,
        classifier_reason: str | None = None,
        question_id: str | None = None,
    ) -> str:
        call_id = f"tc_{secrets.token_hex(8)}"
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_tool_calls (id, channel_id, turn_id, contribution_id, "
                    "contributor_user_id, actor_user_id, tool, arguments, status, result_summary, guard_rails, "
                    "blocked_by, classifier_decision, classifier_reason, question_id) "
                    "VALUES (:id, :c, :t, :cid, :cu, :a, :tool, CAST(:args AS jsonb), :s, :r, "
                    "CAST(:g AS jsonb), :b, :cd, :cr, :q)"
                ),
                {
                    "id": call_id,
                    "c": channel_id,
                    "t": turn_id,
                    "cid": contribution_id,
                    "cu": contributor_user_id,
                    "a": actor_user_id,
                    "tool": tool,
                    "args": json.dumps(arguments, default=str),
                    "s": status,
                    "r": result_summary,
                    "g": json.dumps(guard_rails),
                    "b": blocked_by,
                    "cd": classifier_decision,
                    "cr": classifier_reason,
                    "q": question_id,
                },
            )
        return call_id

    def close_pending_calls(self, question_id: str, *, status: str, note: str) -> int:
        with self._engine.begin() as conn:
            return self._close_pending_in(conn, question_id, status=status, note=note)

    @staticmethod
    def _close_pending_in(conn: Any, question_id: str, *, status: str, note: str) -> int:
        blocked = status == "blocked"
        result = conn.execute(
            sa.text(
                "UPDATE chat_channel_tool_calls SET status = :s, "
                "blocked_by = CASE WHEN CAST(:blocked AS boolean) THEN CAST(:n AS text) ELSE blocked_by END, "
                "result_summary = CASE WHEN CAST(:blocked AS boolean) THEN result_summary ELSE CAST(:n AS text) END "
                "WHERE question_id = :q AND status = 'pending'"
            ),
            {"s": status, "n": note, "q": question_id, "blocked": blocked},
        )
        return int(result.rowcount or 0)

    def answer_question_and_close_calls(
        self, question_id: str, *, status: str, note: str | None, call_status: str, call_note: str
    ) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_guard_rail_questions SET status = :s, note = :n, answered_at = now() "
                        "WHERE id = :id AND status = 'open' RETURNING *"
                    ),
                    {"s": status, "n": note, "id": question_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            self._close_pending_in(conn, question_id, status=call_status, note=call_note)
        return _question(row)

    def overturn_refusal(self, question_id: str, *, note: str | None) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_guard_rail_questions SET status = 'allowed', note = :n, answered_at = now(), "
                        "request = request || CAST(:mark AS jsonb) WHERE id = :id AND status = 'refused' "
                        "AND request ->> 'decided_by' = 'classifier' RETURNING *"
                    ),
                    {"n": note, "mark": json.dumps({"overturned": True}), "id": question_id},
                )
                .mappings()
                .first()
            )
        return _question(row) if row else None

    def create_question(
        self,
        *,
        channel_id: str,
        lender_user_id: str,
        asker_user_id: str | None,
        contribution_id: str | None,
        turn_id: str | None,
        thread_id: str | None,
        request: dict,
        reason: str | None,
        proposal: str | None,
        status: str = "open",
    ) -> dict:
        question_id = f"gq_{secrets.token_hex(8)}"
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_guard_rail_questions (id, channel_id, lender_user_id, asker_user_id, "
                        "contribution_id, turn_id, thread_id, request, reason, proposal, status, answered_at) VALUES "
                        "(:id, :c, :l, :a, :cid, :t, :th, CAST(:req AS jsonb), :reason, :proposal, :status, "
                        "CASE WHEN CAST(:is_open AS boolean) THEN NULL ELSE now() END) RETURNING *"
                    ),
                    {
                        "id": question_id,
                        "c": channel_id,
                        "l": lender_user_id,
                        "a": asker_user_id,
                        "cid": contribution_id,
                        "t": turn_id,
                        "th": thread_id,
                        "req": json.dumps(request, default=str),
                        "reason": reason,
                        "proposal": proposal,
                        "status": status,
                        "is_open": status == "open",
                    },
                )
                .mappings()
                .one()
            )
        return _question(row)

    def get_question(self, question_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_guard_rail_questions WHERE id = :id"), {"id": question_id}
                )
                .mappings()
                .first()
            )
        return _question(row) if row else None

    def list_questions(
        self,
        channel_id: str,
        *,
        lender_user_id: str | None = None,
        involving_user_id: str | None = None,
        statuses: Iterable[str] | None = None,
        limit: int = 100,
        include_decided: bool = False,
        stored_allows: bool = False,
    ) -> list[dict]:
        sql = "SELECT * FROM chat_channel_guard_rail_questions WHERE channel_id = :c"
        params: dict[str, Any] = {"c": channel_id, "limit": limit}
        if stored_allows:
            sql += " AND (request ->> 'decided_by') = 'classifier_allow'"
        else:
            sql += " AND (request ->> 'decided_by') IS DISTINCT FROM 'classifier_allow'"
        if not include_decided:
            sql += " AND (request ->> 'decided_by') IS DISTINCT FROM 'classifier'"
        if lender_user_id:
            sql += " AND lender_user_id = :l"
            params["l"] = lender_user_id
        if involving_user_id:
            sql += " AND (lender_user_id = :u OR asker_user_id = :u)"
            params["u"] = involving_user_id
        wanted = sorted(set(statuses or []))
        if wanted:
            sql += " AND status = ANY(:statuses)"
            params["statuses"] = wanted
        sql += " ORDER BY created_at DESC, id LIMIT :limit"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [_question(r) for r in rows]

    def answer_question(self, question_id: str, *, status: str, note: str | None) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_guard_rail_questions SET status = :s, note = :n, answered_at = now() "
                        "WHERE id = :id AND status = 'open' RETURNING *"
                    ),
                    {"s": status, "n": note, "id": question_id},
                )
                .mappings()
                .first()
            )
        return _question(row) if row else None

    def tool_calls_by_contributor(self, channel_id: str, contributor_user_id: str, *, limit: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_tool_calls WHERE channel_id = :c AND contributor_user_id = :u "
                        "ORDER BY created_at DESC, id DESC LIMIT :n"
                    ),
                    {"c": channel_id, "u": contributor_user_id, "n": limit},
                )
                .mappings()
                .all()
            )
        out = []
        for r in rows:
            row = dict(r)
            if isinstance(row.get("arguments"), str):
                row["arguments"] = json.loads(row["arguments"]) if row["arguments"] else {}
            out.append(row)
        return out

    def tool_calls_for_turns(self, turn_ids: Iterable[str]) -> dict[str, list[dict]]:
        ids = sorted({t for t in turn_ids if t})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_tool_calls WHERE turn_id = ANY(:ids) ORDER BY created_at, id"),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict]] = {}
        for r in rows:
            row = dict(r)
            for key in ("arguments", "guard_rails"):
                if isinstance(row.get(key), str):
                    row[key] = json.loads(row[key]) if row[key] else None
            out.setdefault(row["turn_id"], []).append(row)
        return out

    def get(self, contribution_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_contributions WHERE id = :id"), {"id": contribution_id}
                )
                .mappings()
                .first()
            )
        return _contribution(row) if row else None

    def list_for_channel(self, channel_id: str, *, include_ended: bool = False) -> list[dict]:
        sql = "SELECT * FROM chat_channel_contributions WHERE channel_id = :c"
        if not include_ended:
            sql += " AND status IN ('pending', 'active')"
        sql += " ORDER BY created_at, id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"c": channel_id}).mappings().all()
        return [_contribution(r) for r in rows]

    @invalidates_context
    def update_options(
        self, contribution_id: str, *, title: str | None, body: str | None, options: dict | None
    ) -> dict:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("SELECT status FROM chat_channel_contributions WHERE id = :id FOR UPDATE"),
                {"id": contribution_id},
            ).first()
            if row is None:
                raise ContributionNotFound(contribution_id)
            if row[0] not in LIVE_STATUSES:
                raise ContributionNotLive(str(row[0]))
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_contributions SET title = COALESCE(:title, title), "
                    "body = COALESCE(:body, body), "
                    "options = COALESCE(CAST(:options AS jsonb), options), updated_at = now() WHERE id = :id"
                ),
                {
                    "id": contribution_id,
                    "title": title,
                    "body": body,
                    "options": json.dumps(options) if options is not None else None,
                },
            )
        found = self.get(contribution_id)
        assert found is not None
        return found

    @invalidates_context
    def set_status(
        self,
        contribution_id: str,
        *,
        status: str,
        reason: str | None,
        by_user_id: str | None,
        only_from: tuple[str, ...] = LIVE_STATUSES,
    ) -> dict:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("SELECT status FROM chat_channel_contributions WHERE id = :id FOR UPDATE"),
                {"id": contribution_id},
            ).first()
            if row is None:
                raise ContributionNotFound(contribution_id)
            if row[0] not in only_from:
                raise ContributionNotLive(str(row[0]))
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_contributions SET status = :s, status_reason = :reason, "
                    "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() WHERE id = :id"
                ),
                {"id": contribution_id, "s": status, "reason": reason, "by": by_user_id},
            )
        found = self.get(contribution_id)
        assert found is not None
        return found

    @invalidates_context
    def end_for_contributor(self, channel_id: str, user_id: str, *, reason: str, by_user_id: str | None) -> list[dict]:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'withdrawn', status_reason = :reason, "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND contributed_by_user_id = :u AND status IN ('pending', 'active') "
                        "RETURNING *"
                    ),
                    {"c": channel_id, "u": user_id, "reason": reason, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    @invalidates_context
    def end_kind(self, channel_id: str, kinds: Iterable[str], *, reason: str, by_user_id: str | None) -> list[dict]:
        wanted = sorted(set(kinds))
        if not wanted:
            return []
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'blocked', status_reason = :reason, "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND kind = ANY(:kinds) AND status IN ('pending', 'active') RETURNING *"
                    ),
                    {"c": channel_id, "kinds": wanted, "reason": reason, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    def record_use(self, contribution_id: str, *, turn_id: str, actor_user_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_contribution_uses (contribution_id, turn_id, actor_user_id) "
                    "VALUES (:cid, :t, :a) ON CONFLICT (contribution_id, turn_id) DO UPDATE SET "
                    "uses = chat_channel_contribution_uses.uses + 1, last_used_at = now()"
                ),
                {"cid": contribution_id, "t": turn_id, "a": actor_user_id},
            )

    def use_summary(self, contribution_ids: Iterable[str]) -> dict[str, dict]:
        ids = sorted(set(contribution_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT contribution_id, sum(uses) AS uses, count(*) AS turns, max(last_used_at) AS last_used_at "
                        "FROM chat_channel_contribution_uses WHERE contribution_id = ANY(:ids) GROUP BY contribution_id"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {
            r["contribution_id"]: {"uses": int(r["uses"]), "turns": int(r["turns"]), "last_used_at": r["last_used_at"]}
            for r in rows
        }

    def uses_for_turns(self, turn_ids: Iterable[str]) -> dict[str, list[str]]:
        ids = sorted({t for t in turn_ids if t})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT turn_id, contribution_id FROM chat_channel_contribution_uses WHERE turn_id = ANY(:ids) "
                    "ORDER BY first_used_at"
                ),
                {"ids": ids},
            ).all()
        out: dict[str, list[str]] = {}
        for turn_id, contribution_id in rows:
            out.setdefault(turn_id, []).append(contribution_id)
        return out

    def get_memory_note(self, item_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT i.id, i.status, i.scope_kind, i.scope_user_id, i.scope_agent_id, i.source_kind, r.title, r.statement "
                        "FROM memory_items i JOIN memory_item_revisions r "
                        f"ON r.item_id = i.id AND r.revision = i.current_revision AND {visible_sql('r')} "
                        f"WHERE i.id = :id AND {visible_sql('i', 'memory_items')}"
                    ),
                    with_run({"id": item_id}),
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_personal_notes(self, user_id: str, *, limit: int = 200) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT i.id, r.title FROM memory_items i JOIN memory_item_revisions r "
                        f"ON r.item_id = i.id AND r.revision = i.current_revision AND {visible_sql('r')} "
                        f"WHERE {visible_sql('i', 'memory_items')} "
                        "AND i.status = 'active' AND i.scope_user_id = :u AND i.scope_kind IN ('user', 'agent_user') "
                        "AND i.source_kind IS DISTINCT FROM 'personal_repo' "
                        "ORDER BY i.updated_at DESC LIMIT :limit"
                    ),
                    with_run({"u": user_id, "limit": limit}),
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_uploads(self, owner_email: str, *, limit: int = 100) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, filename, created_at FROM chat_uploads WHERE owner_email = :e "
                        "ORDER BY created_at DESC LIMIT :limit"
                    ),
                    {"e": owner_email, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_store_entities(self, user_id: str, entity_type: str, *, limit: int = 200) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, name, description, owner_user_id, visibility_status FROM store_entities "
                        "WHERE type = :t AND archived_at IS NULL "
                        "AND (owner_user_id = :u OR visibility_status = 'approved') "
                        "ORDER BY (owner_user_id = :u) DESC, lower(name) LIMIT :limit"
                    ),
                    {"t": entity_type, "u": user_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
