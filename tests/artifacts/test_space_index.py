import pytest

from src.artifacts.space_index import index_markdown, project_index
from src.artifacts.errors import ArtifactError


def test_index_filters_before_grouping_and_pages_the_same_markdown_members():
    rows = [
        {"member_artifact_id": "hidden", "group_label": "Private subject"},
        {"member_artifact_id": "ungrouped", "group_label": None},
        {"member_artifact_id": "one", "group_label": "Methods"},
        {"member_artifact_id": "two", "group_label": "Results"},
        {"member_artifact_id": "three", "group_label": "Methods"},
    ]
    visible = {
        key: {"id": key, "title": key, "summary": f"About {key}"} for key in ("one", "two", "three", "ungrouped")
    }
    args = (
        {"home_mode": "index", "index_layout": "cards", "revision": 4},
        {"id": "space", "title": "Guide"},
        rows,
        visible.get,
        lambda member: f"/p/{member['id']}",
    )
    first = project_index(*args, limit=2)
    second = project_index(*args, limit=2, offset=first["next_offset"])
    assert [(group["label"], [item["id"] for item in group["items"]]) for group in first["groups"]] == [
        ("Methods", ["one", "three"])
    ]
    assert [(group["label"], [item["id"] for item in group["items"]]) for group in second["groups"]] == [
        ("Results", ["two"]),
        (None, ["ungrouped"]),
    ]
    assert first["partial"] and second["next_offset"] is None
    markdown = index_markdown(first) + index_markdown(second)
    assert "[three](</p/three>)" in markdown and "Private subject" not in markdown and "hidden" not in str(first)
    visible["one"]["title"] = "Safe]\n# Injected [claim](https://attacker.invalid)"
    malicious = index_markdown(project_index(*args))
    assert "\n# Injected" not in malicious
    assert "[claim](https://attacker.invalid)" not in malicious
    assert r"\[claim\]\(https://attacker.invalid\)" in malicious
    visible["two"]["summary"] = "Žluťoučký přehled"
    filtered = project_index(*args, limit=1, q="ZLUTOUCKY results")
    assert [(group["label"], [item["id"] for item in group["items"]]) for group in filtered["groups"]] == [
        ("Results", ["two"])
    ]
    assert filtered["next_offset"] is None
    assert "[two](</p/two>)" in index_markdown(filtered)
    assert project_index(*args, q="Private subject")["groups"] == []
    with pytest.raises(ArtifactError) as invalid_query:
        project_index(*args, q="x" * 201)
    assert invalid_query.value.status == 400
    with pytest.raises(ArtifactError) as refusal:
        project_index(*args[:2], rows * 201, *args[3:])
    assert (refusal.value.status, refusal.value.code) == (409, "space_index_too_large")


def test_index_items_say_where_their_cover_comes_from_and_when_they_changed():
    rows = [{"member_artifact_id": "one", "group_label": None}]
    member = {
        "id": "one",
        "title": "One",
        "cover_url": "/p/one/cover.png",
        "cover_source": "generated",
        "updated_at": "2026-11-03T10:00:00+00:00",
    }
    projection = project_index(
        {"home_mode": "index", "index_layout": "cards", "revision": 1},
        {"id": "space", "title": "Guide"},
        rows,
        {"one": member}.get,
        lambda m: f"/p/{m['id']}",
        limit=10,
    )
    item = projection["groups"][0]["items"][0]
    assert item["cover_source"] == "generated"
    assert item["updated_at"] == "2026-11-03T10:00:00+00:00"
