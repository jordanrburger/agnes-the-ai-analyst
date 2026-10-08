from __future__ import annotations

import asyncio
import os

import pytest

from src.voice.gemini_live import GeminiLiveProvider
from src.voice.provider import AudioOut, ProviderClosed, ProviderSessionConfig

API_KEY = os.environ.get("AGNES_TEST_GEMINI_API_KEY", "")

pytestmark = pytest.mark.skipif(not API_KEY, reason="AGNES_TEST_GEMINI_API_KEY not set")


def test_live_session_speaks_after_opening_turn():
    cfg = ProviderSessionConfig(
        model="gemini-3.1-flash-live-preview",
        api_version="v1alpha",
        api_key=API_KEY,
        system_instruction="You are a friendly assistant. Answer in one short sentence.",
        voice_name="Puck",
        language="cs",
        resumption_handle=None,
    )

    async def first_audio() -> AudioOut | None:
        session = await GeminiLiveProvider().connect(cfg)
        try:
            await session.send_text_turn("Ahoj, představ se prosím.")
            async for event in session.events():
                if isinstance(event, AudioOut) and event.pcm24k:
                    return event
                if isinstance(event, ProviderClosed):
                    return None
            return None
        finally:
            await session.close()

    audio = asyncio.run(asyncio.wait_for(first_audio(), timeout=10))
    assert audio is not None
