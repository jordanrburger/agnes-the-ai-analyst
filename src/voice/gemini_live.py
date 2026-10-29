from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.instance_config import coerce_flag_value, get_value
from src.voice.provider import (
    END_CALL_DESCRIPTION,
    END_CALL_TOOL,
    AudioOut,
    FunctionCall,
    GoAway,
    InputTranscript,
    Interrupted,
    OutputTranscript,
    ProviderClosed,
    ProviderEvent,
    ProviderSessionConfig,
    ResumptionHandle,
    ToolCall,
    TurnComplete,
    Usage,
)

DEFAULT_BASE_URL = "wss://generativelanguage.googleapis.com"
INPUT_AUDIO_MIME = "audio/pcm;rate=16000"

_LANGUAGE_CODES = {"cs": "cs-CZ", "en": "en-US"}
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s*$")
_USAGE_FIELDS = {"promptTokensDetails": "input", "responseTokensDetails": "output"}
_MODALITIES = {"AUDIO": "audio", "TEXT": "text"}


class GeminiLiveError(RuntimeError):
    pass


def _language_code(language: str) -> str:
    return _LANGUAGE_CODES.get(language.lower(), language)


def _input_transcription(language: str) -> dict[str, Any]:
    if not coerce_flag_value(get_value("voice", "transcription_language_hint", default=False), False):
        return {}
    code = _LANGUAGE_CODES.get(language.lower())
    return {"languageCodes": [code]} if code else {}


def build_setup_message(cfg: ProviderSessionConfig) -> dict[str, Any]:
    resumption: dict[str, Any] = {}
    if cfg.resumption_handle:
        resumption["handle"] = cfg.resumption_handle
    return {
        "setup": {
            "model": f"models/{cfg.model}",
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": cfg.voice_name}},
                    "languageCode": _language_code(cfg.language),
                },
            },
            "systemInstruction": {"parts": [{"text": cfg.system_instruction}]},
            "inputAudioTranscription": _input_transcription(cfg.language),
            "outputAudioTranscription": {},
            "contextWindowCompression": {"slidingWindow": {}},
            "sessionResumption": resumption,
            "realtimeInputConfig": {"automaticActivityDetection": {}},
            "tools": [
                {
                    "functionDeclarations": [
                        {
                            "name": END_CALL_TOOL,
                            "description": END_CALL_DESCRIPTION,
                            "parameters": {
                                "type": "OBJECT",
                                "properties": {
                                    "reason": {
                                        "type": "STRING",
                                        "description": "Why the call ends, for example: the caller said goodbye.",
                                    }
                                },
                            },
                        }
                    ]
                }
            ],
        }
    }


def _parse_duration(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    match = _DURATION.match(str(value or ""))
    return float(match.group(1)) if match else 0.0


def _usage_tokens(usage: dict[str, Any]) -> dict[str, int]:
    tokens: dict[str, int] = {}
    for field_name, direction in _USAGE_FIELDS.items():
        for detail in usage.get(field_name) or []:
            modality = _MODALITIES.get(str(detail.get("modality", "")).upper())
            if modality is None:
                continue
            key = f"{direction}_{modality}"
            tokens[key] = tokens.get(key, 0) + int(detail.get("tokenCount") or 0)
    return tokens


def _server_content_events(content: dict[str, Any]) -> list[ProviderEvent]:
    events: list[ProviderEvent] = []
    if content.get("interrupted"):
        events.append(Interrupted())
    for part in (content.get("modelTurn") or {}).get("parts") or []:
        inline = part.get("inlineData") or {}
        data = inline.get("data")
        if data and str(inline.get("mimeType", "audio/pcm")).startswith("audio/pcm"):
            events.append(AudioOut(base64.b64decode(data)))
    input_text = (content.get("inputTranscription") or {}).get("text")
    if input_text:
        events.append(InputTranscript(input_text))
    output_text = (content.get("outputTranscription") or {}).get("text")
    if output_text:
        events.append(OutputTranscript(output_text))
    if content.get("turnComplete"):
        events.append(TurnComplete())
    return events


def _tool_call(tool_call: dict[str, Any]) -> ToolCall | None:
    calls = tuple(
        FunctionCall(
            id=str(call.get("id") or ""),
            name=str(call.get("name") or ""),
            args=call.get("args") if isinstance(call.get("args"), dict) else {},
        )
        for call in tool_call.get("functionCalls") or []
        if isinstance(call, dict)
    )
    return ToolCall(calls) if calls else None


def parse_server_message(msg: dict[str, Any]) -> list[ProviderEvent]:
    events: list[ProviderEvent] = []
    content = msg.get("serverContent")
    if isinstance(content, dict):
        events.extend(_server_content_events(content))
    tool_call = msg.get("toolCall")
    if isinstance(tool_call, dict):
        parsed = _tool_call(tool_call)
        if parsed is not None:
            events.append(parsed)
    go_away = msg.get("goAway")
    if isinstance(go_away, dict):
        events.append(GoAway(_parse_duration(go_away.get("timeLeft"))))
    update = msg.get("sessionResumptionUpdate")
    if isinstance(update, dict) and update.get("resumable") and update.get("newHandle"):
        events.append(ResumptionHandle(str(update["newHandle"])))
    usage = msg.get("usageMetadata")
    if isinstance(usage, dict):
        tokens = _usage_tokens(usage)
        if tokens:
            events.append(Usage(tokens))
    return events


def _decode(raw: str | bytes) -> dict[str, Any]:
    decoded = json.loads(raw)
    return decoded if isinstance(decoded, dict) else {}


class GeminiLiveSession:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws

    async def send_audio(self, pcm16k: bytes) -> None:
        payload = {
            "realtimeInput": {"audio": {"data": base64.b64encode(pcm16k).decode("ascii"), "mimeType": INPUT_AUDIO_MIME}}
        }
        await self._ws.send(json.dumps(payload))

    async def send_text_turn(self, text: str) -> None:
        payload = {"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}}
        await self._ws.send(json.dumps(payload))

    async def send_tool_response(self, call: FunctionCall, response: dict[str, Any]) -> None:
        payload = {"toolResponse": {"functionResponses": [{"id": call.id, "name": call.name, "response": response}]}}
        await self._ws.send(json.dumps(payload))

    async def events(self) -> AsyncIterator[ProviderEvent]:
        try:
            async for raw in self._ws:
                for event in parse_server_message(_decode(raw)):
                    yield event
        except ConnectionClosed as exc:
            yield ProviderClosed(_close_error(exc))
            return
        yield ProviderClosed(None)

    async def close(self) -> None:
        await self._ws.close()


def _close_error(exc: ConnectionClosed) -> str | None:
    if exc.rcvd is None:
        return "connection_lost"
    if exc.rcvd.code in (1000, 1001):
        return None
    return f"{exc.rcvd.code}: {exc.rcvd.reason}"


class GeminiLiveProvider:
    def __init__(self, base_url: str = DEFAULT_BASE_URL, connect_timeout_s: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._connect_timeout_s = connect_timeout_s

    def url(self, api_version: str) -> str:
        return f"{self._base_url}/ws/google.ai.generativelanguage.{api_version}.GenerativeService.BidiGenerateContent"

    async def connect(self, cfg: ProviderSessionConfig) -> GeminiLiveSession:
        ws = await asyncio.wait_for(
            connect(self.url(cfg.api_version), additional_headers={"x-goog-api-key": cfg.api_key}, max_size=None),
            timeout=self._connect_timeout_s,
        )
        try:
            await ws.send(json.dumps(build_setup_message(cfg)))
            await asyncio.wait_for(self._await_setup_complete(ws), timeout=self._connect_timeout_s)
        except BaseException:
            await ws.close()
            raise
        return GeminiLiveSession(ws)

    async def _await_setup_complete(self, ws: ClientConnection) -> None:
        try:
            async for raw in ws:
                if "setupComplete" in _decode(raw):
                    return
        except ConnectionClosed as exc:
            raise GeminiLiveError(_close_error(exc) or "closed_before_setup") from exc
        raise GeminiLiveError("closed_before_setup")
