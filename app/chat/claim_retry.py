from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

CLAIM_BUSY_ATTEMPTS = 3
CLAIM_BUSY_WAIT_SECONDS = 10.0
CLAIM_BUSY_DELAY_SECONDS = 0.5


async def claim_holder_let_go(app: Any, busy: Any) -> bool:
    from app.chat.manager import is_user_message_claimed

    deadline = time.monotonic() + CLAIM_BUSY_WAIT_SECONDS
    while True:
        if app.state.chat_repo.get_message_by_client_msg_id(busy.chat_id, busy.client_msg_id) is not None:
            return False
        if not await is_user_message_claimed(busy.chat_id, busy.client_msg_id):
            return True
        if time.monotonic() >= deadline:
            raise busy
        await asyncio.sleep(CLAIM_BUSY_DELAY_SECONDS)


async def send_retrying_claim_busy(app: Any, make_send: Callable[[], Awaitable[Any]]) -> None:
    from app.chat.manager import UserMessageClaimBusy

    last_busy: UserMessageClaimBusy | None = None
    for _ in range(CLAIM_BUSY_ATTEMPTS):
        try:
            await make_send()
            return
        except UserMessageClaimBusy as busy:
            last_busy = busy
            if not await claim_holder_let_go(app, busy):
                return
    if last_busy is not None:
        raise last_busy
