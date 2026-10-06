from __future__ import annotations

import pytest
import yaml

from src.content_systems import resolve, starters
from src.content_systems.check import WrongContentKind, check
from src.content_systems.render import PRECEDENCE_RULES, Header, render_brief, render_skill_md
from src.content_systems.schema import payload_digest, validate_payload
from tests.content_systems.test_style_schema import _style

HEADER = Header(ref="agnes/plain@1", publisher="Agnes (built in)", provenance="product release")


def test_a_style_brief_carries_limits_rules_avoid_examples_checklist_and_precedence():
    brief = render_brief(validate_payload(_style()), HEADER)
    assert "writing style" in brief
    assert "A sentence in a list item has at most 20 words." in brief
    assert "A paragraph has at most 6 sentences." in brief
    assert "Give one action per instruction." in brief
    assert "“in order to” — use “to”" in brief
    assert "Before: You should proceed to select Save." in brief
    assert "- [ ] Facts survive the rewrite." in brief
    for rule in PRECEDENCE_RULES:
        assert rule in brief


def test_a_style_skill_md_names_the_writing_style_in_its_selection_description():
    text = render_skill_md(validate_payload(_style()), HEADER)
    front = yaml.safe_load(text.split("---\n", 2)[1])
    assert front["description"].startswith("Use only when the user chose the Plain writing style for an artifact.")
    assert front["disable-model-invocation"] is True


def test_a_structure_style_check_is_refused():
    with pytest.raises(WrongContentKind):
        check(validate_payload(_style()), "# Hi\n", ref="agnes/plain@1", digest="d")


def test_a_style_summary_has_no_sections_and_names_its_kind():
    payload = validate_payload(_style())
    found = resolve.ResolvedContentSystem("starter", "agnes/plain@1", payload_digest(payload), payload, HEADER)
    summary = found.summary()
    assert summary["content_kind"] == "style"
    assert summary["sections"] == []


def test_list_available_filters_by_content_kind_before_slicing(monkeypatch):
    payload = validate_payload(_style())
    style = starters.StarterVersion("plain", 1, payload_digest(payload), payload)
    real = starters.latest_versions()
    by_slug = {s.slug: s for s in [style, *real]}
    monkeypatch.setattr(starters, "latest_versions", lambda: [style, *real])
    monkeypatch.setattr(
        resolve,
        "_starter",
        lambda slug, version: resolve.ResolvedContentSystem(
            "starter", by_slug[slug].ref, by_slug[slug].digest, by_slug[slug].payload, by_slug[slug].header
        ),
    )
    monkeypatch.setattr(resolve, "_visible_skills", lambda viewer, granted: iter(()))
    monkeypatch.setattr("app.auth.access.granted_store_entity_ids", lambda viewer: set())
    styles = resolve.list_available("u", content_kind="style", limit=1)
    assert [item["ref"] for item in styles] == ["agnes/plain@1"]
    structures = resolve.list_available("u", content_kind="structure", limit=200)
    assert structures
    assert all(item["content_kind"] == "structure" for item in structures)
    everything = resolve.list_available("u", limit=200)
    assert len(everything) == len(structures) + 1 + 6
