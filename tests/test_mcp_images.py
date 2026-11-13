from __future__ import annotations

import asyncio
import base64
import io
import logging
from dataclasses import replace

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from PIL import Image
from src.mcp_images import ImagePolicy, image_policy, image_summary, select_images, without_image_data

from app import instance_config, switches
from connectors.mcp.client import ImageOmission, RawImage, ToolCallResult
from src import mcp_images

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


def _result(*images: RawImage, omissions=(), is_error: bool = False, text: str = "") -> ToolCallResult:
    return ToolCallResult(
        text=text, data=None, is_error=is_error, images=tuple(images), image_omissions=tuple(omissions)
    )


def _select(result: ToolCallResult, *, policy: ImagePolicy = POLICY, pii_fields=None):
    return select_images(result, pii_fields=pii_fields, is_error=result.is_error, policy=policy)


def test_a_valid_png_is_delivered_with_its_decoded_size():
    image = _png()
    outcome = _select(_result(image))
    assert [d.mime_type for d in outcome.delivered] == ["image/png"]
    assert outcome.delivered[0].data == image.data
    assert outcome.delivered[0].size == len(base64.b64decode(image.data))
    assert outcome.withheld == ()
    assert outcome.wire() == [{"mime_type": "image/png", "data": image.data}]


@pytest.mark.parametrize(
    ("image", "policy", "reason"),
    [
        (RawImage("image/svg+xml", base64.b64encode(b"<svg xmlns='x'/>").decode()), POLICY, "unsupported_type"),
        (RawImage("image/png", "data:image/png;base64," + _encoded()), POLICY, "bad_base64"),
        (RawImage("image/png", "not base64 at all!"), POLICY, "bad_base64"),
        (RawImage("image/jpeg", _encoded("PNG")), POLICY, "type_mismatch"),
        (RawImage("image/png", base64.b64encode(b"\x89PNG\r\n\x1a\nnot really").decode()), POLICY, "undecodable"),
        (RawImage("image/gif", _encoded("GIF", frames=3)), POLICY, "animated"),
        (_png(size=(10, 2)), replace(POLICY, max_side=5), "bad_dimensions"),
        (_png(size=(10, 10)), replace(POLICY, max_pixels=50), "bad_dimensions"),
        (_png(size=(64, 64)), replace(POLICY, max_bytes=10), "too_large"),
    ],
)
def test_an_image_that_fails_validation_is_withheld_with_its_reason(image, policy, reason):
    outcome = _select(_result(image), policy=policy)
    assert outcome.delivered == ()
    assert [w.reason for w in outcome.withheld] == [reason]


def test_images_over_the_count_and_the_call_total_are_withheld():
    images = [_png(size=(4, 4)) for _ in range(3)]
    by_count = _select(_result(*images), policy=replace(POLICY, max_count=2))
    assert len(by_count.delivered) == 2
    assert [w.reason for w in by_count.withheld] == ["too_many"]

    one = len(base64.b64decode(images[0].data))
    by_total = _select(_result(*images), policy=replace(POLICY, max_call_bytes=one * 2 + 1))
    assert len(by_total.delivered) == 2
    assert [w.reason for w in by_total.withheld] == ["call_total_exceeded"]


def test_client_omissions_are_reported_as_withheld():
    outcome = _select(_result(_png(), omissions=[ImageOmission("too_large", 12_000_000)]))
    assert len(outcome.delivered) == 1
    assert [w.reason for w in outcome.withheld] == ["too_large"]
    assert outcome.received == 2


def test_a_tool_with_personal_fields_withholds_every_image():
    outcome = _select(_result(_png(), _png()), pii_fields=["email"])
    assert outcome.delivered == ()
    assert {w.reason for w in outcome.withheld} == {"pii_masked_tool"}


def test_an_error_result_withholds_every_image():
    outcome = _select(_result(_png(), is_error=True))
    assert outcome.delivered == ()
    assert [w.reason for w in outcome.withheld] == ["error_result"]


def test_switch_off_delivers_nothing_and_adds_no_summary():
    outcome = _select(_result(_png()), policy=replace(POLICY, enabled=False))
    assert outcome.delivered == ()
    assert outcome.wire() == []
    assert image_summary(outcome) == ""


def test_the_summary_names_delivered_and_withheld_images():
    outcome = _select(_result(_png(), RawImage("image/svg+xml", "PHN2Zy8+")))
    line = image_summary(outcome)
    assert line.startswith("The tool returned 1 image (image/png")
    assert "1 image withheld: unsupported type" in line


def test_the_summary_says_no_image_was_delivered_when_all_were_withheld():
    outcome = _select(_result(_png(size=(64, 64))), policy=replace(POLICY, max_bytes=10))
    line = image_summary(outcome)
    assert "No image was delivered" in line
    assert "the tool call itself succeeded" in line
    assert "too large" in line


def test_a_failing_image_library_becomes_a_withheld_reason_without_leaking_the_payload(monkeypatch, caplog):
    image = _png()

    def _boom(*_args, **_kwargs):
        raise RuntimeError(f"cannot parse {image.data}")

    monkeypatch.setattr(mcp_images.Image, "open", _boom)
    with caplog.at_level(logging.DEBUG):
        outcome = _select(_result(image))
    assert [w.reason for w in outcome.withheld] == ["undecodable"]
    assert image.data not in caplog.text


def test_base64_never_appears_in_reprs_or_audit_params():
    image = _png(size=(32, 32))
    result = _result(image)
    outcome = _select(result)
    params = outcome.audit_params()
    assert params == {
        "images_received": 1,
        "images_delivered": 1,
        "images_withheld": 0,
        "image_bytes_delivered": outcome.delivered[0].size,
        "image_withheld_reasons": [],
    }
    for text in (repr(result), repr(image), repr(outcome), repr(outcome.delivered[0]), str(params)):
        assert image.data not in text


def test_no_images_means_no_audit_params():
    assert _select(_result()).audit_params() == {}


def test_image_data_is_stripped_from_nested_tool_output():
    image = _encoded()
    output = {
        "content": [
            {"type": "text", "text": "chart"},
            {"type": "image", "data": image, "mimeType": "image/png"},
        ],
        "value": [{"type": "media", "data": image, "mediaType": "image/png"}],
    }
    stripped = without_image_data(output)
    assert image not in repr(stripped)
    assert stripped["content"][0] == {"type": "text", "text": "chart"}
    assert stripped["content"][1] == {"type": "image", "mimeType": "image/png", "omitted": True}
    assert stripped["value"][0] == {"type": "media", "mediaType": "image/png", "omitted": True}
    assert without_image_data("plain") == "plain"


def test_a_block_whose_type_is_not_a_string_is_walked_not_matched():
    output = {"schema": {"type": ["string", "null"], "items": [{"type": {"kind": "x"}, "data": "keep"}]}}
    assert without_image_data(output) == output


def test_a_non_image_file_block_keeps_its_data_and_metadata():
    csv = {"type": "file-data", "mediaType": "text/csv", "data": "YSxiCjEsMgo=", "filename": "sales.csv"}
    media = {"type": "media", "mediaType": "application/pdf", "data": "JVBERi0=", "filename": "q3.pdf"}
    image = {"type": "file-data", "mediaType": "IMAGE/PNG", "data": _encoded(), "filename": "chart.png"}
    stripped = without_image_data([csv, media, image])
    assert stripped[0] == csv
    assert stripped[1] == media
    assert stripped[2] == {"type": "file-data", "mediaType": "IMAGE/PNG", "filename": "chart.png", "omitted": True}


def test_an_image_nested_in_a_stripped_image_block_loses_its_data_too():
    data = _encoded()
    block = {
        "type": "image",
        "mimeType": "image/png",
        "data": data,
        "_meta": {"thumbnail": {"type": "image", "mimeType": "image/png", "data": data}},
    }
    assert data not in repr(without_image_data(block))


def test_screening_never_scans_the_logger_registry(monkeypatch):
    import logging as logging_module

    class _Registry(dict):
        def __iter__(self):
            raise RuntimeError("dictionary changed size during iteration")

        def keys(self):
            raise RuntimeError("dictionary changed size during iteration")

    monkeypatch.setattr(
        logging_module.Logger.manager, "loggerDict", _Registry(logging_module.Logger.manager.loggerDict)
    )
    outcome = _select(_result(_png()))
    assert len(outcome.delivered) == 1


def test_an_unexpected_failure_while_screening_withholds_instead_of_raising(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(mcp_images, "DeliveredImage", _boom)
    outcome = _select(_result(_png(), _png()))
    assert outcome.delivered == ()
    assert [w.reason for w in outcome.withheld] == ["undecodable", "undecodable"]


def test_images_past_the_count_or_the_call_total_are_withheld_without_decoding(monkeypatch):
    inspected: list[str] = []
    real = mcp_images._inspect

    def _counting(image, policy):
        inspected.append(image.data)
        return real(image, policy)

    monkeypatch.setattr(mcp_images, "_inspect", _counting)
    images = [_png(size=(4, 4)) for _ in range(3)]
    by_count = _select(_result(*images), policy=replace(POLICY, max_count=1))
    assert [w.reason for w in by_count.withheld] == ["too_many", "too_many"]
    assert len(inspected) == 1

    inspected.clear()
    one = len(base64.b64decode(images[0].data))
    by_total = _select(_result(*images), policy=replace(POLICY, max_call_bytes=one + 1))
    assert [w.reason for w in by_total.withheld] == ["call_total_exceeded", "call_total_exceeded"]
    assert len(inspected) == 1


def test_the_policy_is_read_per_call_from_the_switch_and_the_settings(monkeypatch):
    values = {"passthrough_image_max_count": 2, "passthrough_image_max_bytes": "nonsense"}
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == mcp_images.SWITCH else False)
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: values.get(keys[-1], default))
    first = image_policy()
    assert first.enabled is True
    assert first.max_count == 2
    assert first.max_bytes == mcp_images.DEFAULT_MAX_BYTES
    state["on"] = False
    assert image_policy().enabled is False
    assert first.enabled is True


def test_a_setting_above_the_ceiling_is_held_at_the_ceiling(monkeypatch):
    monkeypatch.setattr(switches, "switch_value", lambda name: True)
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: 10**12)
    policy = image_policy()
    assert policy.max_bytes == mcp_images.CEILING_MAX_BYTES
    assert policy.max_count == mcp_images.CEILING_MAX_COUNT


def _png_bytes(size: tuple[int, int] = (4, 4)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (0, 128, 255)).save(buf, "PNG")
    return buf.getvalue()


def _with_chunk(png: bytes, kind: bytes, body: bytes) -> bytes:
    import struct
    import zlib

    chunk = struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    end_of_ihdr = 8 + 4 + 4 + 13 + 4
    return png[:end_of_ihdr] + chunk + png[end_of_ihdr:]


def test_a_truncated_image_whose_header_reads_is_withheld_as_undecodable():
    png = _png_bytes((32, 32))
    cut = png[: png.index(b"IDAT") + 4]
    outcome = _select(_result(RawImage("image/png", base64.b64encode(cut).decode())))
    assert outcome.delivered == ()
    assert [w.reason for w in outcome.withheld] == ["undecodable"]


def test_the_default_pixel_limit_keeps_a_full_decode_small():
    assert mcp_images.DEFAULT_MAX_PIXELS == 20_000_000
    assert ImagePolicy(enabled=True).max_pixels == 20_000_000


def test_line_wrapped_base64_is_delivered_without_its_whitespace():
    compact = _encoded()
    wrapped = "\r\n".join(compact[i : i + 20] for i in range(0, len(compact), 20)) + "\n"
    outcome = _select(_result(RawImage("image/png", wrapped)))
    assert [d.data for d in outcome.delivered] == [compact]


def test_a_mime_type_with_parameters_is_read_by_its_type():
    outcome = _select(_result(RawImage(" Image/PNG ; charset=x", _encoded())))
    assert [d.mime_type for d in outcome.delivered] == ["image/png"]


@pytest.mark.parametrize("configured", [float("inf"), float("-inf"), float("nan"), "1e999"])
def test_a_non_finite_or_unreadable_setting_falls_back_to_the_default(monkeypatch, configured):
    monkeypatch.setattr(switches, "switch_value", lambda name: True)
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: configured)
    policy = image_policy()
    assert policy.max_bytes == mcp_images.DEFAULT_MAX_BYTES
    assert policy.max_pixels == mcp_images.DEFAULT_MAX_PIXELS


def test_image_metadata_never_reaches_the_log_even_with_pillow_debug_on(caplog):
    import zlib

    marker = "patient-alice-private"
    png = _with_chunk(_png_bytes(), b"iCCP", marker.encode() + b"\x00\x00" + zlib.compress(b"profile"))
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="PIL")
    caplog.set_level(logging.DEBUG, logger="PIL.PngImagePlugin")
    outcome = _select(_result(RawImage("image/png", base64.b64encode(png).decode())))
    assert len(outcome.delivered) == 1
    assert marker not in caplog.text


def test_an_error_withheld_image_adds_no_summary_line():
    outcome = _select(_result(_png(), is_error=True))
    assert [w.reason for w in outcome.withheld] == ["error_result"]
    assert image_summary(outcome) == ""


def test_an_error_shaped_result_counts_as_an_error():
    from src.mcp_images import effective_is_error

    shaped = ToolCallResult(text='{"error": "not found"}', data={"error": "not found"}, is_error=False)
    plain = ToolCallResult(text='{"rows": []}', data={"rows": []}, is_error=False)
    text_only = ToolCallResult(text='{"error": "not found"}', data=None, is_error=False)
    assert effective_is_error(shaped) is True
    assert effective_is_error(text_only) is True
    assert effective_is_error(plain) is False


def test_the_tool_runtime_hands_delivered_images_to_the_model_and_keeps_them_out_of_the_transcript():
    from mcp import types as mcp_types
    from pydantic_ai.messages import BinaryContent, ToolReturn

    from app.chat.tool_runtime_turn import AgnesToolset, Transcript
    from src.mcp_tooling import passthrough_tool_result

    data = _encoded()
    result = passthrough_tool_result("chart", None, [{"mime_type": "image/png", "data": data}])

    class _Session:
        async def call_tool(self, name, arguments):
            return result

    toolset = AgnesToolset("http://agnes.invalid/mcp", "s1")
    toolset._session = _Session()
    returned = asyncio.run(toolset.call_tool("view", {}, None, None))
    assert isinstance(returned, ToolReturn)
    assert returned.return_value == "chart"
    assert returned.content == [BinaryContent(data=base64.b64decode(data), media_type="image/png")]

    plain = asyncio.run(
        _call_plain(toolset, mcp_types.CallToolResult(content=[mcp_types.TextContent(type="text", text="ok")]))
    )
    assert plain == "ok"

    transcript = Transcript()
    transcript._calls["c1"] = {"type": "tool_call"}
    transcript.result("c1", returned, False)
    assert transcript.frames[-1]["result"] == "chart"
    assert data not in repr(transcript.frames)


async def _call_plain(toolset, result):
    class _Session:
        async def call_tool(self, name, arguments):
            return result

    toolset._session = _Session()
    return await toolset.call_tool("ping", {}, None, None)


def test_the_run_review_digest_names_an_image_without_its_bytes():
    from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart

    from app.chat.run_review import digest

    raw = base64.b64decode(_encoded())
    messages = [
        ModelRequest(parts=[UserPromptPart(content="show the sales view")]),
        ModelRequest(parts=[UserPromptPart(content=["chart", BinaryContent(data=raw, media_type="image/png")])]),
    ]
    work = digest(messages).work
    assert "[image/png file]" in work
    assert repr(raw)[2:30] not in work
    assert base64.b64encode(raw).decode() not in work
