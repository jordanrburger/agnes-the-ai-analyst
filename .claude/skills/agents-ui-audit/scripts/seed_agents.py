from __future__ import annotations

import json
import os
import secrets
import sys
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import sqlalchemy as sa

from src.repositories import (
    agent_conversation_repo,
    agent_runs_repo,
    agents_repo,
    chat_session_repo,
)
from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX
from src.repositories.chat_messages_pg import insert_message_on
from app.chat.types import Surface

BASE = f"http://127.0.0.1:{os.environ.get('AGNES_VERIFY_PORT', '9100')}"
DEV_EMAIL = "dev@localhost"
DANA_EMAIL = "dana@example.com"
NOW = datetime.now(UTC)

api = httpx.Client(base_url=BASE, timeout=60)


def ago(**kw) -> datetime:
    return NOW - timedelta(**kw)


def call(method: str, path: str, **kw):
    r = api.request(method, path, **kw)
    if r.status_code >= 400:
        print(f"!! {method} {path} -> {r.status_code} {r.text[:400]}", file=sys.stderr)
        r.raise_for_status()
    return r.json() if r.content else None


def engine():
    return agent_runs_repo()._engine


def dev_user() -> dict:
    with engine().connect() as c:
        return dict(c.execute(sa.text("SELECT * FROM users WHERE email = :e"), {"e": DEV_EMAIL}).mappings().one())


def index_agents() -> list[dict]:
    return call("GET", "/api/v1/agents/index")["agents"]


def ensure_agent(name: str, **fields) -> dict:
    for a in index_agents():
        if a["name"] == name and a["mine"]:
            print(f"   reuse agent {name} ({a['id']})")
            return {"id": a["id"], "slug": a["slug"], "name": name, "reused": True}
    body = {"name": name, "created_via": "builder", **fields}
    created = call("POST", "/api/v1/agents", json=body)
    print(f"   created agent {name} ({created['id']})")
    return {"id": created["id"], "slug": created["slug"], "name": name, "reused": False}


def ensure_schedule(agent: dict, name: str, schedule: str, prompt: str, tz: str = "Europe/Prague") -> str:
    existing = call("GET", f"/api/v1/agents/{agent['slug']}/schedules")
    for s in existing.get("data") or existing.get("schedules") or []:
        if s["name"] == name:
            return s["id"]
    out = call(
        "POST",
        f"/api/v1/agents/{agent['slug']}/schedules",
        json={"name": name, "schedule": schedule, "prompt": prompt, "timezone": tz},
    )
    return out["id"]


def has_runs(agent_id: str) -> bool:
    with engine().connect() as c:
        return bool(c.execute(sa.text("SELECT 1 FROM agent_runs WHERE agent_id = :a LIMIT 1"), {"a": agent_id}).first())


def backdate_session(session_id: str, started: datetime) -> None:
    with engine().begin() as c:
        c.execute(
            sa.text(
                "UPDATE chat_sessions SET started_at = :s, thread_segment_started_at = COALESCE(thread_segment_started_at, :s) WHERE id = :id"
            ),
            {"s": started, "id": session_id},
        )


def add_message(
    session_id: str,
    role: str,
    text: str,
    at: datetime,
    *,
    parts=None,
    tool_calls=None,
    model=None,
    client_msg_id=None,
    turn_id=None,
):
    with engine().begin() as c:
        insert_message_on(
            c,
            msg_id=f"msg_{secrets.token_hex(6)}",
            now=at,
            session_id=session_id,
            role=role,
            content=text,
            tool_calls=tool_calls,
            parts=parts,
            tokens_in=1800 if role == "assistant" else None,
            tokens_out=420 if role == "assistant" else None,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            llm_calls=2 if role == "assistant" else None,
            llm_duration_ms=6400 if role == "assistant" else None,
            llm_ttfb_ms=900 if role == "assistant" else None,
            model=model or ("claude-sonnet-4-5" if role == "assistant" else None),
            sender_email=DEV_EMAIL if role == "user" else None,
            turn_id=turn_id,
            client_msg_id=client_msg_id,
        )


def agent_post(session_id: str, text: str, at: datetime, *, run_id: str | None = None):
    repo = agent_conversation_repo()
    key = f"run:{run_id}:schedule-result-v1" if run_id else f"seed:{uuid.uuid4().hex[:12]}"
    parts = [{"type": "text", "text": text, **({"scheduled_run_result": {"v": 1, "run_id": run_id}} if run_id else {})}]
    with repo.engine.begin() as c:
        post = repo.append_agent_post(
            c, session_id=session_id, content=text, client_msg_id=f"{AGENT_POST_KEY_PREFIX}{key}", parts=parts
        )
        c.execute(
            sa.text("UPDATE chat_messages SET created_at = :at WHERE id = :id"), {"at": at, "id": post.message.id}
        )
        c.execute(
            sa.text(
                "UPDATE chat_sessions SET last_message_at = GREATEST(COALESCE(last_message_at, :at), :at) WHERE id = :id"
            ),
            {"at": at, "id": session_id},
        )
    return post


def main_conversation(agent_id: str, started: datetime) -> tuple[str, bool]:
    r = call("POST", f"/api/v1/agents/{agent_id}/conversation")
    sid = r["session_id"]
    fresh = r["message_count"] == 0
    if fresh:
        backdate_session(sid, started)
    return sid, fresh


def mark_all_read(agent_id: str) -> None:
    conv = call("GET", f"/api/v1/agents/{agent_id}/conversation")
    call("POST", f"/api/v1/agents/{agent_id}/conversation/read", json={"seq": conv["agent_post_seq"]})


def run_session(
    agent: dict, prompt: str, answer: str | None, at: datetime, turn_id: str, *, tool: dict | None = None
) -> str:
    s = chat_session_repo().create_session(
        user_email=DEV_EMAIL, surface=Surface.API, agent_id=agent["id"], origin="schedule", title=prompt[:60]
    )
    backdate_session(s.id, at)
    add_message(
        s.id, "user", prompt, at + timedelta(seconds=2), turn_id=turn_id, parts=[{"type": "text", "text": prompt}]
    )
    if answer is None:
        if tool:
            add_message(
                s.id,
                "assistant",
                "",
                at + timedelta(seconds=20),
                turn_id=turn_id,
                parts=[{**tool, "state": "input-available", "result": None}],
            )
        return s.id
    parts = ([tool] if tool else []) + [{"type": "text", "text": answer}]
    add_message(s.id, "assistant", answer, at + timedelta(seconds=40), parts=parts, turn_id=turn_id)
    return s.id


def tool_part(sql: str, result: dict) -> dict:
    return {
        "type": "tool",
        "tool": "mcp__agnes__query",
        "tool_use_id": f"toolu_{secrets.token_hex(8)}",
        "state": "output-available",
        "args": {"sql": sql},
        "result": json.dumps(result),
    }


def seed_run(
    agent: dict,
    owner_id: str,
    schedule_id: str | None,
    prompt: str,
    status: str,
    started: datetime,
    *,
    minutes: float = 2.5,
    summary: str | None = None,
    headline: str | None = None,
    report_kind: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    answer: str | None = None,
    trigger_kind: str = "schedule",
    attention_reason: str | None = None,
    cost: float = 0.04,
    tool: dict | None = None,
    triggered_by: str | None = None,
) -> str:
    rid = f"run_{uuid.uuid4().hex[:16]}"
    turn_id = f"turn_{uuid.uuid4().hex[:16]}"
    sid = run_session(agent, prompt, answer, started, turn_id, tool=tool)
    repo = agent_runs_repo()
    open_status = "running" if status in {"running", "needs_input"} else "queued"
    repo.open_run(
        rid,
        agent["id"],
        owner_id,
        trigger_kind,
        prompt,
        status=open_status,
        trigger_ref=schedule_id,
        session_id=sid,
        started_at=started,
        turn_id=turn_id,
        triggered_by_user_id=triggered_by,
    )
    if status == "running":
        return rid
    repo.close_run(
        rid,
        status,
        summary=summary,
        session_id=sid,
        error_code=error_code,
        error_message=error_message,
        tokens_input=24000,
        tokens_output=1800,
        cost_usd=cost,
        finished_at=started + timedelta(minutes=minutes),
        completion_verified=status == "succeeded",
        report_kind=report_kind,
        headline=headline,
        attention_reason=attention_reason,
    )
    return rid


def refresh_running(agent_id: str, schedule_id: str) -> None:
    with engine().begin() as c:
        row = c.execute(
            sa.text(
                "SELECT id, session_id FROM agent_runs WHERE agent_id = :a AND status = 'running' ORDER BY started_at DESC LIMIT 1"
            ),
            {"a": agent_id},
        ).first()
        if row is None:
            return
        start = datetime.now(UTC) - timedelta(minutes=4)
        c.execute(sa.text("UPDATE agent_runs SET started_at = :s WHERE id = :id"), {"s": start, "id": row[0]})
        if row[1]:
            c.execute(
                sa.text("UPDATE chat_sessions SET started_at = :s, last_message_at = :m WHERE id = :id"),
                {"s": start, "m": start + timedelta(seconds=20), "id": row[1]},
            )
            c.execute(
                sa.text(
                    "UPDATE chat_messages SET created_at = :s + (CASE WHEN role = 'user' THEN interval '2 seconds' ELSE interval '20 seconds' END) WHERE session_id = :id"
                ),
                {"s": start, "id": row[1]},
            )
        c.execute(
            sa.text("UPDATE agent_schedules SET last_run_at = :s WHERE id = :id"), {"s": start, "id": schedule_id}
        )


SEEDED_NAMES = [
    "Weekly revenue digest",
    "Churn early warning",
    "Invoice reconciliation",
    "Pipeline hygiene check",
    "Board deck prep",
    "Support ticket triage",
    "Marketing spend tracker",
]


def reset(dev_id: str) -> None:
    with engine().begin() as c:
        ids = [
            r[0]
            for r in c.execute(
                sa.text(
                    "SELECT id FROM agents WHERE owner_user_id = :u AND deleted_at IS NULL "
                    "AND (name = ANY(:n) OR name LIKE 'Quarterly regional sales%' OR is_default)"
                ),
                {"u": dev_id, "n": SEEDED_NAMES},
            )
        ]
        sessions = "SELECT id FROM chat_sessions WHERE agent_id = ANY(:ids) AND user_email = :e"
        c.execute(sa.text("DELETE FROM agent_runs WHERE agent_id = ANY(:ids)"), {"ids": ids})
        c.execute(
            sa.text(f"DELETE FROM agent_thread_post_receipts WHERE session_id IN ({sessions})"),
            {"ids": ids, "e": DEV_EMAIL},
        )
        c.execute(
            sa.text("DELETE FROM chat_sessions WHERE agent_id = ANY(:ids) AND user_email = :e"),
            {"ids": ids, "e": DEV_EMAIL},
        )
        c.execute(sa.text("DELETE FROM agent_schedules WHERE agent_id = ANY(:ids)"), {"ids": ids})
    print(f"   reset runs, schedules and conversations of {len(ids)} agents")


def stamp_schedule(schedule_id: str, last_run_at: datetime) -> None:
    with engine().begin() as c:
        c.execute(
            sa.text(
                "UPDATE agent_schedules SET last_run_at = :t, last_status = 'enqueued', created_at = LEAST(created_at, :c) WHERE id = :id"
            ),
            {"t": last_run_at, "c": last_run_at - timedelta(days=30), "id": schedule_id},
        )


def backdate_agent(agent_id: str, created: datetime, updated: datetime) -> None:
    with engine().begin() as c:
        c.execute(
            sa.text("UPDATE agents SET created_at = :c, updated_at = :u WHERE id = :id"),
            {"c": created, "u": updated, "id": agent_id},
        )


REVENUE_ANSWER = """**Revenue last week: $1.42M, up 6.8% on the week before** and 3.1% ahead of plan.

What moved it:

1. **Enterprise renewals** closed early: 4 accounts worth $212k landed in week 47 instead of December.
2. **Self-serve** grew 9% week on week, driven by the annual-plan discount that ended Sunday.
3. **Services** dipped 4% because two implementation projects paused for the holidays.

| Segment | Revenue | vs prior week | vs plan |
|---|---:|---:|---:|
| Enterprise | $804k | +11.2% | +5.0% |
| Mid-market | $371k | +2.4% | -0.8% |
| Self-serve | $188k | +9.0% | +6.1% |
| Services | $57k | -4.1% | -2.3% |

Watch next week: the self-serve bump will likely reverse once the discount is gone. Details are in the [revenue dashboard](https://example.com/dashboards/revenue)."""

AGNES_TRANSCRIPT = [
    ("user", "Which customers had the biggest drop in active seats this month?", {"days": 4, "hours": 3}),
    ("assistant_tool", None, {"days": 4, "hours": 3, "minutes": -1}),
    ("user", "Can you give me the SQL so I can rerun it next month?", {"days": 4, "hours": 2, "minutes": 50}),
    (
        "assistant",
        """Here is the query. It compares the last full month with the one before and keeps accounts that lost at least 10% of their active seats:

```sql
WITH monthly AS (
  SELECT account_id,
         date_trunc('month', activity_date) AS month,
         count(DISTINCT user_id) AS active_seats
  FROM product_usage_daily
  WHERE activity_date >= date_trunc('month', current_date) - INTERVAL 2 MONTH
  GROUP BY 1, 2
)
SELECT cur.account_id,
       prev.active_seats AS seats_before,
       cur.active_seats AS seats_now,
       round(100.0 * (cur.active_seats - prev.active_seats) / prev.active_seats, 1) AS change_pct
FROM monthly cur
JOIN monthly prev
  ON prev.account_id = cur.account_id
 AND prev.month = cur.month - INTERVAL 1 MONTH
WHERE cur.active_seats < prev.active_seats * 0.9
ORDER BY change_pct
LIMIT 20;
```

Run it at the start of each month. If you want, I can put it on a schedule and post the result here on the 1st.""",
        {"days": 4, "hours": 2, "minutes": 49},
    ),
    ("user", "Post a short summary of this in #customer-success", {"days": 1, "hours": 5}),
    ("assistant_slack", None, {"days": 1, "hours": 5, "minutes": -1}),
    ("user", "What needs my attention?", {"hours": 2}),
    (
        "assistant",
        """Three things need you:

- **Invoice reconciliation** is waiting for your answer: two invoices from the same vendor carry the same number. Open the agent to decide.
- **Churn early warning** failed this morning, so no churn list went out. Run it again from its schedule.
- The **Q4 forecast review** with finance is on Monday; the latest pipeline numbers are in the [weekly revenue digest](/agents?open=weekly-revenue-digest).

Everything else ran on time.""",
        {"hours": 1, "minutes": 59},
    ),
]

SEATS_RESULT = json.dumps(
    {
        "columns": ["account", "seats_before", "seats_now", "change_pct"],
        "rows": [
            ["Northwind Logistics", 412, 301, -26.9],
            ["Blue Harbor Retail", 188, 149, -20.7],
            ["Summit Analytics", 96, 81, -15.6],
            ["Crescent Health", 640, 571, -10.8],
        ],
    }
)


def seed_agnes(default_id: str) -> None:
    sid, fresh = main_conversation(default_id, ago(days=12))
    if not fresh:
        print("   Agnes conversation already has messages, skipped")
        return
    for kind, text, delta in AGNES_TRANSCRIPT:
        at = NOW - timedelta(**{k: v for k, v in delta.items()})
        if kind == "user":
            add_message(sid, "user", text, at)
        elif kind == "assistant":
            add_message(sid, "assistant", text, at, parts=[{"type": "text", "text": text}])
        elif kind == "assistant_tool":
            answer = """Four accounts lost more than 10% of their active seats in November:

1. **Northwind Logistics**: 412 to 301 seats (-26.9%). Their EMEA team moved to a different tool in early November.
2. **Blue Harbor Retail**: 188 to 149 (-20.7%).
3. **Summit Analytics**: 96 to 81 (-15.6%).
4. **Crescent Health**: 640 to 571 (-10.8%), mostly seasonal contractors leaving.

Northwind is the one to look at first: its renewal is in February and the drop is concentrated in one region."""
            parts = [
                {
                    "type": "tool",
                    "tool": "mcp__agnes__query",
                    "tool_use_id": f"toolu_{secrets.token_hex(8)}",
                    "state": "output-available",
                    "args": {
                        "sql": "SELECT account, seats_before, seats_now, change_pct FROM seat_changes_monthly ORDER BY change_pct LIMIT 4"
                    },
                    "result": SEATS_RESULT,
                },
                {"type": "text", "text": answer},
            ]
            add_message(sid, "assistant", answer, at, parts=parts)
        elif kind == "assistant_slack":
            answer = (
                "To post in #customer-success I need your Slack account. Connect it below and I will send the summary."
            )
            parts = [
                {"type": "text", "text": answer},
                {
                    "type": "tool",
                    "tool": "mcp__agnes__connection_offer",
                    "tool_use_id": f"toolu_{secrets.token_hex(8)}",
                    "state": "output-available",
                    "args": {"service": "Slack"},
                    "result": json.dumps(
                        {
                            "connection_card": {
                                "kind": "connect",
                                "name": "Slack",
                                "session_id": sid,
                                "agent_id": default_id,
                                "agent_name": "Agnes",
                                "href": "/library?view=connections",
                            }
                        }
                    ),
                },
            ]
            add_message(sid, "assistant", answer, at, parts=parts)
    print(f"   Agnes conversation {sid} seeded")


def main() -> None:
    dev = dev_user()
    dev_id = dev["id"]
    print("== users and group")
    users = call("GET", "/api/users")
    dana = next((u for u in users if u["email"] == DANA_EMAIL), None)
    if dana is None:
        dana = call(
            "POST", "/api/users", json={"email": DANA_EMAIL, "name": "Dana Reyes", "confirm_outside_domain": True}
        )
    dana_id = dana["id"]
    groups = call("GET", "/api/admin/groups")
    groups = groups if isinstance(groups, list) else groups.get("groups", groups.get("data", []))
    finance = next((g for g in groups if g["name"] == "Finance team"), None)
    if finance is None:
        finance = call("POST", "/api/admin/groups", json={"name": "Finance team", "description": "Finance and FP&A"})
    members = call("GET", f"/api/admin/groups/{finance['id']}/members")
    member_emails = {m.get("email") for m in (members if isinstance(members, list) else members.get("members", []))}
    for email in (DEV_EMAIL, DANA_EMAIL):
        if email not in member_emails:
            call("POST", f"/api/admin/groups/{finance['id']}/members", json={"email": email})

    if "--reset" in sys.argv:
        reset(dev_id)

    print("== personal artifact agent")
    call("PATCH", "/api/me/personal-agent/settings", json={"paused": False})

    print("== dev's agents")
    default_id = next(a["id"] for a in index_agents() if a["is_default"])

    revenue = ensure_agent(
        "Weekly revenue digest",
        role="Finance analyst",
        description="Every Monday sums up last week's revenue by segment, compares it with plan and flags what moved it.",
        instructions="Summarise last week's revenue by segment versus the prior week and plan. Lead with the total, then the three biggest drivers, then a table.",
    )
    churn = ensure_agent(
        "Churn early warning",
        role="Customer success analyst",
        description="Each morning lists accounts whose usage dropped sharply, so account managers can reach out before renewal.",
        instructions="Find accounts whose weekly active users fell more than 20% versus their 4-week average. List them with ARR and renewal date.",
    )
    invoices = ensure_agent(
        "Invoice reconciliation",
        role="Accounts payable assistant",
        description="Matches supplier invoices against purchase orders every afternoon and asks before it marks anything as a duplicate.",
        instructions="Match new invoices to purchase orders. Ask the owner before marking an invoice as a duplicate or writing anything off.",
    )
    pipeline = ensure_agent(
        "Pipeline hygiene check",
        role="Sales operations",
        description="Hourly sweep of the CRM for deals with no next step, stale close dates or missing owners.",
        instructions="List open opportunities with a close date in the past, no next step, or no owner. Group them by sales rep.",
    )
    board = ensure_agent(
        "Board deck prep",
        status="draft",
        role="Strategy analyst",
        description="Drafts the quarterly board deck metrics section from the finance and product data.",
    )
    long_agent = ensure_agent(
        "Quarterly regional sales performance and pipeline coverage analysis for EMEA, APAC and North America leadership reviews",
        role="Regional sales performance analyst for the leadership team",
        description=(
            "Prepares the quarterly regional review for sales leadership: bookings against quota per region and segment, "
            "pipeline coverage for the next two quarters, win rates by deal size, sales cycle length, the ten largest "
            "slipped deals and why they slipped, and a short narrative per region on what changed since last quarter. "
            "Flags any region whose pipeline coverage drops below three times quota."
        ),
        instructions="Build the quarterly regional sales review as described.",
    )
    support = ensure_agent(
        "Support ticket triage",
        role="Support operations",
        description="Reads new support tickets twice a day, tags them by product area and urgency, and posts a short triage summary.",
        instructions="Tag new tickets by product area and urgency. Post a triage summary with the five most urgent tickets.",
    )
    marketing = ensure_agent(
        "Marketing spend tracker",
        role="Marketing analyst",
        description="Tracks paid campaign spend against budget and cost per lead, and warns when a channel overspends.",
        instructions="Compare campaign spend with the monthly budget per channel and report cost per lead.",
    )

    print("== schedules, runs and conversations")
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)

    def day(n: int, hour: int, minute: int = 0, second: int = 3) -> datetime:
        return today - timedelta(days=n) + timedelta(hours=hour, minutes=minute, seconds=second)

    def query(sql: str, columns: list[str], rows: list[list]) -> dict:
        return tool_part(sql, {"columns": columns, "rows": rows})

    s_weekly = ensure_schedule(
        revenue,
        "Monday revenue digest",
        "cron 0 8 * * 1",
        "Summarise last week's revenue by segment versus prior week and plan.",
    )
    s_month = ensure_schedule(
        revenue,
        "Month-end close summary",
        "cron 0 18 28 * *",
        "Summarise month-to-date revenue and what is still open for the close.",
    )
    if not has_runs(revenue["id"]):
        backdate_agent(revenue["id"], ago(days=62), ago(days=9))
        last_monday = today.weekday() or 7
        last = None
        for k in (3, 2, 1, 0):
            start = day(last_monday + 7 * k, 7, 0, 5)
            last = seed_run(
                revenue,
                dev_id,
                s_weekly,
                "Summarise last week's revenue by segment versus prior week and plan.",
                "succeeded",
                start,
                minutes=3.2,
                summary="Revenue up 6.8% week on week, 3.1% ahead of plan.",
                headline="Revenue $1.42M, up 6.8% week on week",
                report_kind="findings",
                answer=REVENUE_ANSWER,
                tool=query(
                    "SELECT segment, sum(amount) AS revenue FROM revenue_daily WHERE week = last_week() GROUP BY 1",
                    ["segment", "revenue"],
                    [["Enterprise", 804000], ["Mid-market", 371000], ["Self-serve", 188000], ["Services", 57000]],
                ),
            )
        stamp_schedule(s_weekly, day(last_monday, 7, 0, 0))
        month_start = (today.replace(day=1) - timedelta(days=1)).replace(day=28) + timedelta(hours=17, seconds=3)
        seed_run(
            revenue,
            dev_id,
            s_month,
            "Summarise month-to-date revenue and what is still open for the close.",
            "succeeded",
            month_start,
            minutes=4.1,
            summary="October closed at $5.9M; three invoices still unbilled.",
            headline="October closed at $5.9M",
            report_kind="findings",
            answer="**October closed at $5.9M**, 2% above plan. Three enterprise invoices worth $84k are still unbilled.",
        )
        stamp_schedule(s_month, month_start)
        sid, fresh = main_conversation(revenue["id"], ago(days=30))
        if fresh:
            add_message(
                sid,
                "user",
                "Can you also split self-serve by monthly and annual plans from now on?",
                ago(days=8, hours=4),
            )
            reply = "Done. From the next digest on, self-serve shows monthly and annual plans as separate rows, and the total stays the same."
            add_message(
                sid, "assistant", reply, ago(days=8, hours=4, minutes=-1), parts=[{"type": "text", "text": reply}]
            )
            mark_all_read(revenue["id"])
            agent_post(sid, REVENUE_ANSWER, day(last_monday, 7, 3, 20), run_id=last)

    s_churn = ensure_schedule(
        churn,
        "Morning churn list",
        "daily 07:30",
        "List accounts whose weekly active users dropped more than 20% versus their 4-week average.",
    )
    if not has_runs(churn["id"]):
        backdate_agent(churn["id"], ago(days=40), ago(days=3))
        prompt = "List accounts whose weekly active users dropped more than 20% versus their 4-week average."
        for d in (5, 4, 3, 2, 1):
            seed_run(
                churn,
                dev_id,
                s_churn,
                prompt,
                "succeeded",
                day(d, 6, 30, 4),
                minutes=2.1,
                summary="3 accounts at risk.",
                headline=f"{2 + d % 3} accounts dropped more than 20%",
                report_kind="findings",
                answer="**3 accounts at risk** this morning: Northwind Logistics (-31%), Blue Harbor Retail (-24%) and Summit Analytics (-22%).",
                tool=query(
                    "SELECT account, wau_change_pct, arr, renewal_date FROM account_health WHERE wau_change_pct < -20 ORDER BY renewal_date",
                    ["account", "wau_change_pct", "arr", "renewal_date"],
                    [
                        ["Northwind Logistics", -31, 184000, "2027-02-01"],
                        ["Blue Harbor Retail", -24, 62000, "2027-03-15"],
                        ["Summit Analytics", -22, 28000, "2027-05-30"],
                    ],
                ),
            )
        failed_start = day(0, 6, 30, 4)
        seed_run(
            churn,
            dev_id,
            s_churn,
            prompt,
            "failed",
            failed_start,
            minutes=10.0,
            error_code="turn_idle_timeout",
            error_message="The agent stopped responding while reading product_usage_daily.",
            report_kind="problem",
            headline="The run stopped before it finished",
        )
        stamp_schedule(s_churn, failed_start)
        sid, fresh = main_conversation(churn["id"], ago(days=20))
        if fresh:
            add_message(sid, "user", "Include the renewal date next to each account, please.", ago(days=6, hours=2))
            reply = "Sure. Each account now shows its ARR and renewal date, and accounts renewing within 90 days come first."
            add_message(
                sid, "assistant", reply, ago(days=6, hours=2, minutes=-1), parts=[{"type": "text", "text": reply}]
            )
            mark_all_read(churn["id"])

    s_inv = ensure_schedule(
        invoices, "Afternoon invoice match", "cron 0 15 * * 1-5", "Match today's supplier invoices to purchase orders."
    )
    if not has_runs(invoices["id"]):
        backdate_agent(invoices["id"], ago(days=25), ago(days=2))
        prompt = "Match today's supplier invoices to purchase orders."
        weekdays = [n for n in range(1, 10) if (today - timedelta(days=n)).weekday() < 5][:4]
        question_day, earlier = weekdays[0], weekdays[1:]
        for d in reversed(earlier):
            seed_run(
                invoices,
                dev_id,
                s_inv,
                prompt,
                "succeeded",
                day(d, 14, 0, 2),
                minutes=1.6,
                summary="All 14 invoices matched.",
                headline="All invoices matched to purchase orders",
                report_kind="findings",
                answer="All 14 invoices matched a purchase order. Nothing needs you today.",
            )
        q_start = day(question_day, 14, 0, 2)
        question = (
            "Two invoices from **Acme Office Supplies** carry the same number, INV-20931: one for $4,180.00 dated 18 Nov "
            "and one for $4,180.00 dated 25 Nov, both matched to purchase order PO-7731.\n\n"
            "Should I mark the second one as a duplicate and hold its payment, or are these two separate deliveries?"
        )
        seed_run(
            invoices,
            dev_id,
            s_inv,
            prompt,
            "needs_input",
            q_start,
            minutes=1.2,
            summary="Waiting for your answer about a possible duplicate invoice.",
            headline="Is INV-20931 a duplicate?",
            report_kind="question",
            answer=question,
            attention_reason="The agent asked a question and is waiting for the owner.",
            tool=query(
                "SELECT invoice_no, supplier, amount, invoice_date, po_number FROM ap_invoices WHERE invoice_no = 'INV-20931'",
                ["invoice_no", "supplier", "amount", "invoice_date", "po_number"],
                [
                    ["INV-20931", "Acme Office Supplies", 4180.0, "2026-11-18", "PO-7731"],
                    ["INV-20931", "Acme Office Supplies", 4180.0, "2026-11-25", "PO-7731"],
                ],
            ),
        )
        stamp_schedule(s_inv, q_start)
        sid, fresh = main_conversation(invoices["id"], ago(days=10))
        if fresh:
            add_message(sid, "user", "Ignore credit notes under $50, they are always fine.", ago(days=5, hours=1))
            reply = "Noted: credit notes under $50 are matched automatically and never flagged."
            add_message(
                sid, "assistant", reply, ago(days=5, hours=1, minutes=-1), parts=[{"type": "text", "text": reply}]
            )
            mark_all_read(invoices["id"])

    s_pipe = ensure_schedule(
        pipeline,
        "Hourly CRM sweep",
        "every 1h",
        "List open opportunities with stale close dates, no next step or no owner.",
    )
    prompt = "List open opportunities with stale close dates, no next step or no owner."
    if not has_runs(pipeline["id"]):
        backdate_agent(pipeline["id"], ago(days=15), ago(days=1))
        for h in (4, 3, 2, 1):
            seed_run(
                pipeline,
                dev_id,
                s_pipe,
                prompt,
                "succeeded",
                ago(hours=h, minutes=4),
                minutes=1.3,
                summary="7 deals need a next step.",
                headline=f"{6 + h} deals with a stale close date",
                report_kind="findings",
                answer="7 open deals have a close date in the past and 3 have no next step. Most are in the mid-market team.",
            )
        seed_run(
            pipeline,
            dev_id,
            s_pipe,
            prompt,
            "running",
            ago(minutes=4),
            tool={
                "type": "tool",
                "tool": "mcp__agnes__query",
                "tool_use_id": f"toolu_{secrets.token_hex(8)}",
                "args": {
                    "sql": "SELECT owner, count(*) FROM crm_opportunities WHERE close_date < current_date AND stage <> 'Closed' GROUP BY 1"
                },
            },
        )
    refresh_running(pipeline["id"], s_pipe)

    s_sup = ensure_schedule(
        support, "Twice-daily triage", "daily 09:00,16:00", "Tag new tickets and post a triage summary."
    )
    if not has_runs(support["id"]):
        backdate_agent(support["id"], ago(days=18), ago(days=4))
        triage = """**12 new tickets since the last triage**, 2 urgent:

1. **Exports time out** for workspaces with more than 1M rows (3 tickets, same root cause).
2. **SSO login loop** for one customer after their certificate rotation.

The rest are how-to questions; 5 are already answered by the docs. Full list in the [support queue](https://example.com/support/queue)."""
        slots = [day(d, h, 0, 2) for d, h in ((2, 8), (2, 15), (1, 8), (1, 15), (0, 8), (0, 15))]
        slots = [s for s in slots if s < NOW - timedelta(minutes=5)]
        last = None
        for start in slots:
            last = seed_run(
                support,
                dev_id,
                s_sup,
                "Tag new tickets and post a triage summary.",
                "succeeded",
                start,
                minutes=2.4,
                summary="12 new tickets, 2 urgent.",
                headline="12 new tickets, 2 urgent",
                report_kind="findings",
                answer=triage,
            )
        stamp_schedule(s_sup, slots[-1])
        sid, fresh = main_conversation(support["id"], ago(days=14))
        if fresh:
            add_message(
                sid, "user", "Put anything about SSO at the top, those are always urgent.", ago(days=3, hours=6)
            )
            reply = "Got it. SSO and login problems are now always marked urgent and listed first."
            add_message(
                sid, "assistant", reply, ago(days=3, hours=6, minutes=-1), parts=[{"type": "text", "text": reply}]
            )
            mark_all_read(support["id"])
            agent_post(sid, triage, slots[-1] + timedelta(minutes=3), run_id=last)

    if not has_runs(marketing["id"]):
        backdate_agent(marketing["id"], ago(days=9), ago(days=1))
        sid, fresh = main_conversation(marketing["id"], ago(days=9))
        if fresh:
            add_message(sid, "user", "How is paid social doing against budget this month?", ago(days=1, hours=7))
            reply = """**Paid social is 18% over budget** with four days left: $41.3k spent of a $35k budget.

- LinkedIn accounts for most of the overspend ($27.9k of $22k).
- Cost per lead rose from $142 to $171 since the new creative went live on 14 Nov.
- Meta is on budget at $13.4k and its cost per lead fell to $64.

I would pause the two LinkedIn campaigns with a cost per lead above $250; together they cost $6.1k this month and brought 19 leads."""
            add_message(
                sid, "assistant", reply, ago(days=1, hours=7, minutes=-1), parts=[{"type": "text", "text": reply}]
            )
            mark_all_read(marketing["id"])
            agent_post(
                sid,
                "Heads up: Google Ads crossed 90% of its monthly budget this morning, with 3 days left in the month.",
                ago(hours=5),
            )
        seed_run(
            marketing,
            dev_id,
            None,
            "How is paid social doing against budget this month?",
            "succeeded",
            ago(days=1, hours=7, minutes=1),
            minutes=0.8,
            trigger_kind="chat",
            summary="Paid social 18% over budget.",
            triggered_by=dev_id,
            answer="Paid social is 18% over budget with four days left.",
        )

    s_long = ensure_schedule(
        long_agent, "Quarterly review draft", "cron 0 6 1 1,4,7,10 *", "Prepare the quarterly regional sales review."
    )
    if not has_runs(long_agent["id"]):
        backdate_agent(long_agent["id"], ago(days=120), ago(days=20))
        start = datetime(NOW.year, 10, 1, 4, 0, 1, tzinfo=UTC)
        seed_run(
            long_agent,
            dev_id,
            s_long,
            "Prepare the quarterly regional sales review.",
            "succeeded",
            start,
            minutes=11.5,
            summary="Q3 review drafted; APAC coverage below 3x.",
            headline="Q3 review ready; APAC coverage at 2.4x",
            report_kind="findings",
            answer="The Q3 regional review is ready. EMEA and North America are above 3x coverage; **APAC is at 2.4x** and needs attention.",
        )
        stamp_schedule(s_long, start)

    backdate_agent(board["id"], ago(days=2), ago(days=2))

    print("== Agnes (default agent) conversation")
    seed_agnes(default_id)

    print("== Dana's shared agents")
    dana_agents = [
        (
            "Expense policy checker",
            "expense-policy-checker",
            "Checks submitted expense reports against the travel and expense policy and explains every flag.",
            [finance["id"]],
            True,
        ),
        (
            "Vendor contract summarizer",
            "vendor-contract-summarizer",
            "Turns a vendor contract into a one-page summary: term, renewal, notice period, price changes and liability caps.",
            ["everyone"],
            False,
        ),
    ]
    for name, slug, desc, audience, listed in dana_agents:
        existing = agents_repo().get_by_slug(dana_id, slug, include_deleted=False)
        if existing is None:
            aid = str(uuid.uuid4())
            agents_repo().create(
                id=aid,
                owner_user_id=dana_id,
                name=name,
                slug=slug,
                description=desc,
                system_prompt=desc,
                role="Finance operations",
                status="ready",
            )
            backdate_agent(aid, ago(days=45), ago(days=6))
        else:
            aid = existing["id"]
        call("PUT", f"/api/sharing/agent/{aid}", json={"group_ids": audience})
        if listed:
            call("PUT", f"/api/v1/agents/{aid}/listing", json={"listed": True})
    print("done")


if __name__ == "__main__":
    main()
