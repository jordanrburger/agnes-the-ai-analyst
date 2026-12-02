import json
import re
from pathlib import Path

from app.chat.answer_views import has_view, shows_figures, view_markdown, views_to_markdown
from app.chat.reply_cards import Chart, Fields, Heading, Note, Table, build_reply_card

WORKSPACE_CLAUDE_MD = Path("app/initial_workspace_default/CLAUDE.md")


def _fence(view: dict) -> str:
    return f"```agnes-view\n{json.dumps(view)}\n```"


KPI = {
    "title": "Revenue, July to October",
    "blocks": [
        {
            "type": "metrics",
            "items": [
                {"label": "Revenue", "value": 1037000, "unit": "CZK", "change": "+3.4%"},
                {"label": "Orders", "value": 4016},
            ],
        },
        {
            "type": "control",
            "id": "region",
            "label": "Region",
            "kind": "segmented",
            "field": "region",
            "options": [{"label": "All", "value": None}, {"label": "CZ", "value": "CZ"}],
        },
        {
            "type": "chart",
            "kind": "stacked",
            "x": "month",
            "series": ["revenue"],
            "split": "region",
            "data": [
                {"month": "Sep", "region": "CZ", "revenue": 455},
                {"month": "Sep", "region": "DE", "revenue": 321},
            ],
        },
        {
            "type": "table",
            "columns": [{"key": "month", "label": "Month"}, {"key": "revenue", "label": "Revenue"}],
            "rows": [{"month": "Sep", "revenue": 455}],
        },
        {"type": "actions", "items": [{"kind": "ask", "label": "Why?", "prompt": "Why?"}]},
    ],
}


def test_a_view_becomes_native_card_elements_for_slack_and_teams():
    card = build_reply_card(f"October was strong.\n\n{_fence(KPI)}\n\nMore later.")
    kinds = [type(element) for element in card.elements]
    assert Heading in kinds
    assert Fields in kinds
    assert Chart in kinds
    assert Table in kinds
    chart = next(e for e in card.elements if isinstance(e, Chart))
    assert {s.name for s in chart.series} == {"CZ", "DE"}
    assert "agnes-view" not in repr(card.elements)
    assert shows_figures(f"Lead.\n\n{_fence(KPI)}")
    assert not shows_figures(f"Lead.\n\n{_fence({'blocks': [{'type': 'checklist', 'items': [{'label': 'Send'}]}]})}")
    method = build_reply_card(
        f"October was strong.\n\n{_fence(KPI)}\n\n```sources\ntable: orders\nassumption: paid orders only | origin: user\n```"
    )
    assert any(isinstance(e, Note) and "paid orders only" in e.text for e in method.elements)
    assert has_view(f"Lead.\n\n{_fence(KPI)}")
    assert not has_view("Mentions agnes-view in prose only.")
    assert not has_view('Lead.\n\n```agnes-view\n{"blocks": "not a list"\n```')


def test_controls_and_actions_have_no_text_form():
    markdown = view_markdown(json.dumps(KPI))
    assert "Region" not in markdown
    assert "Why?" not in markdown


def test_terminal_text_leaves_charts_and_their_empty_tabs_out():
    view = {
        "blocks": [
            {
                "type": "tabs",
                "tabs": [
                    {"label": "Trend", "blocks": [KPI["blocks"][2]]},
                    {"label": "Rows", "blocks": [KPI["blocks"][3]]},
                ],
            }
        ]
    }
    assert "```flint" in view_markdown(json.dumps(view))
    terminal = view_markdown(json.dumps(view), charts=False)
    assert "flint" not in terminal
    assert "Trend" not in terminal
    assert "**Rows**" in terminal
    alone = view_markdown(json.dumps({"blocks": [KPI["blocks"][2]]}), charts=False)
    assert "flint" not in alone
    assert "| month |" in alone
    many = {
        "blocks": [
            {"type": "chart", "kind": "line", "x": "d", "series": ["n"], "data": [{"d": i, "n": i} for i in range(60)]}
        ]
    }
    capped = view_markdown(json.dumps(many), charts=False).splitlines()
    assert len([line for line in capped if line.startswith("| ")]) == 52
    assert re.findall(r"\d+", capped[-1]) == ["10"]


def test_compare_checklist_and_schedule_read_as_text():
    view = {
        "blocks": [
            {
                "type": "compare",
                "criteria": [{"key": "cost", "label": "Cost"}],
                "options": [
                    {"name": "Artifact", "recommended": True, "values": {"cost": "Included"}},
                    {"name": "App", "values": {"cost": "Compute | time"}},
                ],
            },
            {"type": "checklist", "items": [{"label": "Draft", "done": True}, {"label": "Send"}]},
            {"type": "schedule", "days": [{"date": "2026-11-23", "items": [{"time": "09:30", "title": "Review"}]}]},
        ]
    }
    markdown = view_markdown(json.dumps(view))
    assert "|  | Artifact (recommended) | App |" in markdown
    assert "Compute \\| time" in markdown
    assert "- ☑ Draft" in markdown and "- ☐ Send" in markdown
    assert "- 09:30 Review" in markdown


def test_a_broken_view_drops_out_instead_of_showing_json():
    text = views_to_markdown('Lead.\n\n```agnes-view\n{"blocks": [\n```\n\nTail.')
    assert "agnes-view" not in text
    assert "blocks" not in text
    assert text.startswith("Lead.") and text.endswith("Tail.")


def test_text_without_a_view_is_untouched():
    text = "No view here.\n\n```python\nprint(1)\n```"
    assert views_to_markdown(text) == text


def test_views_guidance_only_reaches_the_model_with_the_switch_on(monkeypatch):
    from app import switches
    from app.chat.agent_profile import with_workspace_rails
    from app.chat.views_rails import views_rails

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert views_rails() == ""
    assert "agnes-view" not in with_workspace_rails("# Workspace\n")

    monkeypatch.setattr(switches, "switch_value", lambda name: name == "chat_views")
    md = views_rails()
    assert "## Interactive views" in md
    assert "```agnes-view" in md
    assert "takes precedence" in md
    assert "Stay in prose only for a definition" in md
    assert "**Before you send**" in md
    assert "**Only real values.**" in md
    assert "**Buttons do what they say.**" in md
    assert "[Your view of “…”: …]" in md
    assert "## Interactive views" in with_workspace_rails("# Workspace\n")


def test_the_effective_workspace_prompt_follows_the_switch(monkeypatch):
    from app import switches
    from app.chat.agent_profile import with_workspace_rails

    rendered = WORKSPACE_CLAUDE_MD.read_text()
    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert "agnes-view" not in with_workspace_rails(rendered)
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "chat_views")
    on = with_workspace_rails(rendered)
    assert on.count("## Interactive views") == 1
    assert with_workspace_rails(on).count("## Interactive views") == 1


def test_a_prepared_workspace_is_synced_when_the_switch_flips(tmp_path, monkeypatch):
    from app import switches
    from app.chat.views_rails import sync_workspace_views_rails

    claude_md = tmp_path / "CLAUDE.md"
    claude_md.write_text("# Workspace\n\nRules.\n")
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "chat_views")
    sync_workspace_views_rails(tmp_path)
    sync_workspace_views_rails(tmp_path)
    assert claude_md.read_text().count("## Interactive views") == 1
    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    sync_workspace_views_rails(tmp_path)
    assert claude_md.read_text() == "# Workspace\n\nRules.\n"


def test_a_workspace_without_views_is_left_alone_while_off(tmp_path, monkeypatch):
    from app import switches
    from app.chat.views_rails import sync_views_rails

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    text = "# Operator prompt\n"
    assert sync_views_rails(text) is text
