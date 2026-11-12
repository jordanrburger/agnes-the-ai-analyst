from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any

from src.voice.provider import FunctionCall, ProviderClosed, ProviderEvent, ProviderSessionConfig

ScriptItem = ProviderEvent | Callable[["FakeProviderSession"], Any]


class FakeProviderSession:
    def __init__(self, provider: FakeVoiceProvider, cfg: ProviderSessionConfig) -> None:
        self.provider = provider
        self.cfg = cfg
        self.closed = False

    async def send_audio(self, pcm16k: bytes) -> None:
        self.provider.sent_audio.append(pcm16k)

    async def send_text_turn(self, text: str) -> None:
        self.provider.text_turns.append(text)

    async def send_tool_response(self, call: FunctionCall, response: dict[str, Any]) -> None:
        self.provider.tool_responses.append((call.id, call.name, response))

    async def events(self) -> AsyncIterator[ProviderEvent]:
        for item in self.provider.script:
            if self.closed:
                break
            if callable(item):
                result = item(self)
                if inspect.isawaitable(result):
                    result = await result
                if result is not None:
                    yield result
            else:
                yield item
        yield ProviderClosed(None)

    async def close(self) -> None:
        self.closed = True


class FakeVoiceProvider:
    def __init__(self, script: list[ScriptItem] | None = None) -> None:
        self.script: list[ScriptItem] = list(script or [])
        self.sent_audio: list[bytes] = []
        self.text_turns: list[str] = []
        self.tool_responses: list[tuple[str, str, dict[str, Any]]] = []
        self.connect_configs: list[ProviderSessionConfig] = []
        self.sessions: list[FakeProviderSession] = []

    async def connect(self, cfg: ProviderSessionConfig) -> FakeProviderSession:
        self.connect_configs.append(cfg)
        session = FakeProviderSession(self, cfg)
        self.sessions.append(session)
        return session
