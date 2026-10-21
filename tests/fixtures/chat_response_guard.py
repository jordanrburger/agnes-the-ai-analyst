from __future__ import annotations

import json

import fastapi.routing
import pytest
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

GUARDED_PREFIX = "/api/chat"


def _returned_a_model(content: object) -> bool:
    if isinstance(content, BaseModel):
        return True
    return isinstance(content, list) and any(isinstance(item, BaseModel) for item in content)


@pytest.fixture(autouse=True)
def chat_responses_keep_every_field(monkeypatch):
    drift: list[tuple[str, object, object]] = []
    serialize = fastapi.routing.serialize_response

    async def _served_unchanged(**kwargs):
        served = await serialize(**kwargs)
        path = str((kwargs.get("endpoint_ctx") or {}).get("path", ""))
        content = kwargs["response_content"]
        if kwargs.get("field") is None or not path.startswith(GUARDED_PREFIX) or _returned_a_model(content):
            return served
        returned = jsonable_encoder(content)
        sent = jsonable_encoder(json.loads(served) if isinstance(served, (bytes, bytearray)) else served)
        if returned != sent:
            drift.append((path, returned, sent))
        return served

    monkeypatch.setattr(fastapi.routing, "serialize_response", _served_unchanged)
    yield
    assert not drift, (
        "a typed /api/chat route served something other than what it returned — its response_model "
        "drops or changes a field; declare it on the model:\n"
        + "\n".join(f"{path}\n  returned: {returned}\n  served:   {sent}" for path, returned, sent in drift)
    )
