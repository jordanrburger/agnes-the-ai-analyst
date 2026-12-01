from __future__ import annotations

import asyncio

from app.worker.registry import Deferred

RESULT_GRACE_S = 60


def run_agent_message_deliver(payload: dict, timeout_s: int) -> dict | Deferred:
    from app.chat import agent_message_delivery
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    clean = agent_message_delivery.validate_payload(payload)
    manager = get_current_chat_manager()
    loop = get_current_chat_loop()
    if manager is None or loop is None:
        raise RuntimeError("agent-message-deliver: chat is disabled on this worker process")
    future = asyncio.run_coroutine_threadsafe(agent_message_delivery.deliver(manager, clean, timeout_s), loop)
    return future.result(timeout=timeout_s + RESULT_GRACE_S)
