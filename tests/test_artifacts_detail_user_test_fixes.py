from __future__ import annotations

from pathlib import Path


def test_panels_keep_all_four_edges():
    css = Path("app/web/static/css/detail-page.css").read_text(encoding="utf-8")
    rule = css.split(".detail--panels .detail-main > .detail-section + .detail-section {", 1)[1].split("}", 1)[0]
    assert "border-top: 1px solid var(--ds-border)" in rule
