from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError


class SteeringOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: str
    client_msg_id: str
    status: Literal["requested", "delivered", "rejected", "unconfirmed"]
    reason: str | None = None


def parse_steering(parts: Any, client_msg_id: str | None = None, turn_id: str | None = None) -> SteeringOutcome | None:
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict) or part.get("type") != "text" or not isinstance(part.get("steering"), dict):
            continue
        try:
            outcome = SteeringOutcome.model_validate(part["steering"])
        except ValidationError:
            continue
        if client_msg_id and client_msg_id != f"steer:{outcome.client_msg_id}":
            continue
        if turn_id and turn_id != outcome.turn_id:
            continue
        return outcome
    if client_msg_id and client_msg_id.startswith("steer:"):
        return SteeringOutcome(
            turn_id=turn_id or "", client_msg_id=client_msg_id[6:], status="unconfirmed", reason="missing_confirmation"
        )
    return None


def steering_of(message: Any) -> SteeringOutcome | None:
    if getattr(message, "role", None) != "user":
        return None
    return parse_steering(
        getattr(message, "parts", None), getattr(message, "client_msg_id", None), getattr(message, "turn_id", None)
    )


def steering_parts(text: str, turn_id: str, client_msg_id: str) -> list[dict[str, Any]]:
    outcome = SteeringOutcome(turn_id=turn_id, client_msg_id=client_msg_id, status="requested")
    return [{"type": "text", "text": text, "steering": outcome.model_dump()}]


def history_parts(message: Any) -> list[dict[str, Any]] | None:
    outcome = steering_of(message)
    parts = getattr(message, "parts", None)
    if outcome is None or parse_steering(parts) is not None:
        return parts
    return [{"type": "text", "text": message.content, "steering": outcome.model_dump()}]


def transition_steering(
    parts: Any, turn_id: str, client_msg_id: str, status: str, reason: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    outcome = parse_steering(parts)
    if outcome is None or outcome.turn_id != turn_id or outcome.client_msg_id != client_msg_id:
        return None
    if outcome.status not in ("delivered", "rejected") and not (
        outcome.status == "unconfirmed" and status == "requested"
    ):
        outcome = SteeringOutcome.model_validate(
            {"turn_id": turn_id, "client_msg_id": client_msg_id, "status": status, "reason": reason}
        )
    updated = [
        {**part, "steering": outcome.model_dump()}
        if isinstance(part, dict)
        and (parsed := parse_steering([part])) is not None
        and parsed.turn_id == turn_id
        and parsed.client_msg_id == client_msg_id
        else part
        for part in parts
    ]
    return updated, outcome.model_dump()


def persist_steering_result(repo: Any, chat_id: str, frame: dict[str, Any]) -> dict[str, Any] | None:
    turn_id = str(frame.get("turn_id") or "")
    client_msg_id = str(frame.get("client_msg_id") or "")
    status = frame.get("status")
    reason = frame.get("reason")
    if status not in ("requested", "delivered", "rejected", "unconfirmed") or not turn_id or not client_msg_id:
        return None
    if status == "rejected" and reason in ("delivery_unconfirmed", "delivery_failed"):
        status = "unconfirmed"
    message = repo.get_message_by_client_msg_id(chat_id, f"steer:{client_msg_id}")
    if message is None or steering_of(message) is None:
        return None
    outcome = repo.update_steering_outcome(
        chat_id, message.id, turn_id, client_msg_id, status, reason if isinstance(reason, str) else None
    )
    return {"type": "steer_result", **outcome, "message_id": message.id} if outcome else None
