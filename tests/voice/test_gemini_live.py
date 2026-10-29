from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from websockets.asyncio.server import serve

from src.voice.gemini_live import GeminiLiveProvider, build_setup_message, parse_server_message
from src.voice.provider import END_CALL_TOOL, FunctionCall, GoAway, Interrupted, ProviderSessionConfig, ToolCall, Usage


def cfg(**overrides: Any) -> ProviderSessionConfig:
    values: dict[str, Any] = {
        "model": "gemini-3.1-flash-live-preview",
        "api_version": "v1alpha",
        "api_key": "k",
        "system_instruction": "Be brief.",
        "voice_name": "Puck",
        "language": "cs",
        "resumption_handle": None,
    }
    values.update(overrides)
    return ProviderSessionConfig(**values)


def test_setup_has_resumption_compression_and_transcription():
    msg = build_setup_message(cfg(resumption_handle=None))["setup"]
    assert msg["contextWindowCompression"] and msg["inputAudioTranscription"] == {}
    assert msg["outputAudioTranscription"] == {}
    assert msg["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert "handle" not in msg["sessionResumption"]
    assert build_setup_message(cfg(resumption_handle="h1"))["setup"]["sessionResumption"]["handle"] == "h1"


def test_parse_interrupted_goaway_usage():
    events = parse_server_message(
        {
            "serverContent": {"interrupted": True},
            "goAway": {"timeLeft": "5s"},
            "usageMetadata": {"responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 40}]},
        }
    )
    assert Interrupted() in events and GoAway(5.0) in events and Usage({"output_audio": 40}) in events


def test_setup_declares_the_end_call_tool_with_a_gemini_schema():
    tools = build_setup_message(cfg())["setup"]["tools"]
    [declaration] = tools[0]["functionDeclarations"]
    assert declaration["name"] == END_CALL_TOOL == "end_call"
    assert declaration["description"]
    assert declaration["parameters"]["type"] == "OBJECT"
    assert declaration["parameters"]["properties"]["reason"]["type"] == "STRING"


def test_parse_tool_call():
    events = parse_server_message(
        {"toolCall": {"functionCalls": [{"id": "fc-1", "name": "end_call", "args": {}}, {"name": "x"}]}}
    )
    assert events == [ToolCall((FunctionCall("fc-1", "end_call"), FunctionCall("", "x")))]


@dataclass
class _Recorder:
    first_message: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    path: str = ""


def test_provider_sends_setup_first_and_key_in_header():
    recorder = _Recorder()

    async def handler(ws: Any) -> None:
        recorder.headers = {k.lower(): v for k, v in ws.request.headers.raw_items()}
        recorder.path = ws.request.path
        recorder.first_message = json.loads(await ws.recv())
        await ws.send(json.dumps({"setupComplete": {}}))
        await ws.wait_closed()

    async def run() -> None:
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            session = await GeminiLiveProvider(base_url=f"ws://127.0.0.1:{port}").connect(cfg())
            await session.close()

    asyncio.run(run())
    assert recorder.first_message.keys() == {"setup"}
    assert recorder.headers["x-goog-api-key"] == "k" and "key=" not in recorder.path


def test_session_sends_tool_response():
    received: list[dict[str, Any]] = []
    arrived: dict[str, asyncio.Event] = {}

    async def handler(ws: Any) -> None:
        await ws.recv()
        await ws.send(json.dumps({"setupComplete": {}}))
        received.append(json.loads(await ws.recv()))
        arrived["tool_response"].set()
        await ws.wait_closed()

    async def run() -> None:
        arrived["tool_response"] = asyncio.Event()
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            session = await GeminiLiveProvider(base_url=f"ws://127.0.0.1:{port}").connect(cfg())
            await session.send_tool_response(FunctionCall("fc-1", "end_call"), {"result": "ok"})
            await asyncio.wait_for(arrived["tool_response"].wait(), timeout=5)
            await session.close()

    asyncio.run(run())
    assert received == [
        {"toolResponse": {"functionResponses": [{"id": "fc-1", "name": "end_call", "response": {"result": "ok"}}]}}
    ]


@pytest.mark.parametrize("hint", [False, True])
@pytest.mark.parametrize(
    ("language", "hinted"),
    [("cs", {"languageCodes": ["cs-CZ"]}), ("en", {"languageCodes": ["en-US"]}), ("de", {}), ("", {})],
)
def test_input_transcription_names_the_call_language_only_when_enabled_and_known(monkeypatch, hint, language, hinted):
    monkeypatch.setattr(
        "src.voice.gemini_live.get_value",
        lambda *keys, default=None: hint if keys[-1] == "transcription_language_hint" else default,
    )
    msg = build_setup_message(cfg(language=language))["setup"]
    assert msg["inputAudioTranscription"] == (hinted if hint else {})
    assert msg["outputAudioTranscription"] == {}
