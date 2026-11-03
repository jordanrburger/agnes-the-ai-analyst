from __future__ import annotations

import threading
import time

import httpx
import pytest

from src.artifacts import search_models


class _HeadersNeverArrive(httpx.BaseTransport):
    def __init__(self) -> None:
        self.started = threading.Event()
        self.closed = threading.Event()
        self.unblocked_by_close = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.started.set()
        self.unblocked_by_close = self.closed.wait(5)
        raise httpx.ReadError("connection closed", request=request)

    def close(self) -> None:
        self.closed.set()


def _free_slots() -> int:
    taken = 0
    while search_models._SLOTS.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        search_models._SLOTS.release()
    return taken


def test_a_timed_out_call_waiting_for_headers_frees_its_model_slot(monkeypatch):
    transport = _HeadersNeverArrive()
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    monkeypatch.setattr(
        search_models,
        "_client",
        lambda timeout_s, headers: httpx.Client(transport=transport, headers=headers, timeout=timeout_s),
    )
    assert _free_slots() == search_models.MODEL_CALL_SLOTS

    with pytest.raises(search_models.SearchModelSkipped):
        search_models._post("http://model.invalid/v1/embeddings", {"input": ["q"]}, time.monotonic() + 0.05)

    assert transport.started.is_set()
    assert transport.closed.wait(1)
    give_up = time.monotonic() + 1
    while _free_slots() < search_models.MODEL_CALL_SLOTS and time.monotonic() < give_up:
        time.sleep(0.002)
    assert _free_slots() == search_models.MODEL_CALL_SLOTS
    assert transport.unblocked_by_close
