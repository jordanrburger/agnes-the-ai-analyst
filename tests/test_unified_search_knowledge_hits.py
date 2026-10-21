from __future__ import annotations

from src.search import unified
from tests.helpers.read_scope import collection_scope


def test_supplied_knowledge_hits_are_the_knowledge_leg(monkeypatch):
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    hits = [{"type": "knowledge", "id": "mem_a", "revision": 1, "title": "Bench", "snippet": "s", "score": 1.0}]
    results = unified.unified_search("bench", scope=collection_scope([]), tables=[], knowledge_hits=hits, k=5)
    assert [(r["type"], r["id"], r["revision"]) for r in results] == [("knowledge", "mem_a", 1)]


def test_no_supplied_hits_means_no_knowledge_hits(monkeypatch):
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    assert unified.unified_search("bench", scope=collection_scope([]), tables=[], knowledge_hits=[], k=5) == []
    assert unified.unified_search("bench", scope=collection_scope([]), tables=[], k=5) == []
