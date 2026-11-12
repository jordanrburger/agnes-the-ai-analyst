import pytest

from app.web.rail_model import rail_model

PNG = "data:image/png;base64,iVBORw0KGgo="


@pytest.mark.parametrize(
    ("mark", "expected"),
    [
        (f'<img src="{PNG}" alt="Acme">', PNG),
        (f'<!-- mark --><img src="{PNG}" alt="">', PNG),
        ("<svg><rect/></svg>", "data:image/svg+xml;charset=utf-8,%3Csvg%3E%3Crect/%3E%3C/svg%3E"),
    ],
)
def test_brand_mark_is_an_image_the_browser_can_show(monkeypatch, mark, expected):
    monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", "<svg/>")
    monkeypatch.setenv("AGNES_INSTANCE_LOGO_MARK_SVG", mark)
    assert rail_model({}, admin_attention=False)["brand"]["logo_mark"] == expected
