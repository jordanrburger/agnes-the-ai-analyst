from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import struct
import zlib
from dataclasses import replace

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from PIL import Image

from app import instance_config, switches
from connectors.mcp.client import ImageOmission, RawImage, ToolCallResult
from src import mcp_images
from src.mcp_images import (
    ImagePolicy,
    image_policy,
    image_summary,
    select_images,
    with_image_summary,
    without_image_data,
    without_image_data_in_text,
)

POLICY = ImagePolicy(
    enabled=True,
    max_bytes=3_500_000,
    max_call_bytes=7_000_000,
    max_count=4,
    max_side=8000,
    max_pixels=20_000_000,
)


def _encoded(fmt: str = "PNG", size: tuple[int, int] = (4, 4), frames: int = 1) -> str:
    buf = io.BytesIO()
    if frames > 1:
        images = [Image.new("RGB", size, (i * 60, 0, 0)) for i in range(frames)]
        images[0].save(buf, fmt, save_all=True, append_images=images[1:])
    else:
        Image.new("RGB", size, (255, 0, 0)).save(buf, fmt)
    return base64.b64encode(buf.getvalue()).decode()


def _png(**kwargs) -> RawImage:
    return RawImage("image/png", _encoded("PNG", **kwargs))


def _result(*images: RawImage, omissions=(), is_error: bool = False) -> ToolCallResult:
    return ToolCallResult(text="", data=None, is_error=is_error, images=tuple(images), image_omissions=tuple(omissions))


def _select(result: ToolCallResult, *, policy: ImagePolicy = POLICY):
    return select_images(result, pii_fields=None, is_error=result.is_error, policy=policy)


def _png_with_chunk(kind: bytes, body: bytes, size: tuple[int, int] = (4, 4)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (0, 128, 255)).save(buf, "PNG")
    png = buf.getvalue()
    if not kind:
        return png
    chunk = struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    end_of_ihdr = 8 + 4 + 4 + 13 + 4
    return png[:end_of_ihdr] + chunk + png[end_of_ihdr:]


def test_each_image_check_withholds_with_its_reason_and_valid_variants_are_delivered():
    truncated = _png_with_chunk(b"", b"", (32, 32))
    truncated = truncated[: truncated.index(b"IDAT") + 4]
    compact = _encoded()
    wrapped = "\r\n".join(compact[i : i + 20] for i in range(0, len(compact), 20))
    withheld_cases = [
        (RawImage("image/svg+xml", base64.b64encode(b"<svg xmlns='x'/>").decode()), POLICY, "unsupported_type"),
        (RawImage("image/png", "data:image/png;base64," + compact), POLICY, "bad_base64"),
        (RawImage("image/png", "not base64 at all!"), POLICY, "bad_base64"),
        (RawImage("image/jpeg", compact), POLICY, "type_mismatch"),
        (RawImage("image/png", base64.b64encode(b"\x89PNG\r\n\x1a\nnot really").decode()), POLICY, "undecodable"),
        (RawImage("image/png", base64.b64encode(truncated).decode()), POLICY, "undecodable"),
        (RawImage("image/gif", _encoded("GIF", frames=3)), POLICY, "animated"),
        (_png(size=(10, 2)), replace(POLICY, max_side=5), "bad_dimensions"),
        (_png(size=(10, 10)), replace(POLICY, max_pixels=50), "bad_dimensions"),
        (_png(size=(64, 64)), replace(POLICY, max_bytes=10), "too_large"),
    ]
    for image, policy, reason in withheld_cases:
        outcome = _select(_result(image), policy=policy)
        assert (outcome.delivered, [w.reason for w in outcome.withheld]) == ((), [reason]), reason

    delivered = _select(
        _result(
            RawImage("image/png", wrapped),
            RawImage(" Image/PNG ; charset=x", compact),
            omissions=[ImageOmission("too_large", 12_000_000)],
        )
    )
    assert [(d.mime_type, d.data) for d in delivered.delivered] == [("image/png", compact), ("image/png", compact)]
    assert delivered.delivered[0].size == len(base64.b64decode(compact))
    assert [w.reason for w in delivered.withheld] == ["too_large"]
    assert delivered.received == 3
    assert mcp_images.DEFAULT_MAX_PIXELS == 20_000_000


def test_count_and_call_total_are_enforced_before_decoding(monkeypatch):
    inspected: list[str] = []
    real = mcp_images._inspect

    def _counting(image, policy):
        inspected.append(image.data)
        return real(image, policy)

    monkeypatch.setattr(mcp_images, "_inspect", _counting)
    images = [_png() for _ in range(3)]
    by_count = _select(_result(*images), policy=replace(POLICY, max_count=1))
    assert [w.reason for w in by_count.withheld] == ["too_many", "too_many"]
    assert len(inspected) == 1

    inspected.clear()
    one = len(base64.b64decode(images[0].data))
    by_total = _select(_result(*images), policy=replace(POLICY, max_call_bytes=one * 2 + 1))
    assert len(by_total.delivered) == 2
    assert [w.reason for w in by_total.withheld] == ["call_total_exceeded"]
    assert len(inspected) == 2


def test_screening_never_raises_out_of_a_tool_call(monkeypatch):
    image = _png()

    class _Registry(dict):
        def __iter__(self):
            raise RuntimeError("dictionary changed size during iteration")

    with monkeypatch.context() as patched:
        patched.setattr(logging.Logger.manager, "loggerDict", _Registry(logging.Logger.manager.loggerDict))
        assert len(_select(_result(image)).delivered) == 1

    def _boom(*_args, **_kwargs):
        raise RuntimeError(f"cannot parse {image.data}")

    with monkeypatch.context() as patched:
        patched.setattr(mcp_images.Image, "open", _boom)
        assert [w.reason for w in _select(_result(image)).withheld] == ["undecodable"]

    with monkeypatch.context() as patched:
        patched.setattr(mcp_images, "DeliveredImage", _boom)
        assert [w.reason for w in _select(_result(image, image)).withheld] == ["undecodable", "undecodable"]


def test_image_bytes_never_reach_logs_reprs_or_audit_params(caplog):
    marker = "patient-alice-private"
    png = _png_with_chunk(b"iCCP", marker.encode() + b"\x00\x00" + zlib.compress(b"profile"))
    image = RawImage("image/png", base64.b64encode(png).decode())
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="PIL")
    caplog.set_level(logging.DEBUG, logger="PIL.PngImagePlugin")
    result = _result(image)
    outcome = _select(result)
    assert len(outcome.delivered) == 1
    params = outcome.audit_params()
    assert params == {
        "images_received": 1,
        "images_delivered": 1,
        "images_withheld": 0,
        "image_bytes_delivered": len(png),
        "image_withheld_reasons": [],
    }
    assert _select(_result()).audit_params() == {}
    assert marker not in caplog.text
    for text in (caplog.text, repr(result), repr(image), repr(outcome), str(params)):
        assert image.data not in text


def test_the_summary_line_says_what_was_delivered_and_what_was_withheld(monkeypatch):
    from src import mcp_tooling

    mixed = _select(_result(_png(), RawImage("image/svg+xml", "PHN2Zy8+")))
    line = image_summary(mixed)
    assert line.startswith("The tool returned 1 image (image/png")
    assert "1 image withheld: unsupported type" in line

    monkeypatch.setattr(mcp_tooling, "passthrough_max_chars", lambda: 1000)
    capped = with_image_summary("x" * 1000, mixed, tool_name="view")
    assert len(capped) <= 1000
    assert len(with_image_summary("x" * 1000, mixed, tool_name="v" * 800)) <= 1000
    assert capped.endswith(f"[{line}]")
    assert "[view: result shortened from 1,000 to " in capped
    assert with_image_summary("short", mixed, tool_name="view") == f"short\n\n[{line}]"
    monkeypatch.setattr(mcp_tooling, "passthrough_max_chars", lambda: 0)
    assert with_image_summary("x" * 1000, mixed, tool_name="view") == "x" * 1000 + f"\n\n[{line}]"

    none_delivered = image_summary(_select(_result(_png(size=(64, 64))), policy=replace(POLICY, max_bytes=10)))
    assert "No image was delivered" in none_delivered
    assert "the tool call itself succeeded" in none_delivered
    assert "too large" in none_delivered

    assert image_summary(_select(_result(_png(), is_error=True))) == ""
    assert image_summary(_select(_result(_png()), policy=replace(POLICY, enabled=False))) == ""


def test_the_policy_is_read_per_call_and_bad_settings_fall_back(monkeypatch):
    values: dict = {"passthrough_image_max_count": 2, "passthrough_image_max_bytes": "nonsense"}
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == mcp_images.SWITCH else False)
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: values.get(keys[-1], default))
    first = image_policy()
    assert (first.enabled, first.max_count, first.max_bytes) == (True, 2, mcp_images.DEFAULT_MAX_BYTES)
    state["on"] = False
    assert image_policy().enabled is False
    assert first.enabled is True

    state["on"] = True
    values["passthrough_image_max_count"] = 10**12
    assert image_policy().max_count == mcp_images.CEILING_MAX_COUNT
    for configured in (float("inf"), float("-inf"), float("nan"), "1e999"):
        values["passthrough_image_max_pixels"] = configured
        assert image_policy().max_pixels == mcp_images.DEFAULT_MAX_PIXELS


def test_image_data_is_stripped_from_tool_output_and_everything_else_is_kept():
    image = _encoded()
    csv = {"type": "file-data", "mediaType": "text/csv", "data": "YSxiCjEsMgo=", "filename": "sales.csv"}
    schema = {"schema": {"type": ["string", "null"], "items": [{"type": {"kind": "x"}, "data": "keep"}]}}
    output = {
        "content": [
            {"type": "text", "text": "chart"},
            {
                "type": "image",
                "data": image,
                "mimeType": "image/png",
                "_meta": {"thumbnail": {"type": "image", "mimeType": "image/png", "data": image}},
            },
        ],
        "value": [
            {"type": "media", "data": image, "mediaType": "image/png"},
            {"type": "file-data", "mediaType": "IMAGE/PNG", "data": image, "filename": "chart.png"},
            csv,
        ],
        **schema,
    }
    stripped = without_image_data(output)
    assert image not in repr(stripped)
    assert stripped["content"][0] == {"type": "text", "text": "chart"}
    assert stripped["content"][1]["omitted"] is True
    assert stripped["value"][0] == {"type": "media", "mediaType": "image/png", "omitted": True}
    assert stripped["value"][1] == {
        "type": "file-data",
        "mediaType": "IMAGE/PNG",
        "filename": "chart.png",
        "omitted": True,
    }
    assert stripped["value"][2] == csv
    assert stripped["schema"] == schema["schema"]
    assert without_image_data("plain") == "plain"

    as_text = json.dumps(output)
    assert image not in without_image_data_in_text(as_text)
    assert json.loads(without_image_data_in_text(as_text)) == stripped
    deep = "[" * 1100 + '{"type":"image","data":"AAAA"}' + "]" * 1100
    assert "AAAA" not in without_image_data_in_text(deep)
    escaped = "[" * 1100 + r'{"type":"image","\u0064ata":"AAAA"}' + "]" * 1100
    assert "AAAA" not in without_image_data_in_text(escaped)
    for unchanged in ("plain text", '{"rows": [1, 2]} ', "[1, 2", '"quoted"'):
        assert without_image_data_in_text(unchanged) == unchanged


def test_the_tool_runtime_hands_images_to_the_model_and_keeps_their_bytes_out_of_transcript_and_review():
    from mcp import types as mcp_types
    from pydantic_ai.messages import BinaryContent, ModelRequest, ToolReturn, UserPromptPart

    from app.chat.run_review import digest
    from app.chat.tool_runtime_turn import AgnesToolset, Transcript
    from src.mcp_tooling import passthrough_tool_result

    data = _encoded()
    replies = [
        passthrough_tool_result("chart", None, [{"mime_type": "image/png", "data": data}]),
        mcp_types.CallToolResult(content=[mcp_types.TextContent(type="text", text="ok")]),
    ]

    class _Session:
        async def call_tool(self, name, arguments):
            return replies.pop(0)

    toolset = AgnesToolset("http://agnes.invalid/mcp", "s1")
    toolset._session = _Session()
    returned = asyncio.run(toolset.call_tool("view", {}, None, None))
    assert isinstance(returned, ToolReturn)
    assert returned.return_value == "chart"
    assert returned.content == [BinaryContent(data=base64.b64decode(data), media_type="image/png")]
    assert asyncio.run(toolset.call_tool("ping", {}, None, None)) == "ok"

    transcript = Transcript()
    transcript._calls["c1"] = {"type": "tool_call"}
    transcript.result("c1", returned, False)
    assert transcript.frames[-1]["result"] == "chart"

    raw = base64.b64decode(data)
    found = digest(
        [
            ModelRequest(parts=[UserPromptPart(content="show the sales view")]),
            ModelRequest(parts=[UserPromptPart(content=["chart", BinaryContent(data=raw, media_type="image/png")])]),
        ]
    )
    assert found.images == (BinaryContent(data=raw, media_type="image/png"),)
    work = found.work
    assert "[image/png file]" in work
    assert data not in work
    assert repr(raw)[2:30] not in work
