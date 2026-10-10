from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import admin
from src.artifacts import report_starter


class _FakeDesignSystems:
    def __init__(self, known: dict[str, str]) -> None:
        self.known = known

    def get(self, ref: str):
        return {"id": self.known[ref]} if ref in self.known else None

    def get_version(self, ds_id: str, number: int):
        return {"number": number}


def _settings(monkeypatch, design: str = "", content: str = "") -> None:
    values = {"recommended_design_system": design, "recommended_content_system": content}
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: values.get(keys[-1], default))
    monkeypatch.setattr(report_starter, "FALLBACK_CONTENT_SYSTEM", "agnes/data-report@2")


def test_recommendation_is_applied_and_pinned_to_a_version(monkeypatch):
    _settings(monkeypatch, "brand@3", "agnes/data-report@1")
    out = report_starter.resolve_artifact_starter(
        "report", {"id": "u1"}, design_systems=_FakeDesignSystems({"brand": "ds_1"})
    )
    assert out["design_system"] == "ds_1@3"
    assert out["content_system"] == "agnes/data-report@1"
    assert out["notes"] == []
    assert out["queries"] == []


def test_unavailable_recommendation_falls_back_with_a_note_and_never_blocks(monkeypatch):
    _settings(monkeypatch, "gone@1", "agnes/plain-language@1")
    out = report_starter.resolve_artifact_starter("report", {"id": "u1"}, design_systems=_FakeDesignSystems({}))
    assert out["design_system"] is None
    assert out["content_system"] == "agnes/data-report@2"
    assert len(out["notes"]) == 2


def test_unknown_starter_kind_is_refused():
    with pytest.raises(report_starter.UnknownStarter):
        report_starter.resolve_artifact_starter("deck", {"id": "u1"})


def test_a_writing_style_is_refused_as_the_recommended_document_type():
    with pytest.raises(HTTPException) as refused:
        admin._validate_artifacts_reports_refs(
            {"artifacts": {"reports": {"recommended_content_system": "agnes/plain-language@1"}}}, {"id": "admin"}
        )
    assert refused.value.status_code == 422
    admin._validate_artifacts_reports_refs(
        {"artifacts": {"reports": {"recommended_content_system": "agnes/data-report@2"}}}, {"id": "admin"}
    )
