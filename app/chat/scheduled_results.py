from __future__ import annotations

from typing import Any

from src.repositories.agent_conversations_pg import ScheduledResultNotEligible, ThreadPostResult


def scheduled_result_posts_enabled() -> bool:
    from app.chat.agent_conversations import topics_enabled
    from app.switches import switch_value
    from src.repositories import use_pg

    return (
        use_pg()
        and topics_enabled()
        and bool(switch_value("agent_profiles"))
        and bool(switch_value("agent_schedule_result_posts"))
    )


def post_scheduled_result(run_id: str) -> ThreadPostResult:
    from app.auth.access import can_access
    from app.chat.agent_conversations import new_thread_session_id
    from app.chat.agent_posting import PostTarget, _fingerprint
    from app.chat.tool_runtime import reviews_run
    from app.resource_types import ResourceType
    from src.agent_runs import coerce_end_detail, end_reason
    from src.repositories import agent_conversation_repo, agent_runs_repo, agents_repo, chat_message_repo, users_repo
    from src.voice.instructions import assert_email_may_use

    run = agent_runs_repo().get(run_id)
    if run is None or run.get("status") != "succeeded" or end_reason(run) != "completed":
        raise ScheduledResultNotEligible("scheduled_result_not_completed")
    owner = users_repo().get_by_id(run["owner_user_id"])
    agent = agents_repo().get_runnable_by_slug(run["owner_user_id"], run["agent_id"], include_managed=True)
    if owner is None or not owner.get("active", True) or agent is None:
        raise ScheduledResultNotEligible("scheduled_result_access_revoked")
    detail = coerce_end_detail(run.get("end_detail")) or {}
    review = detail.get("review")
    if reviews_run(agent, background=True) or review is not None:
        verdicts = (review or {}).get("verdicts") or []
        if not review or review.get("status") != "reviewed" or not verdicts or verdicts[-1].get("verdict") != "approve":
            raise ScheduledResultNotEligible("scheduled_result_review_required")
    session_id, turn_id = run.get("session_id"), run.get("turn_id")
    if not session_id or not turn_id:
        raise ScheduledResultNotEligible("scheduled_result_source_missing")
    message = chat_message_repo().assistant_message_for_turn(session_id, turn_id)
    content = _result_content(getattr(message, "content", None), session_id)
    repo = agent_conversation_repo()
    with repo.engine.begin() as conn:
        if not can_access(owner["id"], ResourceType.CHAT.value, "chat", conn):
            raise ScheduledResultNotEligible("scheduled_result_chat_access_revoked")
        assert_email_may_use(owner["email"], run["agent_id"])
        result = repo.post_scheduled_result_on(
            conn,
            run_id=run_id,
            content=content,
            fingerprint=_fingerprint(PostTarget(), content),
            new_session_id=new_thread_session_id(),
        )
    _after_post(owner, run_id, result)
    return result


def _result_content(content: Any, session_id: str) -> str:
    from app.chat.agent_posting import POST_MAX_CHARS
    from app.chat.conversation_link import conversation_url
    from app.chat.sources import strip_block, strip_next_actions_block, strip_run_report_block

    if not isinstance(content, str):
        raise ScheduledResultNotEligible("scheduled_result_final_missing")
    text = strip_run_report_block(strip_next_actions_block(strip_block(content))).strip()
    if not text:
        raise ScheduledResultNotEligible("scheduled_result_final_empty")
    if len(text) > POST_MAX_CHARS:
        link = f"\n\n[Read the full result]({conversation_url(session_id)})"
        text = text[: POST_MAX_CHARS - len(link) - 1].rstrip() + "…" + link
    return text


def _after_post(owner: dict[str, Any], run_id: str, result: ThreadPostResult) -> None:
    from app.chat.agent_posting import announce_post
    from src.audit_helpers import log_safe

    private = result.thread.private_since is not None or result.thread.knowledge_repository_touched_at is not None
    if not result.replayed:
        log_safe(
            user_id=owner["id"],
            action="agent.thread.post",
            resource=f"chat:{result.session_id}",
            result="success",
            params={"run_id": run_id, "message_id": result.message_id, "operation": "schedule-result-v1"},
            client_kind="system",
        )
        announce_post(owner["id"], result, withhold_title=private)
