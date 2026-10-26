from __future__ import annotations

REQUIRED_SWITCHES = ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs")


def autonomous_agent_enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return bool(use_pg()) and all(bool(switch_value(name)) for name in REQUIRED_SWITCHES)
