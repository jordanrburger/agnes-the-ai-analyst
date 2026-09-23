"""TCRD-347 item 8: doc links inside admin templates must point at a real
file in this repo's `docs/` tree, not a path that was renamed or deleted.

The wizard's Jira setup-recipe link pointed at `docs/connectors/jira.md`,
which does not exist — Jira's setup docs live in `docs/DATA_SOURCES.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_GITHUB_BLOB_DOC_LINK = re.compile(r"https://github\.com/keboola/agnes-the-ai-analyst/blob/main/(docs/[\w./-]+\.md)")


def _admin_template_doc_links() -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for path in (_ROOT / "app" / "web" / "templates").rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        for m in _GITHUB_BLOB_DOC_LINK.finditer(text):
            found.append((path, m.group(1)))
    return found


def test_every_admin_template_doc_link_resolves_to_a_real_file():
    links = _admin_template_doc_links()
    assert links, "expected at least one github-blob doc link in the admin templates"
    for path, doc_path in links:
        assert (_ROOT / doc_path).exists(), f"{path}: dead doc link to {doc_path}"


def test_jira_wizard_step_links_to_data_sources_md():
    wizard = (_ROOT / "app" / "web" / "templates" / "_add_data_wizard.html").read_text(encoding="utf-8")
    assert "docs/connectors/jira.md" not in wizard
    assert "docs/DATA_SOURCES.md" in wizard
