from __future__ import annotations

import asyncio

import httpx

from connectors.sharepoint import graph_client as gc
from connectors.sharepoint.parent_scope import parent_scope_proposals


def _install(monkeypatch, children):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1.0/drives/drv1/root:/Customers":
            return httpx.Response(200, json={"id": "par-1", "name": "Customers", "folder": {}})
        if path == "/v1.0/drives/drv1/items/par-1/children":
            return httpx.Response(200, json={"value": children})
        raise AssertionError(f"unexpected path {path}")

    monkeypatch.setattr(
        gc, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10)
    )


def _scope(item_id: str, collection_id: str = "col1"):
    return {"source_scope_id": item_id, "drive_id": "drv1", "collection_id": collection_id}


def test_parent_is_proposed_when_most_subfolders_are_scopes(monkeypatch):
    children = [{"id": f"f{i}", "name": f"F{i}", "folder": {}} for i in range(4)] + [
        {"id": "doc", "name": "readme.docx", "file": {}}
    ]
    _install(monkeypatch, children)
    scopes = [_scope("f0"), _scope("f1"), _scope("f2", "col2")]

    proposals = asyncio.run(parent_scope_proposals("tok", "drv1", ["Customers/F0", "Customers/F1"], scopes))

    assert proposals == [
        {"parent_path": "Customers", "parent_scope_id": "par-1", "scoped_folders": 3, "folders": 4, "collections": 2}
    ]


def test_no_proposal_below_the_threshold(monkeypatch):
    _install(monkeypatch, [{"id": f"f{i}", "name": f"F{i}", "folder": {}} for i in range(8)])
    scopes = [_scope("f0"), _scope("f1"), _scope("f2")]

    assert asyncio.run(parent_scope_proposals("tok", "drv1", ["Customers/F0"], scopes)) == []
