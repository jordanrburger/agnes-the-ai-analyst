"""The lifespan must actually drain cloud-chat sessions on shutdown (#2480).

``ChatManager.shutdown()`` has always implemented the graceful drain — pause
the sessions so they survive the restart with memory and running processes
intact, or kill them after a user-facing "server restarting" notice so a
client whose turn was in flight unwedges its composer instead of sitting in
the "running" state forever. It was simply never called outside
``tests/test_chat_manager.py``: the lifespan's teardown cancelled the
background loops, flushed usage, closed the databases, and never referenced
``chat_manager``. Every one of those behaviours was therefore verified in
isolation and unreachable in production.

This runs the REAL ASGI lifespan and asserts on the teardown's observable
effects rather than on the source of ``app/main.py``. One test, one lifespan:
entering it is expensive (full startup), and the three claims share a single
teardown. ``seeded_app_fresh`` — not the session-shared app — because the
streamable MCP session manager may be entered only once per app instance.
"""

from __future__ import annotations

from app.api import health_probes


class _FakeChatManager:
    """Records what the lifespan asked of it."""

    def __init__(self) -> None:
        self.calls: list[float | None] = []

    async def shutdown(self, *, budget_s: float | None = None) -> None:
        self.calls.append(budget_s)


def test_lifespan_shutdown_drains_the_chat_manager(seeded_app_fresh):
    from app.chat.manager import get_current_chat_manager, set_current_chat_manager

    client = seeded_app_fresh["client"]
    mgr = _FakeChatManager()

    with client:
        client.app.state.chat_manager = mgr
        set_current_chat_manager(mgr)  # type: ignore[arg-type]
        assert get_current_chat_manager() is mgr
        assert mgr.calls == [], "the drain belongs to teardown, not startup"

    # 1. The wiring itself — the whole point of #2480.
    assert len(mgr.calls) == 1, "lifespan teardown must drain the chat manager exactly once"

    # 2. Bounded by what is LEFT of the one shared shutdown budget — not a
    #    fresh full one, and not unbounded. Pausing N sandboxes is N remote
    #    round-trips; an unbounded wait here is how a graceful stop becomes
    #    the SIGKILL it exists to avoid.
    (budget,) = mgr.calls
    assert budget is not None, "an unbounded drain can outlive the container's stop_grace_period"
    assert 0.0 <= budget <= health_probes._drain_timeout_s()

    # 3. The worker loop is cancelled AFTER the chat drain and its
    #    `agent_response` handler resolves chat through the process-wide
    #    singleton, so the drained manager must not still be handed out.
    #    None is a state that path already answers cleanly (503 chat_disabled).
    assert get_current_chat_manager() is None


def test_chat_shutting_down_maps_to_a_retryable_503(shared_app):
    """A caller that reaches the manager after the drain armed gets a typed,
    retryable answer rather than a generic 500 — the condition is transient by
    definition (a replacement process is coming up), so an agent-API client or
    a background job should retry, not treat it as its own request's fault."""
    import asyncio
    import json

    from app.chat.manager import ChatShuttingDown

    handler = shared_app.exception_handlers[ChatShuttingDown]
    response = asyncio.run(handler(None, ChatShuttingDown("the chat server is shutting down; cannot attach")))

    assert response.status_code == 503
    assert json.loads(response.body)["error"] == "chat_shutting_down"
    assert response.headers["Retry-After"] == "5"
