from __future__ import annotations

import hashlib
import json
import secrets
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

BUDGET_RETRY_QUESTION = (
    "The background task ran out of its spending limit for one run, so it did not finish. "
    "Do you want me to run it again here, in this conversation, as a normal run instead of in the background?"
)
BUDGET_EXHAUSTED_NOTE = (
    "The background task ran out of its spending limit for one run, so it did not finish. "
    "The run budget for this conversation is used up, so raise it in the agent's settings before trying again."
)


def _updatable_run_query(*, for_update: bool = False) -> sa.TextClause:
    projection = "b.*" if for_update else "1"
    lock = " FOR UPDATE OF b" if for_update else ""
    authority = " AND a.id=:agent AND u.id=:actor" if for_update else ""
    return sa.text(
        "SELECT updatable.* FROM chat_sessions p "
        "JOIN agents a ON a.id=p.agent_id AND a.deleted_at IS NULL "
        "JOIN users u ON u.id=a.owner_user_id AND lower(u.email)=lower(p.user_email) AND u.active=TRUE "
        "CROSS JOIN LATERAL ("
        "SELECT r.id,r.job_id,r.agent_id FROM agent_runs r "
        "WHERE r.owner_user_id=u.id "
        "AND r.status IN ('queued','running') AND r.cancel_requested_at IS NULL OFFSET 0"
        ") r CROSS JOIN LATERAL ("
        f"SELECT {projection} FROM copilot_background_runs b JOIN jobs j ON j.id=b.job_id "
        "WHERE r.agent_id=a.id AND b.job_id=r.job_id AND b.run_id=r.id "
        "AND b.parent_session_id=p.id AND b.agent_id=a.id AND b.actor_user_id=u.id "
        "AND b.parent_executor_kind='native' AND b.stop_requested_at IS NULL AND j.status IN ('queued','running') "
        f"LIMIT 1{lock}"
        f") updatable WHERE p.id=:parent{authority} LIMIT 1"
    )


class BackgroundRunRefused(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _updated_prompt(prompt: str, instructions: list[str]) -> str:
    return prompt + (
        "\n\nSubsequent instructions from the same user, in order:\n" + "\n\n".join(instructions)
        if instructions
        else ""
    )


def _failed_job_denials(error: Any) -> dict[str, Any]:
    text = error if isinstance(error, str) else ""
    start = text.find("{")
    try:
        body = json.loads(text[start:]) if start >= 0 else {}
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _denied_step_note(result: dict[str, Any]) -> str:
    if not result.get("unattended_denials"):
        return ""
    tool = str(result.get("unattended_denied_tool") or "a step")[:120]
    return (
        f"\n\nThis background run skipped a step that needs your approval ({tool}), "
        "because nobody can approve inside a background run. Write to me again and I will do that step "
        "here in the conversation, where you get the approval card."
    )


class BackgroundRootClaim:
    def __init__(self, connection: Connection, transaction: Any, snapshot: dict[str, Any]) -> None:
        self.connection = connection
        self.transaction = transaction
        self.snapshot = snapshot
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            transaction, self.transaction = self.transaction, None
        if transaction is not None:
            try:
                transaction.rollback()
            finally:
                self.connection.close()


def root_key(session_id: str) -> str:
    return "copilot-background:" + session_id


def lock_privacy_on(conn: Connection, *, exclusive: bool = False) -> None:
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    conn.execute(sa.text(f"SELECT {function}(hashtext('copilot-background-privacy'))"))


def scrub_bindings_on(
    conn: Connection, *, session_ids: Sequence[str] = (), actor_id: str | None = None, job_ids: Sequence[str] = ()
) -> None:
    lock_privacy_on(conn, exclusive=True)
    bindings = (
        conn.execute(
            sa.text(
                "SELECT job_id,session_ids FROM copilot_background_runs WHERE parent_session_id=ANY(:sessions) OR session_ids ?| CAST(:sessions AS text[]) OR actor_user_id=:actor OR job_id=ANY(:jobs) FOR UPDATE"
            ),
            {"sessions": list(session_ids), "actor": actor_id, "jobs": list(job_ids)},
        )
        .mappings()
        .all()
    )
    if not bindings:
        return
    conn.execute(
        sa.text(
            "UPDATE copilot_background_runs SET parent_session_id='deleted:' || job_id, parent_turn_id='', "
            "actor_user_id='', agent_id='', invocation_id='', goal_digest=repeat('0',64), owner_gateway='', "
            "owner_generation=0, sandbox_id='', runner_pid=0, parent_executor_kind='native', limits='{}'::jsonb, "
            "current_session_id=NULL, session_ids=CAST(:receipts AS jsonb), updates='[]'::jsonb, "
            "stop_requested_at=COALESCE(stop_requested_at,now()) "
            "WHERE job_id=:job"
        ),
        [
            {
                "job": row["job_id"],
                "receipts": json.dumps(
                    ["deleted-session:" + hashlib.sha256(value.encode()).hexdigest() for value in row["session_ids"]]
                ),
            }
            for row in bindings
        ],
    )


def scrub_orphans_on(conn: Connection, limit: int = 50) -> None:
    predicate = "b.actor_user_id <> '' AND (NOT EXISTS(SELECT 1 FROM chat_sessions s WHERE s.id=b.parent_session_id) OR NOT EXISTS(SELECT 1 FROM users u WHERE u.id=b.actor_user_id))"
    candidates = list(
        conn.execute(
            sa.text("SELECT b.job_id FROM copilot_background_runs b WHERE " + predicate + " LIMIT :limit"),
            {"limit": limit},
        ).scalars()
    )
    if not candidates:
        return
    if not conn.execute(
        sa.text("SELECT pg_try_advisory_xact_lock(hashtext('copilot-background-privacy'))")
    ).scalar_one():
        return
    conn.execute(sa.text("SET LOCAL lock_timeout=2000"))
    current = list(
        conn.execute(
            sa.text("SELECT b.job_id FROM copilot_background_runs b WHERE b.job_id=ANY(:jobs) AND " + predicate),
            {"jobs": candidates},
        ).scalars()
    )
    if current:
        scrub_bindings_on(conn, job_ids=current)


def lock_root_on(conn: Connection, session_id: str) -> None:
    lock_privacy_on(conn)
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": root_key(session_id)})


def lock_job_root_on(conn: Connection, job_id: str) -> None:
    lock_privacy_on(conn)
    parent = conn.execute(
        sa.text("SELECT parent_session_id FROM copilot_background_runs WHERE job_id=:j"), {"j": job_id}
    ).scalar()
    if parent is not None:
        lock_root_on(conn, parent)


def _binding_on(conn: Connection, job_id: str) -> dict[str, Any] | None:
    lock_job_root_on(conn, job_id)
    row = (
        conn.execute(sa.text("SELECT * FROM copilot_background_runs WHERE job_id=:j FOR UPDATE"), {"j": job_id})
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def mark_parent_stop_on(conn: Connection, session_id: str, turn_id: str, user_id: str) -> None:
    rows = (
        conn.execute(
            sa.text(
                "UPDATE copilot_background_runs SET stop_requested_at=COALESCE(stop_requested_at,now()) WHERE parent_session_id=:p AND parent_turn_id=:t RETURNING run_id"
            ),
            {"p": session_id, "t": turn_id},
        )
        .scalars()
        .all()
    )
    for run_id in rows:
        conn.execute(
            sa.text(
                "UPDATE agent_runs SET cancel_requested_at=COALESCE(cancel_requested_at,now()),cancel_requested_by=COALESCE(cancel_requested_by,:u) WHERE id=:r AND status IN ('queued','running')"
            ),
            {"r": run_id, "u": user_id},
        )


def children_pending_on(conn: Connection, session_id: str, turn_id: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM copilot_background_runs b LEFT JOIN agent_runs r ON r.id=b.run_id WHERE b.parent_session_id=:p AND b.parent_turn_id=:t AND b.stop_requested_at IS NOT NULL AND (r.id IS NULL OR (r.cancel_confirmed_at IS NULL AND NOT (r.status NOT IN ('queued','running') AND r.completion_verified_at IS NOT NULL))) LIMIT 1"
            ),
            {"p": session_id, "t": turn_id},
        ).first()
        is not None
    )


def _parent_on(conn: Connection, authority: dict[str, Any], *, admission: bool) -> dict[str, Any]:
    row = (
        conn.execute(
            sa.text(
                "SELECT s.*, a.owner_user_id, a.deleted_at, u.id AS actor_id, "
                "u.active AS actor_active FROM chat_sessions s JOIN agents a ON a.id=s.agent_id "
                "JOIN users u ON lower(u.email)=lower(s.user_email) WHERE s.id=:parent"
            ),
            {"parent": authority["parent_session_id"]},
        )
        .mappings()
        .first()
    )
    if authority.get("parent_executor_kind", "native") != "native":
        raise BackgroundRunRefused("background_parent_inactive")
    if row is None or any(
        (
            row["surface"] != "web",
            row["archived"],
            row["agent_thread"] not in (None, "main", "topic"),
            row["thread_closed_at"] is not None,
            row["profile"] is not None,
            row["profile_context"] is not None,
            row["channel_thread_id"] is not None,
            row["delegated_from"] is not None,
            row["delegation_depth"] not in (None, 0),
            row["origin"] not in (None, "session"),
            row["agent_id"] != authority["agent_id"],
            row["owner_user_id"] != authority["actor_user_id"],
            row["actor_id"] != authority["actor_user_id"],
            not row["actor_active"],
            row["deleted_at"] is not None,
        )
    ):
        raise BackgroundRunRefused("background_parent_inactive")
    turn = (
        conn.execute(
            sa.text("SELECT * FROM chat_turns WHERE chat_id=:parent AND turn_id=:turn"),
            {"parent": authority["parent_session_id"], "turn": authority["parent_turn_id"]},
        )
        .mappings()
        .first()
    )
    if turn is None or turn["stop_requested_at"] is not None or turn["outcome"] in ("stopped", "not_answered"):
        raise BackgroundRunRefused("background_parent_inactive")
    if admission:
        if str(authority.get("sandbox_id", "")).startswith("copilot-gateway:"):
            raise BackgroundRunRefused("background_parent_inactive")
        owner = (
            conn.execute(
                sa.text("SELECT * FROM chat_owner WHERE chat_id=:parent FOR UPDATE"),
                {"parent": authority["parent_session_id"]},
            )
            .mappings()
            .first()
        )
        if owner is None or any(
            (
                owner["owner_gateway"] != authority["owner_gateway"],
                owner["generation"] != authority["owner_generation"],
                owner["lease_expires_at"] <= datetime.now(UTC),
                owner["quiesce_generation"] is not None,
                row["sandbox_id"] != authority["sandbox_id"],
                row["runner_pid"] != authority["runner_pid"],
                row["relay_protocol_version"] not in (2, 3, 4),
                turn["generation"] != authority["owner_generation"],
                turn["sandbox_id"] != authority["sandbox_id"],
                turn["exec_state"] not in ("reserved", "delivered"),
                turn["outcome"] is not None,
            )
        ):
            raise BackgroundRunRefused("background_parent_inactive")
    return dict(row)


def _private_parent_audience() -> tuple[str, dict[str, Any]]:
    from src.repositories import chat_session_repo
    from src.source_access.session_audience import (
        AGENT_TO_AGENT_ORIGINS,
        _repository_legacy_surfaces,
        repository_origins,
    )
    from src.source_access.session_origin import _LEGACY_SLACK

    eligibility = chat_session_repo()._private_eligibility
    own = eligibility("cs", refused=True)
    orphan = eligibility("par", parent_clause=False, refused=True)
    audience = (
        own
        + " OR ("
        + eligibility("cs", parent_clause=False, refused=True)
        + " AND cs.delegation_depth <> 0 AND EXISTS (SELECT 1 FROM chat_sessions par WHERE par.id=cs.delegated_from AND par.private_since IS NULL AND par.delegated_from IS NULL AND par.delegation_depth=0 AND "
        + orphan
        + "))"
    ).replace(":uid", "actor.id")
    return audience, {
        "allowed": repository_origins(),
        "legacy_surfaces": _repository_legacy_surfaces(),
        "legacy_slack": _LEGACY_SLACK,
        "refused": sorted(AGENT_TO_AGENT_ORIGINS),
    }


class CopilotBackgroundRunsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def root_key(session_id: str) -> str:
        return root_key(session_id)

    def _one(self, where: str, params: dict[str, Any]) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM copilot_background_runs WHERE " + where), params).mappings().first()
            )
        return dict(row) if row else None

    def get_for_job(self, job_id: str) -> dict[str, Any] | None:
        return self._one("job_id=:id", {"id": job_id})

    def get_for_run(self, run_id: str) -> dict[str, Any] | None:
        return self._one("run_id=:id", {"id": run_id})

    def has_updatable_run(self, parent_session_id: str) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(_updatable_run_query(), {"parent": parent_session_id}).first() is not None

    def get_for_session(self, session_id: str) -> dict[str, Any] | None:
        row = self._one(
            "current_session_id=:id OR session_ids @> CAST(:needle AS jsonb) OR session_ids @> CAST(:receipt AS jsonb) "
            "OR job_id IN (SELECT job_id FROM agent_job_bindings WHERE chat_id=:id)",
            {
                "id": session_id,
                "needle": json.dumps([session_id]),
                "receipt": json.dumps(["deleted-session:" + hashlib.sha256(session_id.encode()).hexdigest()]),
            },
        )
        if row is not None:
            row["requested_session_id"] = session_id
        return row

    def receipt(self, parent: str, turn: str, invocation: str, digest: str) -> dict[str, Any] | None:
        row = self._one("parent_session_id=:p AND parent_turn_id=:t", {"p": parent, "t": turn})
        if row and (row["invocation_id"] != invocation or row["goal_digest"] != digest):
            raise BackgroundRunRefused("background_invocation_conflict")
        return row

    def bind_on(
        self,
        conn: Connection,
        job: dict[str, Any],
        authority: dict[str, Any],
        invocation: str,
        digest: str,
        limits: dict,
    ) -> None:
        lock_root_on(conn, authority["parent_session_id"])
        _parent_on(conn, authority, admission=True)
        existing = conn.execute(
            sa.text("SELECT 1 FROM copilot_background_runs WHERE parent_session_id=:p AND parent_turn_id=:t"),
            {"p": authority["parent_session_id"], "t": authority["parent_turn_id"]},
        ).first()
        if existing is not None:
            raise BackgroundRunRefused("background_invocation_conflict")
        active = conn.execute(
            sa.text(
                "SELECT 1 FROM copilot_background_runs b JOIN jobs j ON j.id=b.job_id WHERE b.parent_session_id=:p AND j.status IN ('queued','running') LIMIT 1"
            ),
            {"p": authority["parent_session_id"]},
        ).first()
        if active is not None:
            raise BackgroundRunRefused("background_already_running")
        fields = {
            k: authority[k]
            for k in (
                "parent_session_id",
                "parent_turn_id",
                "actor_user_id",
                "agent_id",
                "owner_gateway",
                "owner_generation",
                "sandbox_id",
                "runner_pid",
            )
        }
        conn.execute(
            sa.text(
                "INSERT INTO copilot_background_runs(job_id,run_id,parent_session_id,parent_turn_id,actor_user_id,agent_id,invocation_id,goal_digest,owner_gateway,owner_generation,sandbox_id,runner_pid,parent_executor_kind,limits) VALUES (:job_id,:run_id,:parent_session_id,:parent_turn_id,:actor_user_id,:agent_id,:invocation_id,:goal_digest,:owner_gateway,:owner_generation,:sandbox_id,:runner_pid,:parent_executor_kind,CAST(:limits AS jsonb))"
            ),
            {
                **fields,
                "parent_executor_kind": authority.get("parent_executor_kind", "native"),
                "job_id": job["id"],
                "run_id": job["run_id"],
                "invocation_id": invocation,
                "goal_digest": digest,
                "limits": json.dumps(limits),
            },
        )

    def hold_root(self, binding: dict[str, Any], idle_timeout_ms: int = 60000) -> BackgroundRootClaim:
        conn = self._engine.connect()
        tx = conn.begin()
        try:
            conn.execute(sa.text("SET LOCAL lock_timeout=2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout=2000"))
            conn.execute(sa.text(f"SET LOCAL idle_in_transaction_session_timeout={int(idle_timeout_ms)}"))
            row = _binding_on(conn, binding["job_id"])
            if row is None or row["run_id"] != binding["run_id"]:
                raise BackgroundRunRefused("background_binding_changed")
            _parent_on(conn, dict(row), admission=False)
            if binding.get("requested_session_id", row["current_session_id"]) != row["current_session_id"]:
                raise BackgroundRunRefused("background_binding_changed")
            active = conn.execute(
                sa.text(
                    "SELECT 1 FROM jobs j JOIN agent_runs r ON r.id=:r AND r.job_id=j.id WHERE j.id=:j AND j.status='running' AND r.status IN ('queued','running') AND r.cancel_requested_at IS NULL"
                ),
                {"j": row["job_id"], "r": row["run_id"]},
            ).first()
            if active is None:
                raise BackgroundRunRefused("background_child_inactive")
            if row["stop_requested_at"] is not None:
                raise BackgroundRunRefused("background_stopped")
            return BackgroundRootClaim(conn, tx, dict(row))
        except BaseException:
            tx.rollback()
            conn.close()
            raise

    def hold_parent_root(self, session_id: str, idle_timeout_ms: int = 60000) -> BackgroundRootClaim:
        conn = self._engine.connect()
        tx = conn.begin()
        try:
            conn.execute(sa.text("SET LOCAL lock_timeout=2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout=2000"))
            conn.execute(sa.text(f"SET LOCAL idle_in_transaction_session_timeout={int(idle_timeout_ms)}"))
            lock_root_on(conn, session_id)
            return BackgroundRootClaim(conn, tx, {"parent_session_id": session_id})
        except BaseException:
            tx.rollback()
            conn.close()
            raise

    def active_root_budgets(self, session_id: str) -> list[float]:
        with self._engine.connect() as conn:
            limits = (
                conn.execute(
                    sa.text(
                        "SELECT b.limits FROM copilot_background_runs b JOIN jobs j ON j.id=b.job_id WHERE b.parent_session_id=:p AND j.status IN ('queued','running')"
                    ),
                    {"p": session_id},
                )
                .scalars()
                .all()
            )
        return [float(v["root_budget_usd"]) for v in limits if v.get("root_budget_usd") is not None]

    def bind_session(self, job_id: str, session_id: str) -> None:
        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None:
                return
            parent = _parent_on(conn, binding, admission=False)
            dispatchable = conn.execute(
                sa.text(
                    "SELECT 1 FROM jobs j JOIN agent_job_bindings b ON b.job_id=j.id JOIN agent_runs r ON r.id=b.run_id WHERE j.id=:j AND j.status='running' AND j.lease_expires_at>now() AND b.state='not_started' AND r.cancel_requested_at IS NULL AND r.status IN ('queued','running')"
                ),
                {"j": job_id},
            ).first()
            if dispatchable is None:
                raise BackgroundRunRefused("background_child_inactive")
            row = binding
            child = (
                conn.execute(sa.text("SELECT * FROM chat_sessions WHERE id=:s FOR UPDATE"), {"s": session_id})
                .mappings()
                .first()
            )
            if (
                row["stop_requested_at"] is not None
                or child is None
                or child["surface"] != "api"
                or child["agent_id"] != binding["agent_id"]
                or child["message_count"] != 0
                or child["user_email"].lower() != parent["user_email"].lower()
                or child["archived"]
                or child["profile"] is not None
                or child["delegated_from"] is not None
            ):
                raise BackgroundRunRefused("background_child_invalid")
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET delegated_from=:p,delegation_depth=1,private_since=:private,"
                    "knowledge_repository_touched_at=:repository,memory_off=:memory WHERE id=:s"
                ),
                {
                    "p": binding["parent_session_id"],
                    "private": parent["private_since"],
                    "repository": parent["knowledge_repository_touched_at"],
                    "memory": parent["memory_off"],
                    "s": session_id,
                },
            )
            ids = list(row["session_ids"])
            if session_id not in ids:
                ids.append(session_id)
            if len(ids) > 32:
                raise BackgroundRunRefused("background_retry_limit")
            conn.execute(
                sa.text(
                    "UPDATE copilot_background_runs SET current_session_id=:s,session_ids=CAST(:ids AS jsonb) WHERE job_id=:j"
                ),
                {"s": session_id, "ids": json.dumps(ids), "j": job_id},
            )

    def dispatch_prompt(self, job_id: str, session_id: str, turn_id: str, prompt: str) -> str:
        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None:
                return prompt
            _parent_on(conn, binding, admission=False)
            row = binding
            if row["current_session_id"] != session_id or row["stop_requested_at"] is not None:
                raise BackgroundRunRefused("background_child_invalid")
            updates = list(row["updates"])
            accepted = []
            for update in updates:
                if update["phase"] in ("queued", "pending") and update["state"] == "requested":
                    update.update(phase="initial_prompt", session_id=session_id, turn_id=turn_id)
                    accepted.append(update["text"])
            conn.execute(
                sa.text("UPDATE copilot_background_runs SET updates=CAST(:updates AS jsonb) WHERE job_id=:j"),
                {"updates": json.dumps(updates), "j": job_id},
            )
        return _updated_prompt(prompt, accepted)

    def add_update(
        self,
        authority: dict[str, Any],
        receipt_id: str,
        text: str,
        *,
        authorize_ticket: Any = None,
        max_prompt_chars: int | None = None,
    ) -> dict[str, Any]:
        digest = hashlib.sha256(text.encode()).hexdigest()
        if authorize_ticket is not None:
            ticket = authorize_ticket()
            if ticket.get("session_id") != authority["parent_session_id"] or ticket.get("scope") != "main":
                raise BackgroundRunRefused("background_parent_inactive")
        with self._engine.begin() as conn:
            lock_root_on(conn, authority["parent_session_id"])
            _parent_on(conn, authority, admission=True)
            row = (
                conn.execute(
                    _updatable_run_query(for_update=True),
                    {
                        "parent": authority["parent_session_id"],
                        "agent": authority["agent_id"],
                        "actor": authority["actor_user_id"],
                    },
                )
                .mappings()
                .first()
            )
            if row is None:
                raise BackgroundRunRefused("background_too_late")
            updates = list(row["updates"])
            for update in updates:
                if update["update_id"] == receipt_id:
                    if update["digest"] != digest or update["parent_turn_id"] != authority["parent_turn_id"]:
                        raise BackgroundRunRefused("background_update_conflict")
                    return {**update, "run_id": row["run_id"], "job_id": row["job_id"]}
            if len(updates) >= 32:
                raise BackgroundRunRefused("background_update_limit")
            update = {
                "update_id": receipt_id,
                "digest": digest,
                "text": text,
                "parent_turn_id": authority["parent_turn_id"],
                "state": "requested",
                "phase": "queued" if row["current_session_id"] is None else "pending",
            }
            updates.append(update)
            if len(json.dumps(updates).encode()) > 120000:
                raise BackgroundRunRefused("background_update_limit")
            pending = [u["text"] for u in updates if u["phase"] in ("queued", "pending") and u["state"] == "requested"]
            if max_prompt_chars is not None:
                payload = conn.execute(
                    sa.text("SELECT payload_json FROM jobs WHERE id=:j"), {"j": row["job_id"]}
                ).scalar_one()
                if len(_updated_prompt(json.loads(payload)["prompt"], pending)) > max_prompt_chars:
                    raise BackgroundRunRefused("background_update_limit")
            conn.execute(
                sa.text("UPDATE copilot_background_runs SET updates=CAST(:u AS jsonb) WHERE job_id=:j"),
                {"u": json.dumps(updates), "j": row["job_id"]},
            )
            return {**update, "run_id": row["run_id"], "job_id": row["job_id"]}

    def claim_update(
        self, job_id: str, update_id: str, session_id: str, turn_id: str, owner_generation: int
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None:
                return None
            _parent_on(conn, binding, admission=False)
            row = binding
            active = conn.execute(
                sa.text(
                    "SELECT b.turn_id FROM agent_job_bindings b JOIN agent_runs r ON r.id=b.run_id WHERE b.job_id=:j AND b.chat_id=:s AND b.turn_id=:t AND b.state IN ('dispatching','running') AND r.cancel_requested_at IS NULL AND r.status IN ('queued','running')"
                ),
                {"j": job_id, "s": session_id, "t": turn_id},
            ).first()
            if row["stop_requested_at"] is not None or row["current_session_id"] != session_id or active is None:
                return None
            updates = list(row["updates"])
            update = next((u for u in updates if u["update_id"] == update_id), None)
            if update is None or update["state"] != "requested" or update["phase"] not in ("queued", "pending"):
                return None
            _parent_on(conn, {**dict(row), "parent_turn_id": update["parent_turn_id"]}, admission=False)
            update.update(
                phase="native_attempt",
                state="unconfirmed",
                session_id=session_id,
                turn_id=turn_id,
                owner_generation=owner_generation,
                attempted_at=datetime.now(UTC).isoformat(),
            )
            conn.execute(
                sa.text("UPDATE copilot_background_runs SET updates=CAST(:u AS jsonb) WHERE job_id=:j"),
                {"u": json.dumps(updates), "j": job_id},
            )
            return dict(update)

    def settle_initial_updates(self, job_id: str, session_id: str, turn_id: str, state: str) -> None:
        if state not in ("delivered", "unconfirmed"):
            return
        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None:
                return
            row = binding["updates"]
            updates = list(row)
            for update in updates:
                if (
                    update["phase"] == "initial_prompt"
                    and update["state"] in ("requested", "unconfirmed")
                    and update.get("session_id") == session_id
                    and update.get("turn_id") == turn_id
                ):
                    update["state"] = state
                    update.pop("reason", None)
            conn.execute(
                sa.text("UPDATE copilot_background_runs SET updates=CAST(:u AS jsonb) WHERE job_id=:j"),
                {"u": json.dumps(updates), "j": job_id},
            )

    def reconcile_updates(self, job_id: str) -> None:
        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None or not any(u["state"] == "requested" for u in binding["updates"]):
                return
            row = (
                conn.execute(
                    sa.text(
                        "SELECT b.updates,j.status FROM copilot_background_runs b LEFT JOIN jobs j ON j.id=b.job_id WHERE b.job_id=:j FOR UPDATE OF b"
                    ),
                    {"j": job_id},
                )
                .mappings()
                .one()
            )
            if row["status"] in ("queued", "running"):
                return
            updates = list(row["updates"])
            for update in updates:
                if update["state"] != "requested":
                    continue
                if update["phase"] in ("queued", "pending"):
                    update.update(state="rejected", reason="too_late")
                elif update["phase"] == "initial_prompt":
                    update.update(state="unconfirmed", reason="delivery_unconfirmed")
            conn.execute(
                sa.text("UPDATE copilot_background_runs SET updates=CAST(:u AS jsonb) WHERE job_id=:j"),
                {"u": json.dumps(updates), "j": job_id},
            )

    def verify_update_on(
        self, conn: Connection, binding: dict[str, Any], update_id: str, session_id: str, turn_id: str, generation: int
    ) -> None:
        update = next((u for u in binding["updates"] if u["update_id"] == update_id), None)
        if (
            update is None
            or update["phase"] != "native_attempt"
            or update["state"] != "unconfirmed"
            or (update.get("session_id"), update.get("turn_id"), update.get("owner_generation"))
            != (session_id, turn_id, generation)
        ):
            raise BackgroundRunRefused("background_update_changed")
        _parent_on(conn, {**binding, "parent_turn_id": update["parent_turn_id"]}, admission=False)

    def list_for_parent(self, session_id: str, actor_id: str, agent_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT r.* FROM copilot_background_runs b JOIN agent_runs r ON r.id=b.run_id WHERE b.parent_session_id=:p AND b.actor_user_id=:u AND b.agent_id=:a ORDER BY b.created_at DESC LIMIT 20"
                    ),
                    {"p": session_id, "u": actor_id, "a": agent_id},
                ).mappings()
            ]

    def receipt_bindings_for_runs(self, run_ids: Sequence[str], agent_id: str, user_email: str) -> list[dict[str, Any]]:
        if not run_ids:
            return []
        audience, params = _private_parent_audience()
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT b.run_id,b.updates,j.status AS job_status,COALESCE(receipts.steering_receipts,'{}'::jsonb) AS steering_receipts "
                        "FROM copilot_background_runs b JOIN users actor ON actor.id=b.actor_user_id "
                        "JOIN agents a ON a.id=b.agent_id AND a.owner_user_id=actor.id "
                        "JOIN chat_sessions cs ON cs.id=b.parent_session_id AND cs.agent_id=a.id "
                        "LEFT JOIN jobs j ON j.id=b.job_id "
                        "LEFT JOIN LATERAL (SELECT jsonb_object_agg(upd.value->>'update_id',jsonb_build_object('parts',m.parts,'client_msg_id',m.client_msg_id,'turn_id',m.turn_id)) AS steering_receipts "
                        "FROM jsonb_array_elements(b.updates) upd(value) JOIN chat_messages m ON m.session_id=upd.value->>'session_id' "
                        "AND m.client_msg_id='steer:' || (upd.value->>'update_id') AND m.role='user') receipts ON TRUE "
                        "WHERE b.run_id=ANY(:runs) AND b.agent_id=:agent AND actor.active=TRUE AND a.deleted_at IS NULL "
                        "AND lower(actor.email)=lower(:email) AND lower(cs.user_email)=lower(actor.email) AND ("
                        + audience
                        + ")"
                    ),
                    {
                        "runs": list(dict.fromkeys(run_ids)),
                        "agent": agent_id,
                        "email": user_email,
                        **params,
                    },
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def existing_result_run_ids(self, run_ids: Sequence[str]) -> frozenset[str]:
        if not run_ids:
            return frozenset()
        audience, params = _private_parent_audience()
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT b.run_id FROM copilot_background_runs b "
                        "JOIN users actor ON actor.id=b.actor_user_id AND actor.active=TRUE "
                        "JOIN agents a ON a.id=b.agent_id AND a.owner_user_id=actor.id AND a.deleted_at IS NULL "
                        "JOIN agent_runs r ON r.id=b.run_id AND r.job_id=b.job_id AND r.agent_id=a.id AND r.owner_user_id=actor.id "
                        "AND r.status IN ('queued','running') AND r.cancel_requested_at IS NULL "
                        "JOIN chat_sessions cs ON cs.id=b.parent_session_id AND cs.agent_id=a.id AND lower(cs.user_email)=lower(actor.email) "
                        "JOIN chat_turns t ON t.chat_id=cs.id AND t.turn_id=b.parent_turn_id "
                        "WHERE b.run_id=ANY(:runs) AND b.parent_executor_kind='native' "
                        "AND cs.surface='web' AND cs.archived IS NOT TRUE "
                        "AND (cs.agent_thread IS NULL OR cs.agent_thread IN ('main','topic')) AND cs.thread_closed_at IS NULL "
                        "AND cs.profile IS NULL AND cs.profile_context IS NULL AND cs.channel_thread_id IS NULL "
                        "AND cs.delegated_from IS NULL AND (cs.delegation_depth IS NULL OR cs.delegation_depth=0) "
                        "AND (cs.origin IS NULL OR cs.origin='session') AND t.stop_requested_at IS NULL "
                        "AND (t.outcome IS NULL OR t.outcome NOT IN ('stopped','not_answered')) AND (" + audience + ")"
                    ),
                    {**params, "runs": list(dict.fromkeys(run_ids))},
                )
                .scalars()
                .all()
            )
        return frozenset(rows)

    def cost_sessions(self, parent_session_id: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT session_ids FROM copilot_background_runs WHERE parent_session_id=:p"),
                    {"p": parent_session_id},
                )
                .scalars()
                .all()
            )
        return sorted({parent_session_id, *[s for ids in rows for s in ids]})

    def stopped_children(self, parent: str, turn: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT b.* FROM copilot_background_runs b WHERE b.parent_session_id=:p AND b.parent_turn_id=:t AND b.stop_requested_at IS NOT NULL"
                    ),
                    {"p": parent, "t": turn},
                ).mappings()
            ]

    def validate_result_parent(self, binding: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            current = _binding_on(conn, binding["job_id"])
            if current is None or current["run_id"] != binding["run_id"]:
                raise BackgroundRunRefused("background_binding_changed")
            _parent_on(conn, current, admission=False)

    def append_bound_result(self, job_id: str, retry_here: bool = True) -> dict[str, Any] | None:
        from app.chat.outside_observer import outside_content_checks_on
        from app.chat.outside_values import extract_from_text, value_hash
        from src.repositories import chat_outside_content_repo

        delivered = self._append_bound_result(job_id, retry_here)
        if delivered is None:
            return None
        content = str(delivered.pop("content", "") or "")
        if not outside_content_checks_on():
            return delivered
        now = datetime.now(UTC)
        outside = chat_outside_content_repo()
        outside.mark(
            session_id=delivered["session_id"],
            source_kind="background_run",
            source_label=delivered["run_id"],
            turn_id=None,
            now=now,
        )
        rows = [
            (value_hash(value), value.kind, "background_run", delivered["run_id"])
            for value in extract_from_text(content)
        ]
        outside.add_values(delivered["session_id"], rows, now)
        return delivered

    def _append_bound_result(self, job_id: str, retry_here: bool = True) -> dict[str, Any] | None:
        from src.repositories import agent_conversation_repo
        from src.repositories.chat_messages_pg import insert_message_on

        with self._engine.begin() as conn:
            binding = _binding_on(conn, job_id)
            if binding is None:
                return None
            parent = _parent_on(conn, binding, admission=False)
            row = (
                conn.execute(
                    sa.text(
                        "SELECT j.status,j.payload_json,j.error,r.status AS run_status,r.error_code FROM jobs j JOIN agent_runs r ON r.id=:r AND r.job_id=j.id WHERE j.id=:j"
                    ),
                    {"j": job_id, "r": binding["run_id"]},
                )
                .mappings()
                .first()
            )
            if row is None or row["status"] not in ("done", "failed"):
                raise BackgroundRunRefused("background_result_not_terminal")
            payload = json.loads(row["payload_json"]) if isinstance(row["payload_json"], str) else row["payload_json"]
            outcome = payload.get("result") or _failed_job_denials(row["error"])
            answer = outcome.get("answer")
            content = (
                answer
                if isinstance(answer, str) and answer.strip()
                else "The background task was stopped."
                if row["run_status"] == "cancelled"
                else (BUDGET_RETRY_QUESTION if retry_here else BUDGET_EXHAUSTED_NOTE)
                if row["error_code"] == "run_budget_exhausted"
                else "The background task ended without a verified result. Open the run details for its status."
            )
            content = content[:60000] + _denied_step_note(outcome)
            key = "agent_post:run:" + binding["run_id"] + ":background-result-v1"
            parts = [{"type": "text", "text": content, "background_run_result": {"v": 1, "run_id": binding["run_id"]}}]
            parent_id = binding["parent_session_id"]
            if parent["agent_thread"] is not None:
                posted = agent_conversation_repo().append_agent_post(
                    conn,
                    session_id=parent_id,
                    content=content,
                    client_msg_id=key,
                    parts=parts,
                    model=binding["limits"]["model"],
                )
                return {
                    "session_id": parent_id,
                    "message_id": posted.message.id,
                    "created": posted.created,
                    "run_id": binding["run_id"],
                    "content": content,
                }
            conn.execute(sa.text("SELECT id FROM chat_sessions WHERE id=:p FOR UPDATE"), {"p": parent_id})
            existing = conn.execute(
                sa.text("SELECT id FROM chat_messages WHERE session_id=:p AND client_msg_id=:k"),
                {"p": parent_id, "k": key},
            ).scalar()
            if existing is not None:
                return {
                    "session_id": parent_id,
                    "message_id": existing,
                    "created": False,
                    "run_id": binding["run_id"],
                    "content": content,
                }
            message_id = "msg_" + secrets.token_hex(6)
            now = conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
            insert_message_on(
                conn,
                msg_id=message_id,
                now=now,
                session_id=parent_id,
                role="assistant",
                content=content,
                tool_calls=None,
                parts=parts,
                tokens_in=None,
                tokens_out=None,
                cache_read_tokens=None,
                cache_creation_tokens=None,
                llm_calls=None,
                llm_duration_ms=None,
                llm_ttfb_ms=None,
                model=binding["limits"]["model"],
                sender_email=None,
                turn_id=None,
                client_msg_id=key,
            )
            conn.execute(
                sa.text("UPDATE chat_sessions SET thread_agent_post_seq=thread_agent_post_seq+1 WHERE id=:p"),
                {"p": parent_id},
            )
            return {
                "session_id": parent_id,
                "message_id": message_id,
                "created": True,
                "run_id": binding["run_id"],
                "content": content,
            }

    def unseen_results(self, parent_session_id: str) -> list[Any]:
        from src.repositories.agent_conversations_pg import _to_message

        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT m.* FROM chat_messages m JOIN chat_sessions s ON s.id=m.session_id JOIN copilot_background_runs b ON b.parent_session_id=m.session_id AND m.client_msg_id=:prefix||b.run_id||:suffix WHERE s.id=:p AND s.agent_thread IS NULL AND (m.created_at,m.id)>(COALESCE(s.thread_posts_consumed_at,'-infinity'::timestamptz),COALESCE(s.thread_posts_consumed_id,'')) ORDER BY m.created_at,m.id LIMIT 10"
                    ),
                    {"p": parent_session_id, "prefix": "agent_post:run:", "suffix": ":background-result-v1"},
                )
                .mappings()
                .all()
            )
        return [_to_message(r) for r in rows]

    def consume_results(self, parent: str, at: datetime, message_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_posts_consumed_at=:at,thread_posts_consumed_id=:m WHERE id=:p AND agent_thread IS NULL AND EXISTS(SELECT 1 FROM copilot_background_runs b WHERE b.parent_session_id=:p) AND (:at,:m)>(COALESCE(thread_posts_consumed_at,'-infinity'::timestamptz),COALESCE(thread_posts_consumed_id,''))"
                ),
                {"p": parent, "at": at, "m": message_id},
            )
