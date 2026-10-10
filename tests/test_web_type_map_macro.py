"""Render tests for the fact-graph type map macro (TCRD-250).

These RENDER the macro through Jinja rather than grepping its source, so
they fail on a broken template rather than on a reworded comment. The macro
is deliberately free of app globals (no `static_url`, no request), which is
what lets it be imported into the Knowledge tab with one line — a bare
`Environment` over the templates directory is enough to exercise it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "web" / "templates"


@pytest.fixture(scope="module")
def render():
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)

    def _render(**kwargs) -> str:
        tpl = env.from_string(
            "{% from 'macros/_type_map.html' import type_map %}{{ type_map(**kwargs) }}"
        )
        return tpl.render(kwargs=kwargs)

    return _render


def test_every_type_renders_with_its_count(render):
    html = render(types=[{"type": "client", "count": 9}, {"type": "engagement", "count": 12}], total=21)
    assert "client" in html
    assert "engagement" in html
    assert ">9<" in html
    assert ">12<" in html


def test_a_type_name_cannot_inject_markup(render):
    """Type names come from producer-controlled ontology data, so the macro
    must escape them like any other untrusted string."""
    html = render(types=[{"type": "<img src=x onerror=alert(1)>", "count": 1}], total=1)
    assert "<img" not in html
    assert "&lt;img" in html
