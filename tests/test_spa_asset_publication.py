from pathlib import Path

import pytest

from scripts.ops.agnes_publish_spa_assets import publish


def _bundle(base: Path, name: str, files: dict[str, str]) -> Path:
    directory = base / name
    directory.mkdir()
    for filename, value in files.items():
        (directory / filename).write_text(value)
    return directory


def test_upgrade_keeps_previous_asset_urls_through_retry_and_expires_older_urls(tmp_path):
    store = tmp_path / "store"
    old = _bundle(tmp_path, "old", {"chunk-v01hashA.js": "old code", "manifest.json": "never copied"})
    current = _bundle(tmp_path, "current", {"chunk-v02hashB.js": "current code"})
    newest = _bundle(tmp_path, "newest", {"chunk-v03hashC.js": "new code"})
    files = store / "static" / "spa" / "assets"

    publish(store, current, [old])
    publish(store, current, [])

    assert {f.name: f.read_text() for f in files.iterdir()} == {
        "chunk-v01hashA.js": "old code",
        "chunk-v02hashB.js": "current code",
    }

    publish(store, newest, [current])

    assert {f.name: f.read_text() for f in files.iterdir()} == {
        "chunk-v02hashB.js": "current code",
        "chunk-v03hashC.js": "new code",
    }


def test_different_bytes_at_published_url_are_refused_before_publish(tmp_path):
    store = tmp_path / "store"
    old = _bundle(tmp_path, "old", {"chunk-v01hashA.js": "old code"})
    current = _bundle(tmp_path, "current", {"chunk-v01hashA.js": "other code", "chunk-v02hashB.js": "new code"})
    files = store / "static" / "spa" / "assets"
    publish(store, old, [])

    with pytest.raises(ValueError):
        publish(store, current, [])

    assert {f.name: f.read_text() for f in files.iterdir()} == {"chunk-v01hashA.js": "old code"}


def test_spa_publication_rejects_non_regular_asset_files(tmp_path):
    store = tmp_path / "store"
    current = _bundle(tmp_path, "current", {"chunk-v01hashA.js": "code"})
    (current / "chunk-v02hashB.js").symlink_to(tmp_path / "internal")

    with pytest.raises(ValueError):
        publish(store, current, [])
