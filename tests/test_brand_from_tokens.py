# tests/test_brand_from_tokens.py
"""The bundled default brand is a pure projection of the paper theme block in
design-tokens.css — regenerate with `python scripts/brand_from_tokens.py`."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "brand_from_tokens.py"
SCHEMA = REPO / "config" / "schemas" / "brand.schema.json"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("brand_from_tokens", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_hex_to_rgb_triplet(mod):
    assert mod.hex_to_rgb_triplet("#0284c7") == "2 132 199"
    assert mod.hex_to_rgb_triplet("#FFF") == "255 255 255"
    with pytest.raises(ValueError):
        mod.hex_to_rgb_triplet("rgba(0,0,0,0.5)")


def test_paper_block_yields_only_plain_hex_ds_tokens(mod):
    tokens = mod.paper_hex_tokens(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    assert tokens["--ds-primary"] == "#0284c7"
    assert tokens["--ds-bg"] == "#f3f6fa"
    assert all(k.startswith("--ds-") for k in tokens)
    assert all(len(v) == 7 and v.startswith("#") for v in tokens.values())


def test_every_registry_colour_source_exists_in_paper_block(mod):
    tokens = mod.paper_hex_tokens(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    missing = [ds for ds in mod.PAPER_TO_REGISTRY.values() if ds not in tokens and not ds.startswith("#")]
    assert missing == [], f"PAPER_TO_REGISTRY points at tokens the paper block no longer defines: {missing}"


def test_generated_brand_validates_against_schema(mod):
    brand = mod.build_default_brand(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    assert [e.message for e in validator.iter_errors(brand)] == []
    assert brand["id"] == "agnes-paper"
    assert brand["shell"] == "sidebar"
    assert brand["theme"]["colors"]["primary"] == "2 132 199"
    assert brand["theme"]["colors"]["primaryForeground"] == "255 255 255"
    assert brand["extensions"]["agnes"]["tokens"]["--ds-primary"] == "#0284c7"


def test_committed_default_brand_is_fresh(mod):
    committed = json.loads(mod.DEFAULT_BRAND_PATH.read_text(encoding="utf-8"))
    regenerated = mod.build_default_brand(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    assert committed == regenerated, (
        "config/brands/agnes-paper.json is stale relative to the paper block in "
        "design-tokens.css. Regenerate: python scripts/brand_from_tokens.py"
    )


def test_check_flag_exits_zero_when_fresh():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, cwd=REPO, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
