from __future__ import annotations

from app.auth.access import is_user_admin
from app.auth.view_as import viewer_still_permitted
from src.repositories import users_repo
from src.service_accounts import is_person


def may_use_persona(caller_user_id: str, persona_user_id: str) -> bool:
    if not is_user_admin(caller_user_id):
        return False
    if not viewer_still_permitted(caller_user_id, persona_user_id):
        return False
    persona = users_repo().get_by_id(persona_user_id)
    if not persona or not bool(persona.get("active", True)):
        return False
    return is_person(persona)


def visible_fields(caller_user_id: str, persona_user_id: str) -> bool:
    return may_use_persona(caller_user_id, persona_user_id)
