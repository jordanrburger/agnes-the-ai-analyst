from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.web import page_registry
from app.web.page_registry import (
    fragment_name,
    gate_document,
    load_fragments,
    mirrors_document,
    routes_document,
    write_fragment,
    write_gate_document,
)

REPO = Path(__file__).resolve().parent.parent


def _write(pages_dir: Path, fragment: dict) -> None:
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / f"{fragment_name(fragment['path'])}.json").write_text(json.dumps(fragment))


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("/", "index"),
        ("/admin/tables", "admin.tables"),
        ("/semantic-layer/{slug}/$", "semantic-layer.{slug}.$"),
        ("/semantic-layer/{slug}/{_splat:path}", "semantic-layer.{slug}.{_splat}"),
    ],
)
def test_fragment_name_maps_a_path_to_one_file(path, name):
    assert fragment_name(path) == name


def test_literal_segments_sort_before_parameters(tmp_path):
    for path in ("/admin/{id}", "/admin/new", "/admin"):
        _write(tmp_path, {"path": path, "route": {"spa": True}})
    assert [f["path"] for f in load_fragments(tmp_path)] == ["/admin", "/admin/new", "/admin/{id}"]


def test_a_fragment_whose_name_does_not_match_its_path_is_refused(tmp_path):
    (tmp_path / "admin.json").write_text(json.dumps({"path": "/library"}))
    with pytest.raises(ValueError, match=r"admin\.json"):
        load_fragments(tmp_path)


def test_an_unknown_key_is_refused(tmp_path):
    _write(tmp_path, {"path": "/library", "spa": True})
    with pytest.raises(ValueError, match="spa"):
        load_fragments(tmp_path)


def test_a_missing_directory_is_an_empty_registry(tmp_path):
    assert load_fragments(tmp_path / "nope") == []
    assert gate_document(tmp_path / "nope", tmp_path / "config.json") is None


def test_documents_project_each_record_kind(tmp_path):
    _write(tmp_path, {"path": "/a", "route": {"spa": True}, "gate": {"masks": []}, "mirror": {"route": "/a"}})
    _write(tmp_path, {"path": "/b", "staged": {"route": "/b"}})
    config = tmp_path.parent / f"{tmp_path.name}-config.json"
    config.write_text(json.dumps({"viewport": {"width": 1, "height": 1}}))
    assert routes_document(tmp_path) == {"routes": [{"path": "/a", "spa": True}]}
    assert gate_document(tmp_path, config) == {
        "viewport": {"width": 1, "height": 1},
        "pages": [{"path": "/a", "masks": []}],
    }
    assert mirrors_document(tmp_path) == {"mirrors": [{"route": "/a"}], "staged": [{"route": "/b"}]}


def test_writing_the_gate_document_round_trips_and_drops_empty_fragments(tmp_path):
    _write(tmp_path, {"path": "/a", "route": {"spa": True}, "gate": {"masks": []}})
    _write(tmp_path, {"path": "/gone", "gate": {"masks": []}})
    config = tmp_path.parent / f"{tmp_path.name}-config.json"
    document = {
        "viewport": {"width": 2, "height": 2},
        "pages": [{"path": "/a", "masks": ["#x"]}, {"path": "/new", "masks": []}],
    }
    write_gate_document(document, tmp_path, config)
    assert gate_document(tmp_path, config) == document
    assert not (tmp_path / "gone.json").exists()
    assert json.loads((tmp_path / "a.json").read_text())["route"] == {"spa": True}


def test_write_fragment_orders_keys(tmp_path):
    target = write_fragment({"gate": {}, "route": {"spa": False}, "path": "/x"}, tmp_path)
    assert list(json.loads(target.read_text())) == ["path", "route", "gate"]


def test_no_aggregate_registry_file_is_committed():
    for stale in ("web/spa-routes.json", "web/mirrors.json", "web/gates/pages.json"):
        assert not (REPO / stale).exists(), f"{stale} came back; records live in web/pages/<page>.json"


def test_the_committed_registry_loads():
    assert len(routes_document()["routes"]) >= 57
    assert gate_document()["pages"]
    assert page_registry.PAGES_DIR.is_dir()
