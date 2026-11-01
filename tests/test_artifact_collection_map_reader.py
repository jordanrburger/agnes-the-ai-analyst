import json

import pytest

from app.artifacts import collection_map_reader


def test_map_bundle_serves_only_transitive_reader_assets(tmp_path, monkeypatch):
    manifest = {
        collection_map_reader.ENTRY: {
            "file": "assets/map-a.js",
            "css": ["assets/map-a.css"],
            "imports": ["shared"],
            "dynamicImports": ["diagram"],
        },
        "shared": {"file": "assets/shared-a.js"},
        "diagram": {"file": "assets/diagram-a.js", "assets": ["assets/inter-a.woff2"]},
        "src/main.tsx": {"file": "assets/main-a.js"},
    }
    root = tmp_path / "spa" / ".vite"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(collection_map_reader, "STATIC", tmp_path)
    tags, assets = collection_map_reader.bundle()
    assert assets == {
        "assets/map-a.js",
        "assets/map-a.css",
        "assets/shared-a.js",
        "assets/diagram-a.js",
        "assets/inter-a.woff2",
    }
    assert 'src="/static/spa/assets/map-a.js"' in tags
    assert "assets/main-a.js" not in assets


@pytest.mark.parametrize("asset", ["../secret.js", "assets/map.js.map", "/assets/map.js", 'assets/x.js" onload="x'])
def test_map_bundle_rejects_unsafe_asset_names(tmp_path, monkeypatch, asset):
    root = tmp_path / "spa" / ".vite"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({collection_map_reader.ENTRY: {"file": asset}}))
    monkeypatch.setattr(collection_map_reader, "STATIC", tmp_path)
    _, assets = collection_map_reader.bundle()
    assert assets == set()


def test_map_bootstrap_cannot_close_its_script(monkeypatch):
    monkeypatch.setattr(collection_map_reader, "bundle", lambda: ("", set()))
    body = collection_map_reader.native_html({"title": '</script><script>alert("x")</script>'})
    assert body.count("</script>") == 1
    assert "\\u003c/script>" in body
