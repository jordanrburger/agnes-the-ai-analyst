"""Activity metrics and display-only team labels, rendered for an analyst."""


import pytest

from app.services import activity_summary as act


@pytest.mark.parametrize(
    ("name", "label", "initials"),
    [
        ("grp_workspace_tax@example.com", "Tax group", "T"),
        ("grp_workspace_product_stakeholders@example.com", "Product stakeholders group", "PS"),
        ("grp_workspace_hr@example.com", "HR group", "HR"),
        ("GRP_workspace_it-qa@example.org", "IT QA group", "IQ"),
        ("grp_workspace_data__and-ai@example.com", "Data and AI group", "DA"),
        ("Data Team", "Data Team", "DT"),
        ("HRIS", "HRIS", "HR"),
        ("grp_workspace__tax--@example.com", "Tax group", "T"),
        ("grp_workspace_---@example.com", "grp_workspace_---@example.com", "GR"),
        ("grp_workspace_@example.com", "grp_workspace_@example.com", "GR"),
        ("person@example.com", "person@example.com", "PE"),
    ],
)
def test_team_label_keeps_identity_and_statistics(name, label, initials):
    team = act._team_stats(name, ["a", "b"], {"a": {"active_days": 4}})
    assert team["name"] == name
    assert team["display_name"] == label
    assert team["initials"] == initials
    assert (team["members"], team["active_members"], team["avg_active_days"], team["participation_pct"]) == (
        2,
        1,
        2.0,
        50,
    )








def run_page(page, steps, query=""):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from bs4 import NavigableString

    node = shutil.which("node")
    if not node:
        pytest.skip("node is required to execute the page script")

    def tree(el):
        if isinstance(el, NavigableString):
            return str(el)
        return {
            "tag": el.name,
            "attrs": {k: " ".join(v) if isinstance(v, list) else v for k, v in el.attrs.items()},
            "children": [tree(child) for child in el.children],
        }

    script = next(
        el.string for el in page.find_all("script") if el.string and "const DAYS = root.dataset.days" in el.string
    )
    result = subprocess.run(
        [node, str(Path(__file__).parent / "fixtures/activity_rhythm.js")],
        input=json.dumps(
            {
                "script": script,
                "tree": [tree(page.select_one(".act-head")), tree(page.select_one(".activity-page"))],
                "url": "https://example.com/me/activity?days=" + page.select_one(".activity-page")["data-days"] + query,
                "steps": steps,
            }
        ),
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def token_data(day, total=1600):
    return {
        "totals": {
            "input": total // 2,
            "output": total // 4,
            "cache_read": total // 8,
            "cache_creation": total // 8,
            "sessions": int(total > 0),
            "cost_usd": 0,
        },
        "daily": [{"day": day, "total": total}],
        "by_model": [],
        "top_sessions": [],
    }






















