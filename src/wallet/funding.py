from __future__ import annotations


class UnknownSession(LookupError):
    pass


def funding_user_for_session(session_id: str) -> dict:
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise UnknownSession(f"chat session {session_id} does not exist")
    user = users_repo().get_by_email_ci(session.user_email)
    if user is None or not bool(user.get("active", True)):
        raise UnknownSession(f"chat session {session_id} belongs to no active user")
    return user


def funding_user_id_for_session(session_id: str) -> str:
    return funding_user_for_session(session_id)["id"]
