from scripts.ci.pr_evidence import report, template_placeholder

INERT = ["web/**/*.test.ts"]
TEMPLATE = f"## Change\n\nx\n\n## Evidence\n\n{template_placeholder()}\n"
FILLED = "## Evidence\n\n![desktop](https://example.com/a.png)\n\n## Other\n"


def test_ui_pr_with_empty_evidence_is_missing():
    assert report(["web/src/a.tsx"], TEMPLATE, INERT, template_placeholder())[0] == "missing"
    assert report(["app/web/x.html"], "no section at all", INERT)[0] == "missing"


def test_ui_pr_with_filled_evidence_is_present():
    assert report(["web/src/a.tsx"], FILLED, INERT)[0] == "present"


def test_non_ui_or_inert_only_pr_needs_nothing():
    assert report(["src/a.py", "web/src/a.test.ts"], TEMPLATE, INERT)[0] == "not-ui"
