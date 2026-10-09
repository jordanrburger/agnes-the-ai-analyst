from __future__ import annotations

import threading
from typing import Any

from src.repositories.chat_turns_pg import (
    FINALIZE_ALREADY,
    FINALIZE_APPLIED,
    FINALIZE_FENCED,
    FINALIZE_UNTRACKED,
    RESERVATION_FENCED,
    RESERVATION_OK,
    RESERVATION_OPEN_TURN,
    RESERVATION_QUIESCING,
    RESERVATION_UNTRACKED,
    Finalized,
    RecoveredTurn,
    Reservation,
)

_RANK = {"unknown": 0, "unverified": 1, "verified": 2}


class FakeTurnsRepo:
    def __init__(self, sessions: Any) -> None:
        self.sessions = sessions
        self.lock = threading.RLock()
        self.owners: dict[str, dict[str, Any]] = {}
        self.turns: dict[tuple[str, str], dict[str, Any]] = {}
        self.messages: list[dict[str, Any]] = []
        self.calls: list[str] = []

    def turn(self, chat_id: str, turn_id: str) -> dict[str, Any]:
        return self.turns[(chat_id, turn_id)]

    def rows_for(self, chat_id: str) -> list[dict[str, Any]]:
        return sorted((t for (c, _), t in self.turns.items() if c == chat_id), key=lambda t: t["seq"])

    def acquire_owner(self, chat_id, gateway, lease_seconds):
        self.calls.append("acquire_owner")
        with self.lock:
            row = self.owners.get(chat_id)
            if row is None:
                self.owners[chat_id] = {
                    "chat_id": chat_id,
                    "owner_gateway": gateway,
                    "generation": 1,
                    "lease_live": True,
                    "quiesce_generation": None,
                    "quiesce_sandbox_id": None,
                }
                return 1
            if row["owner_gateway"] == gateway or not row["lease_live"]:
                row.update(owner_gateway=gateway, generation=row["generation"] + 1, lease_live=True)
                return row["generation"]
            return None

    def _held(self, chat_id, gateway, generation):
        row = self.owners.get(chat_id)
        held = row is not None and row["owner_gateway"] == gateway and row["generation"] == generation
        return row if held else None

    def renew_owner(self, chat_id, gateway, generation, lease_seconds):
        self.calls.append("renew_owner")
        with self.lock:
            row = self._held(chat_id, gateway, generation)
            if row is None:
                return False
            row["lease_live"] = True
            return True

    def release_owner(self, chat_id, gateway, generation):
        self.calls.append("release_owner")
        with self.lock:
            row = self._held(chat_id, gateway, generation)
            if row is None:
                return False
            row["lease_live"] = False
            return True

    def get_owner(self, chat_id):
        self.calls.append("get_owner")
        with self.lock:
            row = self.owners.get(chat_id)
            return dict(row) if row is not None else None

    def begin_quiesce(self, chat_id, gateway, generation, sandbox_id):
        self.calls.append("begin_quiesce")
        with self.lock:
            row = self._held(chat_id, gateway, generation)
            if row is None or not row["lease_live"]:
                return False
            row.update(quiesce_generation=generation, quiesce_sandbox_id=sandbox_id)
            return True

    def reserve_turn(self, chat_id, turn_id, gateway, generation, sandbox_id, user_email, lease_seconds):
        self.calls.append("reserve_turn")
        with self.lock:
            row = self._held(chat_id, gateway, generation)
            if row is None:
                return Reservation(RESERVATION_FENCED)
            if row["quiesce_generation"] is not None:
                return Reservation(RESERVATION_QUIESCING)
            row["lease_live"] = True
            seq = max((t["seq"] for (c, _), t in self.turns.items() if c == chat_id), default=0) + 1
            existing = self.turns.get((chat_id, turn_id))
            if existing is not None:
                if existing["outcome"] is None and existing["exec_state"] in ("reserved", "delivered", "ambiguous"):
                    return Reservation(RESERVATION_OPEN_TURN)
                return Reservation(RESERVATION_UNTRACKED)
            self.turns[(chat_id, turn_id)] = {
                "chat_id": chat_id,
                "turn_id": turn_id,
                "seq": seq,
                "generation": generation,
                "sandbox_id": sandbox_id,
                "user_email": user_email,
                "exec_state": "reserved",
                "outcome": None,
                "outcome_reason": None,
                "assistant_message_id": None,
                "evidence": "unknown",
                "evidence_source": None,
            }
            return Reservation(RESERVATION_OK, seq)

    def _live_turn(self, chat_id, turn_id, owner, generation):
        if self._held(chat_id, owner, generation) is None:
            return None
        turn = self.turns.get((chat_id, turn_id))
        return turn if turn is not None and turn["generation"] == generation else None

    @staticmethod
    def _raise(turn, level, source):
        if _RANK[turn["evidence"]] < _RANK[level]:
            turn["evidence"] = level
            turn["evidence_source"] = source

    def mark_delivered(self, chat_id, turn_id, owner, generation):
        self.calls.append("mark_delivered")
        with self.lock:
            turn = self._live_turn(chat_id, turn_id, owner, generation)
            if turn is None or turn["exec_state"] != "reserved":
                return False
            turn["exec_state"] = "delivered"
            return True

    def mark_ambiguous(self, chat_id, turn_id, owner, generation):
        self.calls.append("mark_ambiguous")
        with self.lock:
            turn = self._live_turn(chat_id, turn_id, owner, generation)
            if turn is None or turn["exec_state"] not in ("reserved", "delivered"):
                return False
            turn["exec_state"] = "ambiguous"
            return True

    def settle_not_submitted(self, chat_id, turn_id, owner, generation):
        self.calls.append("settle_not_submitted")
        with self.lock:
            turn = self._live_turn(chat_id, turn_id, owner, generation)
            if turn is None or turn["exec_state"] != "reserved" or turn["outcome"] is not None:
                return False
            turn.update(outcome="not_answered", outcome_reason="delivery_failed")
            self._raise(turn, "verified", "not_submitted")
            return True

    def record_done(self, chat_id, turn_id, owner, generation, *, evidence, evidence_source, failure_reason):
        self.calls.append("record_done")
        with self.lock:
            turn = self._live_turn(chat_id, turn_id, owner, generation)
            if turn is None or turn["exec_state"] == "ended":
                return False
            if turn["exec_state"] != "quiesced":
                turn["exec_state"] = "ended"
            if turn["outcome"] is None and failure_reason is not None:
                turn.update(outcome="failed", outcome_reason=failure_reason)
            self._raise(turn, evidence, evidence_source)
            return True

    def finalize_outcome(self, chat_id, turn_id, owner, generation, *, outcome, reason, message):
        self.calls.append("finalize_outcome")
        with self.lock:
            if self._held(chat_id, owner, generation) is None:
                return Finalized(FINALIZE_FENCED)
            turn = self.turns.get((chat_id, turn_id))
            if turn is None or turn["generation"] != generation:
                return Finalized(FINALIZE_UNTRACKED)
            if turn["outcome"] is not None:
                return Finalized(FINALIZE_ALREADY, turn["assistant_message_id"])
            message_id = None
            if message is not None:
                message_id = f"msg_{len(self.messages) + 1}"
                self.messages.append({"id": message_id, "chat_id": chat_id, "turn_id": turn_id, **message})
                self._mirror(chat_id, turn_id, message)
            turn.update(outcome=outcome, outcome_reason=reason, assistant_message_id=message_id)
            return Finalized(FINALIZE_APPLIED, message_id)

    def _mirror(self, chat_id, turn_id, message):
        if self.sessions is None:
            return
        self.sessions.append_message(
            session_id=chat_id,
            role="assistant",
            content=message.get("content") or "",
            tool_calls=message.get("tool_calls"),
            parts=message.get("parts"),
            turn_id=turn_id,
        )

    def find_abandoned(self, chat_id, below_generation):
        self.calls.append("find_abandoned")
        return self._groups(chat_id, lambda t: t["generation"] < below_generation)

    def open_turn_sandboxes(self, chat_id, generation):
        self.calls.append("open_turn_sandboxes")
        return self._groups(chat_id, lambda t: t["generation"] <= generation)

    def _groups(self, chat_id, keep):
        with self.lock:
            groups: dict[Any, dict[str, Any]] = {}
            for turn in self.rows_for(chat_id):
                finished = turn["exec_state"] in ("ended", "quiesced") and turn["outcome"] is not None
                if finished or not keep(turn):
                    continue
                group = groups.setdefault(
                    turn["sandbox_id"],
                    {"sandbox_id": turn["sandbox_id"], "max_generation": 0, "first_seq": turn["seq"]},
                )
                group["max_generation"] = max(group["max_generation"], turn["generation"])
            return list(groups.values())

    def recover(
        self, chat_id, gateway, generation, sandbox_id, max_turn_generation, *, verified, reason, partials=None, clear_flag=True
    ):
        self.calls.append("recover")
        with self.lock:
            row = self._held(chat_id, gateway, generation)
            authorized = (
                row is not None
                and row["lease_live"]
                and row["quiesce_generation"] == generation
                and row["quiesce_sandbox_id"] == sandbox_id
            )
            if not authorized:
                return None
            level = "verified" if verified else "unverified"
            source = "verified_termination" if verified else "unverified_recovery"
            recovered = []
            for turn in self.rows_for(chat_id):
                matches = (
                    turn["generation"] <= max_turn_generation
                    and turn["sandbox_id"] == sandbox_id
                    and (turn["exec_state"] != "ended" or turn["outcome"] is None)
                )
                if not matches:
                    continue
                turn_reason = "delivery_uncertain" if turn["exec_state"] == "ambiguous" else reason
                was_ended = turn["exec_state"] == "ended"
                if not was_ended:
                    turn["exec_state"] = "quiesced"
                self._raise(turn, level, source)
                if turn["outcome"] is not None:
                    recovered.append(RecoveredTurn(turn["turn_id"], False, None, None))
                    continue
                message_id = f"msg_{len(self.messages) + 1}"
                self.messages.append(
                    {
                        "id": message_id,
                        "chat_id": chat_id,
                        "turn_id": turn["turn_id"],
                        "content": "",
                        "tool_calls": [{"interrupted": True, "reason": turn_reason}],
                        **((partials or {}).get(turn["turn_id"]) or {}),
                    }
                )
                self._mirror(chat_id, turn["turn_id"], self.messages[-1])
                turn.update(
                    outcome="failed" if was_ended else "interrupted",
                    outcome_reason=turn_reason,
                    assistant_message_id=message_id,
                )
                recovered.append(RecoveredTurn(turn["turn_id"], True, message_id, "failed" if was_ended else "interrupted"))
            if clear_flag:
                row.update(quiesce_generation=None, quiesce_sandbox_id=None)
            if sandbox_id is not None:
                session = self.sessions.get_session(chat_id)
                if session is not None and session.sandbox_id == sandbox_id:
                    self.sessions.clear_sandbox_ref(chat_id)
            return recovered

    def fail_unanswered(self, chat_id, turn_id, owner, generation, reason):
        self.calls.append("fail_unanswered")
        with self.lock:
            turn = self._live_turn(chat_id, turn_id, owner, generation)
            if turn is None or turn["outcome"] is not None:
                return False
            turn.update(outcome="failed", outcome_reason=reason)
            return True

    def clear_session_refs(self, chat_id, owner, generation):
        self.calls.append("clear_session_refs")
        with self.lock:
            if self._held(chat_id, owner, generation) is None:
                return False
            self.sessions.clear_sandbox_ref(chat_id)
            return True

    def list_turns(self, chat_id, turn_ids, limit=50):
        self.calls.append("list_turns")
        with self.lock:
            return [
                dict(t)
                for t in self.rows_for(chat_id)
                if t["turn_id"] in turn_ids
                or t["outcome"] is None
                or t["exec_state"] in ("reserved", "delivered", "ambiguous")
            ][:limit]

    def get_turn(self, chat_id, turn_id):
        self.calls.append("get_turn")
        with self.lock:
            turn = self.turns.get((chat_id, turn_id))
            return dict(turn) if turn is not None else None
