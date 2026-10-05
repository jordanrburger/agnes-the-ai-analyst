from __future__ import annotations

import json

from src.content_systems import starters
from src.content_systems.schema import canonical_json, content_kind, payload_digest, validate_payload


def test_every_shipped_starter_version_resolves_to_its_recorded_digest():
    for entry in starters.manifest()["starters"]:
        for version in entry["versions"]:
            raw = json.loads((starters.BUILD_DIR / entry["slug"] / f"v{version['version']}.json").read_bytes())
            assert payload_digest(raw) == version["digest"]
            assert starters.get(entry["slug"], version["version"]).digest == version["digest"]


def test_legacy_store_payload_digest_unchanged():
    raw = {
        "schema": 1,
        "skill": {"name": "incident-review", "title": "Incident review", "description": "A blameless review."},
        "purpose": "Explain what broke.",
        "sections": [{"id": "impact", "title": "Impact", "answers": "Who was affected?", "presence": "required"}],
        "checklist": ["Every claim names its evidence."],
    }
    normalised = validate_payload(raw)
    assert "kind" not in normalised
    assert canonical_json(normalised) == canonical_json(raw | {"sections": [raw["sections"][0]]})
    assert payload_digest(normalised) == payload_digest(raw)
    assert content_kind(normalised) == "structure"


def test_the_plugin_skill_rendering_matches_the_committed_files():
    files = starters.render_plugin_skill(starters.latest_versions())
    for rel, text in files.items():
        assert (starters.PLUGIN_SKILL_DIR / rel).read_text(encoding="utf-8") == text
