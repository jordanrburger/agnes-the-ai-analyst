from __future__ import annotations

import hashlib
import json

import pytest
import yaml

from src.semantic import effective
from src.semantic.addresses import parse_address, read_text, text_hash
from tests.test_semantic_addresses import DOC
from tests.test_semantic_models_api import _auth, _grant_model

CAVEAT = "Sentinel rows with id 0."
DESCRIPTION = "Retail orders, refunds excluded."


def _annotation(model_id: str, document_json: dict, path: str, op: str, text: str, annotation_id: str) -> dict:
    address = f"{model_id}#{path}"
    return {
        "id": annotation_id,
        "address": address,
        "op": op,
        "text": text,
        "status": "active",
        "base_hash": text_hash(read_text(document_json, parse_address(address))),
        "proposal_id": "prop_1",
    }


@pytest.fixture
def annotated(seeded_app, monkeypatch):
    from src.repositories import semantic_model_repo

    c = seeded_app["client"]
    r = c.post(
        "/api/admin/semantic-models",
        json={"document": yaml.safe_dump(DOC, sort_keys=False)},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 201, r.text
    row = semantic_model_repo().get(r.json()["id"])
    annotations = [
        _annotation(row["id"], row["document_json"], "dataset:orders/ai_context", "append_caveat", CAVEAT, "sann_1"),
        _annotation(row["id"], row["document_json"], "model/description", "replace_text", DESCRIPTION, "sann_2"),
    ]
    requested: list[list[str]] = []

    def live(model_ids):
        requested.append(list(model_ids))
        return {row["id"]: annotations} if row["id"] in model_ids else {}

    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    monkeypatch.setattr(effective, "active_annotations_by_model", live)
    return {"row": row, "requested": requested, "client": c, **seeded_app}


def _context(client, token: str) -> dict:
    r = client.get(
        "/api/semantic-models/context",
        params={"selections": json.dumps([{"semantic_type": "dataset"}])},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _bundle(client, token: str) -> dict:
    r = client.get("/api/semantic-models/bundle", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


class TestGrantsBoundTheAnnotations:
    def test_an_analyst_without_the_model_grant_sees_no_annotation_anywhere(self, annotated):
        c, token = annotated["client"], annotated["analyst_token"]

        context = _context(c, token)
        assert context["results"][0]["objects"] == []
        assert context["model_hashes"] == {}
        assert CAVEAT not in json.dumps(context)

        bundle = _bundle(c, token)
        assert bundle["models"] == []

        export = c.get("/api/semantic-models/retail.yaml", headers=_auth(token))
        assert export.status_code == 403
        assert CAVEAT not in export.text

        search = c.get("/api/semantic-models/search", params={"q": ""}, headers=_auth(token))
        assert search.json()["models"] == []

        detail = c.get("/api/semantic-models/retail/objects/dataset:orders", headers=_auth(token))
        assert detail.status_code == 404
        assert CAVEAT not in detail.text

        assert all(annotated["row"]["id"] not in ids for ids in annotated["requested"])

    def test_an_analyst_with_the_model_grant_sees_the_annotation_everywhere(self, annotated):
        c, token, row = annotated["client"], annotated["analyst_token"], annotated["row"]
        _grant_model(row["id"])

        [entry] = _context(c, token)["results"][0]["objects"]
        assert entry["caveats"] == [CAVEAT]

        [model] = _bundle(c, token)["models"]
        assert CAVEAT in model["document_json"]["semantic_model"][0]["datasets"][0]["ai_context"]
        assert model["content_hash"] == effective.effective_hash(row["content_hash"], ["sann_1", "sann_2"])
        assert model["description"] == DESCRIPTION

        export = c.get("/api/semantic-models/retail.yaml", headers=_auth(token))
        assert export.status_code == 200
        assert CAVEAT in export.text
        assert export.headers["etag"] == f'"{model["content_hash"]}"'

        [found] = c.get("/api/semantic-models/search", params={"q": "refunds"}, headers=_auth(token)).json()["models"]
        assert found["slug"] == "retail"

        detail = c.get("/api/semantic-models/retail/objects/dataset:orders", headers=_auth(token))
        assert detail.status_code == 200
        assert CAVEAT in detail.text


class TestExportLayers:
    def test_admin_reads_the_stored_document_with_layer_source(self, annotated):
        c, row = annotated["client"], annotated["row"]
        r = c.get(
            "/api/semantic-models/retail.yaml", params={"layer": "source"}, headers=_auth(annotated["admin_token"])
        )
        assert r.status_code == 200
        assert r.text == row["document"]
        assert r.headers["etag"] == f'"{row["content_hash"]}"'

    def test_a_granted_analyst_cannot_read_the_source_layer(self, annotated):
        c, row = annotated["client"], annotated["row"]
        _grant_model(row["id"])
        r = c.get(
            "/api/semantic-models/retail.yaml", params={"layer": "source"}, headers=_auth(annotated["analyst_token"])
        )
        assert r.status_code == 403
        assert r.json()["detail"] == {"error": "source_layer_restricted"}

    def test_an_unknown_layer_is_rejected(self, annotated):
        r = annotated["client"].get(
            "/api/semantic-models/retail.yaml", params={"layer": "draft"}, headers=_auth(annotated["admin_token"])
        )
        assert r.status_code == 422


class TestSwitchOff:
    def test_readers_serve_the_stored_document_and_hash(self, annotated, monkeypatch):
        monkeypatch.setattr(effective, "annotations_enabled", lambda: False)
        c, token, row = annotated["client"], annotated["admin_token"], annotated["row"]

        export = c.get("/api/semantic-models/retail.yaml", headers=_auth(token))
        assert export.text == row["document"]
        assert export.headers["etag"] == f'"{row["content_hash"]}"'
        assert export.headers["etag"].strip('"') == hashlib.sha256(export.content).hexdigest()

        [model] = _bundle(c, token)["models"]
        assert model["content_hash"] == row["content_hash"]
        assert model["document_json"] == row["document_json"]

        assert "caveats" not in _context(c, token)["results"][0]["objects"][0]
        assert annotated["requested"] == []
