from __future__ import annotations

from src.search import unified


def test_supplied_knowledge_hits_replace_the_legacy_leg(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("legacy knowledge search must not run")

    monkeypatch.setattr(unified, "_knowledge_search", _boom)
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    hits = [{"type": "knowledge", "id": "mem_a", "revision": 1, "title": "Bench", "snippet": "s", "score": 1.0}]
    results = unified.unified_search(
        "bench", corpus_ids=[], user_groups=[], granted_domains=[], tables=[], knowledge_hits=hits, k=5
    )
    assert [(r["type"], r["id"], r["revision"]) for r in results] == [("knowledge", "mem_a", 1)]


def test_an_empty_supplied_list_means_no_knowledge_hits(monkeypatch):
    monkeypatch.setattr(unified, "_knowledge_search", lambda *a, **k: [{"id": "ki_legacy", "title": "x"}])
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    results = unified.unified_search(
        "bench", corpus_ids=[], user_groups=None, granted_domains=None, tables=[], knowledge_hits=[], k=5
    )
    assert results == []
