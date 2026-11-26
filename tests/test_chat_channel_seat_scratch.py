import asyncio

import pytest

from app.chat.channel_seat import ChannelBufferSink


def _answer(segments, content):
    async def _run():
        sink = ChannelBufferSink("t")
        for text in segments:
            await sink.send_json({"type": "token", "text": text})
            await sink.send_json({"type": "tool_call"})
        await sink.send_json({"type": "assistant_message", "content": content})
        return sink.answer

    return asyncio.run(_run())


@pytest.mark.parametrize(
    ("segment", "content", "delivered"),
    [
        ("Revenue was $10m.", "Revenue was $10m.\n\nProfit was $2m.", "Revenue was $10m.\n\nProfit was $2m."),
        (
            "Running costs fell 20%.",
            "Running costs fell 20%.\n\nProfit was $2m.",
            "Running costs fell 20%.\n\nProfit was $2m.",
        ),
        ("Let me check the numbers.", "Let me check the numbers.\n\nProfit was $2m.", "Profit was $2m."),
        ("First, I will check revenue.", "First, I will check revenue.\n\nRevenue was $10m.", "Revenue was $10m."),
    ],
)
def test_only_a_lead_in_note_before_a_tool_call_is_dropped_from_the_answer(segment, content, delivered):
    assert _answer([segment], content) == delivered
