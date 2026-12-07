from __future__ import annotations

from types import SimpleNamespace

import yaml

from app.api.ontology import _dry_run_system_prompt
from connectors.sharepoint.facts_extraction import _Report
from connectors.sharepoint import facts_ontology
from connectors.sharepoint.facts_ontology import gate_report, render_ontology
from scripts.ontology.import_ontology import translate_ontology

SYNTHETIC = {
    "name": "support desk",
    "controlled_vocabularies": {
        "ticket_priority": ["low", "medium", "high"],
        "unused_list": ["a", "b"],
    },
    "node_types": {
        "ticket": {
            "description": "A support request",
            "attrs": {
                "priority": {"type": "string", "vocab": "ticket_priority", "description": "Set by the desk"},
                "opened_on": {"type": "date"},
                "resolution": {"type": "string", "enum": ["fixed", "duplicate"]},
            },
        },
        "agent": {"attrs": {"name": {"type": "string"}}},
    },
    "edge_types": {
        "assigned_to": {
            "src": "ticket",
            "dst": "agent",
            "attrs": {
                "role": {"type": "string", "enum": ["owner", "watcher"]},
                "tags": {"type": "string", "list": True},
            },
        }
    },
}


def _models():
    document, _ = translate_ontology(SYNTHETIC)
    return [{"model": yaml.safe_load(document)["semantic_model"][0], "name": "support desk"}]


EXPECTED_OFF = """# ontology: support desk

entity types:
  - agent
      attrs: name
  - ticket: A support request
      attrs: priority, opened_on, resolution

relationship types:
  - assigned_to: ticket -> agent

conventions and rules:
  name: support desk
  controlled_vocabularies.ticket_priority: low
  controlled_vocabularies.ticket_priority: medium
  controlled_vocabularies.ticket_priority: high
  controlled_vocabularies.unused_list: a
  controlled_vocabularies.unused_list: b"""


def test_switch_off_renders_the_ontology_exactly_as_before():
    assert render_ontology(_models()) == EXPECTED_OFF
    assert render_ontology(_models(), attribute_detail=False) == EXPECTED_OFF


def test_switch_on_renders_type_values_and_description_per_attribute():
    rendered = render_ontology(_models(), attribute_detail=True)
    assert "        - priority (string; one of: low | medium | high): Set by the desk" in rendered
    assert "        - opened_on (date)" in rendered
    assert "        - resolution (string; one of: fixed | duplicate)" in rendered
    assert "controlled_vocabularies.ticket_priority" not in rendered
    assert "  controlled_vocabularies.unused_list: a" in rendered
    assert (
        "  - assigned_to: ticket -> agent\n      attrs:\n        - role (string; one of: owner | watcher)\n" in rendered
    )
    assert "        - tags (list of string, as a JSON array)" in rendered


def test_dry_run_prompt_switch_off_is_unchanged_and_on_shows_attribute_detail():
    off = _dry_run_system_prompt(SYNTHETIC["node_types"], SYNTHETIC["edge_types"])
    assert "- ticket: A support request (attrs: opened_on, priority, resolution)" in off
    on = _dry_run_system_prompt(SYNTHETIC["node_types"], SYNTHETIC["edge_types"], attribute_detail=True)
    assert "- ticket: A support request\n    - opened_on (date)\n" in on
    assert "    - resolution (string; one of: fixed | duplicate)" in on
    assert (
        "- assigned_to: ticket -> agent\n    - role (string; one of: owner | watcher)\n    - tags (list of string, as a JSON array)"
        in on
    )


def test_an_off_list_value_is_kept_and_counted_per_attribute(monkeypatch):
    monkeypatch.setattr(facts_ontology, "attribute_detail_on", lambda: True)
    report = _Report(_models())
    result = SimpleNamespace(
        nodes=[
            {"id": "ticket:t1", "type": "ticket", "attrs": {"priority": "Critical", "resolution": "Fixed"}},
            {"id": "ticket:t2", "type": "ticket", "attrs": {"priority": '["high", "blocker"]'}},
        ],
        edges=[],
    )

    def reloaded():
        raise AssertionError("the counter must use the ontology the pass prompted with")

    gate_report.fold(report, result, reloaded)

    assert gate_report.render(report) == {
        "facts_dropped_off_ontology": 0,
        "facts_ids_canonicalised": 0,
        "facts_off_vocabulary": {"ticket.priority": 2},
    }
    assert [n["attrs"]["priority"] for n in result.nodes] == ["Critical", '["high", "blocker"]']


def test_switch_off_counts_nothing_and_reports_no_new_key(monkeypatch):
    monkeypatch.setattr(facts_ontology, "attribute_detail_on", lambda: False)
    report = _Report(_models())
    gate_report.fold(
        report,
        SimpleNamespace(nodes=[{"id": "ticket:t1", "type": "ticket", "attrs": {"priority": "x"}}], edges=[]),
        _models,
    )
    assert gate_report.render(report) == {"facts_dropped_off_ontology": 0, "facts_ids_canonicalised": 0}
