# tests/test_bundled_assets_outside_config_mount.py
"""Files the app ships and reads at runtime must not live under ``config/``.

Every compose file mounts the host's ``./config`` over ``/app/config``
(``docker-compose.yml``: ``./config:/app/config:ro``), and on a deployed VM that
host directory is ``/opt/agnes/config`` — empty, because ``instance.yaml`` lives
on the data disk. Whatever the image baked under ``/app/config`` is therefore
invisible in production while present in every checkout, every test run and the
release smoke-test (which mounts the repo's own ``config/``). The bundled brand
lived there once: ``/login`` and every other HTML page answered 500 on the first
instance that upgraded, and nothing before it noticed.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import branding

REPO_ROOT = Path(__file__).resolve().parents[1]
MOUNTED_CONFIG_DIR = REPO_ROOT / "config"

#: Server-side trees that run inside the container. Deliberately not scanned:
#: ``cli/`` runs on an analyst's machine from the wheel, where ``config/`` is
#: an intact package directory and nothing mounts over it; ``config/`` itself
#: IS the mounted directory — on a VM the image's copy of it is not there at
#: all, so what matters is that nothing else reaches into it.
RUNTIME_TREES = ("app", "src", "connectors", "services")

#: Readers that build a path into ``config/`` knowingly, each with a fallback
#: that keeps working when the mount hides the file.
ALLOWED_READERS = {
    # importlib.resources first, then the checkout path, then an embedded template.
    "src/claude_md.py",
}

_CONFIG_JOIN = re.compile(r"""/\s*["']config["']""")


def test_bundled_brand_assets_are_not_under_the_mounted_config_dir():
    for path in (branding.DEFAULT_BRAND_PATH, branding.BRAND_SCHEMA_PATH):
        assert not path.is_relative_to(MOUNTED_CONFIG_DIR), (
            f"{path.relative_to(REPO_ROOT)} is under config/, which every compose file "
            "bind-mounts over /app/config; on a deployed instance the file does not exist"
        )
        assert path.is_file(), f"bundled brand asset missing: {path}"


def test_no_runtime_module_reads_a_file_from_the_repo_config_dir():
    offenders = []
    for tree in RUNTIME_TREES:
        for py in sorted((REPO_ROOT / tree).rglob("*.py")):
            rel = py.relative_to(REPO_ROOT).as_posix()
            if rel in ALLOWED_READERS or "/tests/" in rel:
                continue
            for lineno, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                if _CONFIG_JOIN.search(line):
                    offenders.append(f"{rel}:{lineno}: {line.strip()}")
    assert not offenders, (
        "runtime code builds a path into the repo's config/ directory, which the "
        "deployment bind-mounts away (move the file into the package, or add a "
        "fallback and list the reader in ALLOWED_READERS):\n" + "\n".join(offenders)
    )


@pytest.fixture
def client_without_bundled_brand(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.setattr(branding, "DEFAULT_BRAND_PATH", tmp_path / "missing" / "agnes-paper.json")
    branding.reset_brand_cache()
    yield TestClient(shared_app)
    branding.reset_brand_cache()


def test_login_page_renders_when_the_bundled_brand_file_is_missing(client_without_bundled_brand):
    resp = client_without_bundled_brand.get("/login")
    assert resp.status_code == 200, resp.text[:500]
    assert "<html" in resp.text.lower()


def test_missing_bundled_brand_degrades_to_the_default_look(tmp_path, monkeypatch):
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    monkeypatch.setattr(branding, "DEFAULT_BRAND_PATH", tmp_path / "missing.json")
    branding.reset_brand_cache()
    try:
        brand = branding.get_brand()
        assert branding.is_operator_brand(brand) is False
        assert branding.brand_css_overrides() == {}
        assert branding.brand_nav_style() is None
    finally:
        branding.reset_brand_cache()


@pytest.mark.parametrize("schema_text", ["{not json", '{"type": 12}'])
def test_a_broken_bundled_schema_degrades_to_the_default_look(tmp_path, monkeypatch, schema_text):
    """Unparseable JSON and a document that is JSON but not a valid schema
    (``SchemaError``, which is not a ``ValueError``) both fall back."""
    schema = tmp_path / "brand.schema.json"
    schema.write_text(schema_text, encoding="utf-8")
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    monkeypatch.setattr(branding, "BRAND_SCHEMA_PATH", schema)
    branding._validator.cache_clear()
    branding.reset_brand_cache()
    try:
        assert branding.is_operator_brand(branding.get_brand()) is False
        assert branding.brand_nav_style() is None
    finally:
        branding._validator.cache_clear()
        branding.reset_brand_cache()
