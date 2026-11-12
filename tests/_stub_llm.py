from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

BASE_URL = "http://llm.test/v1"


def _completion(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "stub",
            "object": "chat.completion",
            "created": 0,
            "model": "stub-model",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
        },
    )


def stub_extractor(answer: Callable[[str], Any]):
    import openai

    from connectors.llm.openai_compat import OpenAICompatExtractor

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompt = body["messages"][-1]["content"]
        reply = answer(prompt)
        if isinstance(reply, httpx.Response):
            return reply
        if isinstance(reply, Exception):
            raise reply
        return _completion(reply if isinstance(reply, str) else json.dumps(reply))

    extractor = OpenAICompatExtractor(api_key="stub", base_url=BASE_URL, model="stub-model", structured_output="strict")
    extractor._client = openai.OpenAI(
        api_key="stub",
        base_url=BASE_URL,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return extractor
