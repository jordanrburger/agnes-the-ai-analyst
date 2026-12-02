from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from world import ago

OPEN_STATUSES = ("running", "queued")


def _repos() -> Any:
    from src import repositories

    return repositories


def _surface() -> Any:
    from app.chat.types import Surface

    return Surface.WEB


def _backdate(session_id: str, when: datetime) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_messages m SET created_at = :when + make_interval(secs => o.n * 20) FROM "
                "(SELECT id, row_number() OVER (ORDER BY created_at, id) AS n FROM chat_messages "
                "WHERE session_id = :sid) o WHERE m.id = o.id"
            ),
            {"when": when, "sid": session_id},
        )
        conn.execute(
            sa.text(
                "UPDATE chat_sessions SET started_at = :when, last_message_at = "
                "(SELECT max(created_at) FROM chat_messages WHERE session_id = :sid) WHERE id = :sid"
            ),
            {"when": when, "sid": session_id},
        )


def _conversation(
    session_id: str,
    owner_email: str,
    agent_id: str | None,
    title: str,
    turns: list[dict[str, Any]],
    when: datetime,
) -> None:
    repos = _repos()
    sessions, messages = repos.chat_session_repo(), repos.chat_message_repo()
    if sessions.get_session(session_id) is not None:
        return
    sessions.create_session(
        user_email=owner_email, surface=_surface(), agent_id=agent_id, title=title, session_id=session_id
    )
    for message in turns:
        messages.append_message(
            session_id=session_id,
            role=message["role"],
            content=message["content"],
            turn_id=message.get("turn_id"),
            sender_email=owner_email if message["role"] == "user" else None,
        )
    _backdate(session_id, when)


def _answer(run: dict[str, Any]) -> str:
    if run["status"] == "failed":
        return f"The run failed: {run['error_message']}"
    if run["status"] == "running":
        return "Reading stock levels for 14 stores and the web shop…"
    report = f"\n\n```run_report\n{run['headline']}\n```" if run.get("headline") else ""
    question = f"\n\n{run['attention_reason']}" if run["status"] == "needs_input" else ""
    return f"{run.get('summary', '')}{question}{report}"


def _open(
    spec: dict[str, Any],
    agent: dict[str, Any],
    schedule: dict[str, Any],
    admin: dict[str, Any],
    started: datetime,
    session_id: str,
    turn_id: str,
) -> None:
    runs = _repos().agent_runs_repo()
    _conversation(
        session_id,
        admin["email"],
        agent["id"],
        schedule["name"],
        [
            {"role": "user", "content": schedule["prompt"], "turn_id": turn_id},
            {"role": "assistant", "content": _answer(spec), "turn_id": turn_id},
        ],
        started,
    )
    runs.open_run(
        id=spec["id"],
        agent_id=agent["id"],
        owner_user_id=admin["id"],
        trigger_kind="schedule",
        prompt=schedule["prompt"],
        trigger_ref=agent["schedules"][spec["schedule"]],
        started_at=started,
        session_id=session_id,
        turn_id=turn_id,
    )
    runs.mark_running(spec["id"])


def run(spec: dict[str, Any], agent: dict[str, Any], schedule: dict[str, Any], admin: dict[str, Any]) -> bool:
    runs = _repos().agent_runs_repo()
    existing = runs.get(spec["id"])
    if existing is not None and (existing["status"] not in OPEN_STATUSES or spec["status"] in OPEN_STATUSES):
        return False
    started = ago(spec["ago"])
    session_id, turn_id = f"{spec['id']}-s", f"{spec['id']}-t"
    if existing is None:
        _open(spec, agent, schedule, admin, started, session_id, turn_id)
    elif existing["status"] == "queued":
        runs.mark_running(spec["id"])
    if spec["status"] in OPEN_STATUSES:
        return True
    runs.close_run(
        spec["id"],
        spec["status"],
        finished_at=started + timedelta(minutes=spec.get("minutes", 3)),
        summary=spec.get("summary"),
        session_id=session_id,
        error_code=spec.get("error_code"),
        error_message=spec.get("error_message"),
        attention_reason=spec.get("attention_reason"),
        attention_tool=spec.get("attention_tool"),
        report_kind=spec.get("report_kind") or _kind_for(spec["status"]),
        headline=spec.get("headline"),
    )
    return True


def _kind_for(status: str) -> str:
    return {"failed": "problem", "needs_input": "question", "needs_attention": "question"}.get(status, "findings")


def runs(world: dict[str, Any], agents: dict[str, dict[str, Any]], admin: dict[str, Any]) -> int:
    made = 0
    for spec in world["agents"]:
        schedules = {s["key"]: s for s in spec["schedules"]}
        for item in spec["runs"]:
            made += run(item, agents[spec["slug"]], schedules[item["schedule"]], admin)
    return made


def chats(world: dict[str, Any], admin: dict[str, Any], default_agent_id: str | None) -> int:
    made = 0
    sessions = _repos().chat_session_repo()
    for chat in world["chats"]:
        if sessions.get_session(chat["id"]) is not None:
            continue
        turns = [{**m, "turn_id": f"{chat['id']}-t{i // 2}"} for i, m in enumerate(chat["messages"])]
        _conversation(chat["id"], admin["email"], default_agent_id, chat["title"], turns, ago(chat["ago"]))
        made += 1
    return made


def notifications(world: dict[str, Any], admin: dict[str, Any]) -> int:
    inbox = _repos().notifications_inbox_repo()
    made = 0
    for note in world["notifications"]:
        if inbox.by_event_key(admin["id"], note["key"]) is not None:
            continue
        made += bool(
            inbox.add(
                user_id=admin["id"],
                kind=note["kind"],
                title=note["title"],
                body=note["body"],
                event_key=note["key"],
                url=note["url"],
                target_type=note["target_type"],
                target_id=note["target_id"],
                visible_after=ago(note["ago"]),
            )
        )
    return made


def glossary(world: dict[str, Any]) -> int:
    repo = _repos().glossary_repo()
    made = 0
    for term in world["glossary"]:
        if repo.get(term["id"]) is None:
            repo.create(id=term["id"], term=term["term"], definition=term["definition"])
            made += 1
    return made


def memory(world: dict[str, Any], admin: dict[str, Any], domain_ids: dict[str, str]) -> int:
    from src.corporate_memory.scope import MemoryReader

    repo = _repos().memory_items_repo()
    reader = MemoryReader.organisation()
    made = 0
    for item in world["memory"]:
        if _memory_exists(repo, item["id"], reader):
            continue
        repo.create_item(
            item_id=item["id"],
            title=item["title"],
            statement=item["statement"],
            entities=[],
            scope="all",
            domain_ids=[domain_ids[item["domain"]]],
            provenance="proposal",
            proposal_id=None,
            created_by=admin["id"],
        )
        made += 1
    return made


def _memory_exists(repo: Any, item_id: str, reader: Any) -> bool:
    return repo.get(item_id, reader=reader) is not None
