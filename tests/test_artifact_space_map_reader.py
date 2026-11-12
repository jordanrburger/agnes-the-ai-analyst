import json

import pytest

from app.artifacts import space_map_reader


def test_map_bundle_serves_only_transitive_reader_assets(tmp_path, monkeypatch):
    manifest = {
        space_map_reader.ENTRY: {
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
    monkeypatch.setattr(space_map_reader, "STATIC", tmp_path)
    tags, assets = space_map_reader.bundle()
    assert assets == {
        "assets/map-a.js",
        "assets/map-a.css",
        "assets/shared-a.js",
        "assets/diagram-a.js",
        "assets/inter-a.woff2",
    }
    assert 'src="/static/spa/assets/map-a.js"' in tags
    assert "assets/main-a.js" not in assets


def test_map_bundle_accepts_the_math_fonts_the_map_imports(tmp_path, monkeypatch):
    manifest = {
        space_map_reader.ENTRY: {
            "file": "assets/map-a.js",
            "assets": ["assets/KaTeX_Main-Regular-a.woff2", "assets/KaTeX_Main-Regular-a.woff", "assets/KaTeX_Main-Regular-a.ttf"],
        },
    }
    root = tmp_path / "spa" / ".vite"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(space_map_reader, "STATIC", tmp_path)
    tags, assets = space_map_reader.bundle()
    assert "unavailable" not in tags
    assert {"assets/KaTeX_Main-Regular-a.woff", "assets/KaTeX_Main-Regular-a.ttf"} <= assets


@pytest.mark.parametrize("asset", ["../secret.js", "assets/map.js.map", "/assets/map.js", 'assets/x.js" onload="x'])
def test_map_bundle_rejects_unsafe_asset_names(tmp_path, monkeypatch, asset):
    root = tmp_path / "spa" / ".vite"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({space_map_reader.ENTRY: {"file": asset}}))
    monkeypatch.setattr(space_map_reader, "STATIC", tmp_path)
    _, assets = space_map_reader.bundle()
    assert assets == set()


def test_map_bootstrap_cannot_close_its_script(tmp_path, monkeypatch):
    monkeypatch.setattr(space_map_reader, "STATIC", tmp_path)
    body = space_map_reader.native_html({"title": '</script><script>alert("x")</script>'})
    assert body.count("</script>") == 1
    assert "\\u003c/script>" in body
