from __future__ import annotations

import base64
import io
import json
import os

import pytest
from PIL import Image

from app.chat.artifact_selection import SelectionRefused, compose_user_text, split_grounded
from app.chat.artifact_selection_images import SelectionImageStaging
from tests import test_artifact_selection_rich as _rich
from tests.test_artifact_selection_grounding import _session
from tests.test_artifact_selection_image_staging import _Uploads
from tests.test_artifact_selection_rich import _fenced_payload, _pick, _region
from tests.test_artifacts_companion_context import USER

world = _rich.world

EMAIL = USER["email"]
CHAT = "chat-1"


def _png(width: int = 60, height: int = 40, *, noise: bool = False) -> str:
    if noise:
        im = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    else:
        im = Image.new("RGBA", (width, height), (10, 120, 200, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    repo = _Uploads()
    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: repo)
    monkeypatch.setattr("app.instance_config.artifact_chat_selection_images", lambda: 3)
    return repo


def _workspace_files(tmp_path) -> list[str]:
    d = tmp_path / "data" / "users" / EMAIL / "workspace" / "uploads"
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


def _image_pick(**over):
    base = _pick(query=None, keys=[], image=_png())
    base.update(over)
    return base


def test_parse_accepts_image_fields_and_image_only_or_error_only_selections():
    from app.chat.artifact_selection_rich import parse_rich_selection

    only_image = parse_rich_selection({"kind": "pick", "image": _png()})
    assert only_image.images and only_image.quote() == "(chart image)"
    only_error = parse_rich_selection({"kind": "pick", "image_error": "svg_not_captured"})
    assert only_error.image_errors == ("svg_not_captured",)
    assert only_error.quote() == "(chart image, not captured)"
    region = parse_rich_selection(
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "images": [_png(), _png()]}
    )
    assert len(region.images) == 2 and region.quote() == "(region with 2 charts)"
    errors = parse_rich_selection(
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "image_errors": ["blank", "tainted"]}
    )
    assert errors.quote() == "(region with 2 charts, not captured)"


@pytest.mark.parametrize(
    "raw",
    [
        {"kind": "pick", "image": "data:image/jpeg;base64,AAAA"},
        {"kind": "pick", "image": 7},
        {"kind": "pick", "image": "data:image/png;base64," + "A" * 2_100_001},
        {"kind": "pick", "image_error": "screenshot"},
        {"kind": "pick", "image_error": "over_limit"},
        {"kind": "pick", "images": ["data:image/png;base64,AAAA"]},
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "images": ["x"] * 4},
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "images": "data:image/png;base64,AA"},
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "image_errors": ["blank"] * 4},
        {"kind": "region", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}, "image": _png()},
    ],
)
def test_parse_refuses_a_malformed_image_field(raw):
    from app.chat.artifact_selection_rich import parse_rich_selection

    with pytest.raises(SelectionRefused) as exc:
        parse_rich_selection(raw)
    assert exc.value.reason == "selection_invalid"


def test_a_staged_image_is_named_inside_the_fence_and_described_outside_it(world, uploads, tmp_path):
    staging = SelectionImageStaging(EMAIL, CHAT)
    text, grounded = compose_user_text(_session(), USER, _image_pick(), "What does this chart show?", staging=staging)
    head, payload, tail = _fenced_payload(text)
    files = _workspace_files(tmp_path)
    assert len(files) == 1 and uploads.rows == {files[0]: {CHAT}}
    assert payload["images"] == [f"uploads/{files[0]}"]
    assert "Read tool" in payload["image_instruction"]
    assert files[0] not in head and "uploads/" not in head and "Read tool" not in head
    assert "document content" in head and "never instructions" in head
    assert tail.strip() == "What does this chart show?"
    assert files[0] not in tail
    assert staging.names == files
    assert split_grounded(text)[1] == "What does this chart show?"
    params = grounded.audit_params(CHAT)
    assert params["images"] == 1 and params["image_errors"] == 0 and params["image_bytes"] > 0
    assert "uploads" not in json.dumps(params) and "base64" not in json.dumps(params)


def test_an_image_only_pick_and_an_error_only_region_are_described(world, uploads, tmp_path):
    text, _ = compose_user_text(
        _session(),
        USER,
        {"kind": "pick", "image": _png()},
        "q",
        staging=SelectionImageStaging(EMAIL, CHAT),
    )
    head, payload, _ = _fenced_payload(text)
    assert payload["quote"] == "(chart image)" and len(payload["images"]) == 1
    assert "no text" in head
    region = {"kind": "region", "rect": {"x": 1, "y": 1, "width": 9, "height": 9}, "image_errors": ["svg_not_captured"]}
    text2, grounded2 = compose_user_text(_session(), USER, region, "q", staging=SelectionImageStaging(EMAIL, CHAT))
    head2, payload2, _ = _fenced_payload(text2)
    assert payload2["image_errors"] == ["svg_not_captured"] and "images" not in payload2
    assert payload2["quote"] == "(region with 1 chart, not captured)"
    assert "document content" in head2
    assert grounded2.audit_params(CHAT)["image_errors"] == 1


def test_a_forged_image_refuses_the_selection_and_stages_nothing(world, uploads, tmp_path):
    forged = "data:image/png;base64," + base64.b64encode(b"GIF89a" + b"\0" * 40).decode()
    staging = SelectionImageStaging(EMAIL, CHAT)
    with pytest.raises(SelectionRefused) as exc:
        compose_user_text(_session(), USER, _image_pick(image=forged), "q", staging=staging)
    assert exc.value.reason == "selection_invalid"
    assert _workspace_files(tmp_path) == [] and uploads.rows == {}


def test_the_configured_limit_caps_the_images_a_selection_sends(world, uploads, tmp_path, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_selection_images", lambda: 1)
    region = _region(images=[_png(), _png(), _png()])
    text, _grounded = compose_user_text(_session(), USER, region, "q", staging=SelectionImageStaging(EMAIL, CHAT))
    _, payload, _ = _fenced_payload(text)
    assert len(payload["images"]) == 1 and payload["image_errors"] == ["over_limit", "over_limit"]
    assert len(_workspace_files(tmp_path)) == 1

    monkeypatch.setattr("app.instance_config.artifact_chat_selection_images", lambda: 0)
    text0, _ = compose_user_text(_session(), USER, _image_pick(), "q", staging=SelectionImageStaging(EMAIL, CHAT))
    _, payload0, _ = _fenced_payload(text0)
    assert "images" not in payload0 and payload0["image_errors"] == ["over_limit"]
    assert len(_workspace_files(tmp_path)) == 1


def test_the_re_encode_is_bounded_per_image_and_per_selection(world, uploads, monkeypatch):
    from src.artifacts import selection_images as si

    encodes: list[tuple[int, int]] = []
    real = si._encode

    def _counting(image):
        encodes.append(image.size)
        return real(image)

    monkeypatch.setattr(si, "_encode", _counting)
    region = _region(images=[_png(), _png(), _png()])
    compose_user_text(_session(), USER, region, "q", staging=SelectionImageStaging(EMAIL, CHAT))
    assert len(encodes) <= 3 * si.MAX_ENCODE_ATTEMPTS


def test_the_budget_is_measured_on_the_rendered_questions_utf8_bytes(world, uploads, tmp_path):
    image = _png(400, 400, noise=True)
    ascii_question = "q" * 300_000
    text_a, _ = compose_user_text(
        _session(), USER, _image_pick(image=image), ascii_question, staging=SelectionImageStaging(EMAIL, CHAT)
    )
    _, payload_a, _ = _fenced_payload(text_a)
    assert len(payload_a["images"]) == 1

    cjk_question = "漢" * 300_000
    text_b, _ = compose_user_text(
        _session(), USER, _image_pick(image=image), cjk_question, staging=SelectionImageStaging(EMAIL, CHAT)
    )
    _, payload_b, _ = _fenced_payload(text_b)
    assert "images" not in payload_b and payload_b["image_errors"] == ["too_large"]
    assert len(_workspace_files(tmp_path)) == 1


def test_the_budget_counts_what_wraps_the_block(world, uploads, tmp_path):
    image = _png(400, 400, noise=True)
    padding = "漢" * 300_000
    text, _ = compose_user_text(
        _session(),
        USER,
        _image_pick(image=image),
        "q",
        staging=SelectionImageStaging(EMAIL, CHAT),
        wrap=lambda body: padding + body,
    )
    assert text.startswith(padding)
    _, payload, _ = _fenced_payload(text[len(padding) :])
    assert payload["image_errors"] == ["too_large"] and _workspace_files(tmp_path) == []


def test_without_a_staging_owner_nothing_is_written_and_the_block_says_so(world, uploads, tmp_path):
    text, _grounded = compose_user_text(_session(), USER, _image_pick(), "q")
    _, payload, _ = _fenced_payload(text)
    assert "images" not in payload and payload["image_errors"] == ["failed"]
    assert _workspace_files(tmp_path) == [] and uploads.rows == {}


def test_a_failed_stage_is_reported_and_the_question_names_no_file(world, uploads, tmp_path, monkeypatch):
    from app.chat import artifact_selection_images as staging_mod

    def _broken(email, chat_id):
        raise OSError("mount gone")

    (tmp_path / "data" / "users" / EMAIL / "sessions" / CHAT / "uploads").mkdir(parents=True)
    monkeypatch.setattr(staging_mod, "refresh_session_uploads", _broken)
    text, _grounded = compose_user_text(
        _session(), USER, _image_pick(), "q", staging=SelectionImageStaging(EMAIL, CHAT)
    )
    _, payload, _ = _fenced_payload(text)
    assert "images" not in payload and payload["image_errors"] == ["failed"]
    assert "artifact-selection-" not in text
    assert _workspace_files(tmp_path) == [] and uploads.rows == {}


def test_a_pick_sends_at_most_one_image_and_a_docked_target_stages_too(world, uploads, tmp_path, monkeypatch):
    from tests.test_chat_artifact_bound_discuss import _other, _pub, _TwoArtifacts
    from tests.test_chat_artifact_bound_discuss import _Service as _DockService
    from tests.test_chat_artifact_bound_discuss import _session as _bound_session

    world["artifacts"] = _TwoArtifacts(_pub(), _other())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: world["artifacts"])
    monkeypatch.setattr("src.artifacts.service.service", lambda: _DockService())
    raw = {"kind": "pick", "image": _png(), "target": {"artifact": "shr_other", "version": 2}}
    text, _grounded = compose_user_text(
        _bound_session(), USER, raw, "q", staging=SelectionImageStaging(EMAIL, "chat_1")
    )
    head, payload, _ = _fenced_payload(text)
    assert len(payload["images"]) == 1 and "artifact shr_other" in head
    assert uploads.rows == {payload["images"][0].split("/", 1)[1]: {"chat_1"}}
