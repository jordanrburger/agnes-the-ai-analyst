from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from collections import defaultdict
from collections.abc import Callable
from datetime import date
from typing import Any

MODE_LIVE = "live"
MODE_RECORD = "record"
MODE_REPLAY = "replay"
MODES = (MODE_LIVE, MODE_RECORD, MODE_REPLAY)

_ID = re.compile(
    r"\b(?:[a-z][a-z0-9]{1,11}_[0-9a-f]{8,40}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b"
)
_TIME = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?")


class RecordingMismatch(RuntimeError):
    pass


def _ids(text: str) -> list[str]:
    return list(dict.fromkeys(_ID.findall(text)))


_RUN_DAY = re.compile(r"(Conversation date: )\d{4}-\d{2}-\d{2}")


def _masked(text: str | None) -> str:
    return _RUN_DAY.sub(r"\1<run day>", _TIME.sub("<time>", _ID.sub("<id>", text or "")))


_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _run_day(text: str) -> date | None:
    found = _RUN_DAY.search(text)
    return date.fromisoformat(found.group(0).rsplit(" ", 1)[-1]) if found else None


def _shifted(text: str, prompt: str, then: date | None, now: date | None) -> str:
    if then is None or now is None or then == now:
        return text
    stated = set(_DATE.findall(_RUN_DAY.sub("", prompt)))
    delta = now - then

    def shift(found: re.Match[str]) -> str:
        value = found.group(1)
        if value in stated:
            return value
        try:
            return (date.fromisoformat(value) + delta).isoformat()
        except ValueError:
            return value

    return _DATE.sub(shift, text)


def _text(request: dict[str, Any]) -> str:
    return f"{request.get('system') or ''}\n{request.get('prompt') or ''}"


def request_digest(request: dict[str, Any]) -> str:
    body = {
        "system": _masked(request.get("system")),
        "prompt": _masked(request.get("prompt")),
        "schema_name": request.get("schema_name"),
        "json_schema": request.get("json_schema"),
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _real(ids: list[str]) -> list[str]:
    from src.brain_testing.context import real_data_only
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    if not ids:
        return []
    with real_data_only():
        found = memory_items_repo().existing_ids(ids, reader=MemoryReader.organisation())
    return [item_id for item_id in ids if item_id in found]


def _purpose() -> str:
    from src.observability.llm_context import current_llm_context

    return str(current_llm_context().purpose or "")


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def call(self, request: dict[str, Any], live: Callable[[], dict]) -> dict:
        response = live()
        ids = _ids(_text(request))
        entry = {
            "purpose": _purpose(),
            "digest": request_digest(request),
            "ids": ids,
            "real": _real(ids),
            "day": (day.isoformat() if (day := _run_day(_text(request))) else None),
            "response": copy.deepcopy(response),
        }
        with self._lock:
            self.calls.append(entry)
        return response


class Player:
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self._by_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for entry in calls:
            self._by_key[(str(entry.get("purpose") or ""), str(entry["digest"]))].append(entry)
        self._used: dict[tuple[str, str], int] = defaultdict(int)
        self._lock = threading.Lock()
        self.replayed = 0
        self.missed = 0

    def _miss(self, why: str) -> RecordingMismatch:
        with self._lock:
            self.missed += 1
        return RecordingMismatch(why)

    def call(self, request: dict[str, Any], live: Callable[[], dict]) -> dict:
        key = (_purpose(), request_digest(request))
        with self._lock:
            entries = self._by_key.get(key) or []
            index = self._used[key]
            if index < len(entries):
                self._used[key] = index + 1
                self.replayed += 1
        if index >= len(entries):
            raise self._miss(f"the recording has no answer for this {key[0] or 'model'} call")
        entry = entries[index]
        now = _ids(_text(request))
        then = [str(i) for i in entry.get("ids") or []]
        real = {str(i) for i in entry.get("real") or []}
        if len(now) != len(then) or any(old in real and new != old for old, new in zip(then, now, strict=True)):
            raise self._miss(f"this {key[0] or 'model'} call names other records than the recording")
        mapping = dict(zip(then, now, strict=True))
        text = _ID.sub(lambda m: mapping.get(m.group(0), m.group(0)), json.dumps(entry["response"]))
        then_day = date.fromisoformat(str(entry["day"])) if entry.get("day") else None
        return json.loads(_shifted(text, _text(request), then_day, _run_day(_text(request))))
