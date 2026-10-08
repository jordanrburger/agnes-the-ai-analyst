from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ProviderSessionConfig:
    model: str
    api_version: str
    api_key: str
    system_instruction: str
    voice_name: str
    language: str
    resumption_handle: str | None = None


@dataclass(frozen=True)
class AudioOut:
    pcm24k: bytes


@dataclass(frozen=True)
class InputTranscript:
    text: str


@dataclass(frozen=True)
class OutputTranscript:
    text: str


@dataclass(frozen=True)
class TurnComplete:
    pass


@dataclass(frozen=True)
class Interrupted:
    pass


@dataclass(frozen=True)
class GoAway:
    time_left_s: float


@dataclass(frozen=True)
class ResumptionHandle:
    handle: str


@dataclass(frozen=True)
class Usage:
    tokens: dict[str, int]


@dataclass(frozen=True)
class ProviderClosed:
    error: str | None


ProviderEvent = (
    AudioOut
    | InputTranscript
    | OutputTranscript
    | TurnComplete
    | Interrupted
    | GoAway
    | ResumptionHandle
    | Usage
    | ProviderClosed
)


class ProviderSession(Protocol):
    async def send_audio(self, pcm16k: bytes) -> None: ...

    async def send_text_turn(self, text: str) -> None: ...

    def events(self) -> AsyncIterator[ProviderEvent]: ...

    async def close(self) -> None: ...


class VoiceProvider(Protocol):
    async def connect(self, cfg: ProviderSessionConfig) -> ProviderSession: ...
