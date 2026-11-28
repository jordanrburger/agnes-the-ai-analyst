from __future__ import annotations

from types import SimpleNamespace

from app.api import workflow_approvals as api
from app.api import workflows_authority
from src.workflows.contracts import markdown_inputs


def _item(contract: str, destination: dict | None) -> dict:
    content = None if destination is None else {"destination": destination, "payload": {}, "evidence": {}}
    return {"id": "a", "contract": contract, "content": content}


def test_only_the_artifact_body_is_declared_markdown():
    assert markdown_inputs("artifact.update") == ["markdown"]
    assert markdown_inputs("linear.create_comment") == []
    assert markdown_inputs("email.send") == []
    assert markdown_inputs(None) == []


def test_an_artifact_destination_is_titled_only_for_a_reader_who_can_open_it(monkeypatch):
    artifacts = {
        "art-1": {"id": "art-1", "title": "Staged  list\nprices"},
        "art-2": {"id": "art-2", "title": "Someone else's plan"},
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: SimpleNamespace(get=artifacts.get))
    monkeypatch.setattr(
        workflows_authority, "effective_level", lambda user, artifact: "read" if artifact["id"] == "art-1" else None
    )
    out = api._with_destination_titles(
        [
            _item("artifact.update", {"artifact": "art-1"}),
            _item("artifact.update", {"artifact": "art-2"}),
            _item("artifact.update", {"artifact": "gone"}),
            _item("slack.post_message", {"channel": "art-1"}),
            _item("artifact.update", None),
        ],
        object(),
    )
    assert [item["destination_titles"] for item in out] == [{"artifact": "Staged list prices"}, None, None, None, None]
