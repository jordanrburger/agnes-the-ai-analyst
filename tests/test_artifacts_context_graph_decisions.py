from __future__ import annotations

from app.artifacts import links_view


def _rows(count):
    return [
        {"id": f"d{i}", "title": f"D{i}", "outcome": "accepted", "superseded_by_id": None, "supersedes_id": None}
        for i in range(count)
    ]


def test_decisions_are_capped_one_hop_nodes(monkeypatch):
    monkeypatch.setattr(links_view, "visible_links", lambda *a: {"related": [], "references": [], "referenced_by": []})
    graph = links_view.context_graph(object(), None, {"id": "A", "title": "A", "status": "draft"}, _rows(40))
    decisions = [n for n in graph["nodes"] if n["type"] == "decision"]
    assert len(decisions) == links_view.MAX_CONTEXT_DECISIONS
    assert all(e["kind"] == "decision" and e["source"] == "A" for e in graph["edges"])
