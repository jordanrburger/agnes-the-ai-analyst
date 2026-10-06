from __future__ import annotations

from types import SimpleNamespace

from app.api.artifacts_reader import _meta_payload


def _ctx(actor, **artifact):
    base = {
        "share_id": "s",
        "title": "t",
        "status": "live",
        "visibility": "public",
        "head_version": 1,
        "head_mode": "latest",
        "reader_menu": True,
        "password_hash": None,
    }
    return SimpleNamespace(artifact={**base, **artifact}, actor=actor, level="read")


def test_meta_exposes_the_writing_style_beside_the_content_system():
    meta = _meta_payload(_ctx(None, content_system_ref="agnes/data-report@1", writing_style_ref="agnes/plain@1"))
    assert meta["content_system"] == "agnes/data-report@1"
    assert meta["writing_style"] == "agnes/plain@1"


def test_meta_hides_a_store_writing_style_from_an_anonymous_reader():
    ref = "a" * 32 + "@1"
    assert _meta_payload(_ctx(None, writing_style_ref=ref))["writing_style"] is None
    assert _meta_payload(_ctx({"id": "u"}, writing_style_ref=ref))["writing_style"] == ref
    assert _meta_payload(_ctx(None))["writing_style"] is None
