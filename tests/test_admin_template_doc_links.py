"""Shipped web UI must not link to documentation on the private repository.

The GitHub repository is private and `docs/` is excluded from the image, so a
`github.com/keboola/agnes-the-ai-analyst/blob/...` link in a template or static
file is a 404 for every customer. Help belongs on the instance itself: an
in-app page, a built-in skill page under
`/marketplace/curated/agnes-builtin/<plugin>/skill/<skill>`, or inline text.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_WEB = _ROOT / "app" / "web"
_PRIVATE_BLOB = "github.com/keboola/agnes-the-ai-analyst/blob/"


def test_no_shipped_web_file_links_to_the_private_repository():
    offenders = []
    for path in sorted(_WEB.rglob("*")):
        if not path.is_file() or path.suffix in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pyc"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if _PRIVATE_BLOB in line:
                offenders.append(f"{path.relative_to(_ROOT)}:{lineno}")
    assert not offenders, (
        "Shipped web files link to the private repository (404 for customers). "
        "Point at an in-app page or built-in skill page, or inline the help:\n  " + "\n  ".join(offenders)
    )


def test_jira_wizard_step_names_the_real_webhook_route():
    wizard = (_WEB / "templates" / "_add_data_wizard.html").read_text(encoding="utf-8")
    assert "/webhooks/jira" in wizard
