from __future__ import annotations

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
    max_pixels=40_000_000,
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
    assert stripped["content"][1] == {"type": "image", "mime_type": "image/png", "omitted": True}
    assert stripped["value"][0] == {"type": "media", "mime_type": "image/png", "omitted": True}
    assert without_image_data("plain") == "plain"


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
