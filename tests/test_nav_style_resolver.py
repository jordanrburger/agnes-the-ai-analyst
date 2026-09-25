"""``nav_style`` — the nav-chrome variant knob (``rail`` | ``topbar``).

Independent of the retired :func:`app.instance_config.get_ui_layout`
(frozen at ``"rail"`` since Wave 0, 2026-08 — see ``tests/test_ui_layout_theme.py``
and ``tests/test_startup_ui_layout_theme_toggle.py``, which this file does not
touch). Mirrors :func:`app.instance_config.get_instance_theme`'s shape: a
small, operator-facing enum resolved ``env > yaml > default``, with an
unrecognised value falling back to the default rather than propagating a
typo into the chrome.

Three guarantees:

1. **Resolver** — ``AGNES_NAV_STYLE`` env > ``instance.nav_style`` yaml >
   ``"rail"`` default; an unknown value falls back to the default.
2. **Template-context presence** — ``nav_style`` reaches every chrome
   context (``_chrome_ctx`` and, through composition, ``_build_context``),
   the same single-owner rule ``instance_theme``/``instance_favicon`` follow
   (#996), so the topbar-consuming template lands in a chrome that always has
   the key regardless of which route rendered it.
3. **``ui_layout`` stays frozen** — a configured ``nav_style`` must not
   perturb :func:`get_ui_layout`'s hard-wired ``"rail"`` return, and the
   retired-knob guards in ``tests/test_ui_layout_theme.py`` /
   ``tests/test_startup_ui_layout_theme_toggle.py`` stay green independently
   of this one.
"""

from __future__ import annotations

from app.instance_config import get_nav_style, get_ui_layout


class TestNavStyleResolver:
    def test_defaults_to_rail(self, monkeypatch):
        monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {})
        assert get_nav_style() == "rail"

    def test_yaml_value_is_honoured_when_no_env(self, monkeypatch):
        monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {"instance": {"nav_style": "topbar"}})
        assert get_nav_style() == "topbar"

    def test_env_var_overrides_yaml(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {"instance": {"nav_style": "topbar"}})
        monkeypatch.setenv("AGNES_NAV_STYLE", "rail")
        assert get_nav_style() == "rail"

    def test_env_var_wins_the_other_direction_too(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {"instance": {"nav_style": "rail"}})
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        assert get_nav_style() == "topbar"

    def test_unknown_env_value_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("AGNES_NAV_STYLE", "sidebar")
        assert get_nav_style() == "rail"

    def test_unknown_yaml_value_falls_back_to_default(self, monkeypatch):
        monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {"instance": {"nav_style": "sidebar"}})
        assert get_nav_style() == "rail"

    def test_explicit_rail_still_resolves_to_rail(self, monkeypatch):
        monkeypatch.setenv("AGNES_NAV_STYLE", "rail")
        assert get_nav_style() == "rail"

    def test_case_and_whitespace_are_normalised(self, monkeypatch):
        monkeypatch.setenv("AGNES_NAV_STYLE", "  TopBar  ")
        assert get_nav_style() == "topbar"


class TestNavStyleIndependentOfRetiredUiLayout:
    """A configured ``nav_style`` must not resurrect or perturb the frozen
    ``ui_layout`` knob — the two are deliberately independent axes."""

    def test_topbar_nav_style_does_not_change_ui_layout(self, monkeypatch):
        monkeypatch.delenv("AGNES_UI_LAYOUT", raising=False)
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        assert get_ui_layout() == "rail"
        assert get_nav_style() == "topbar"

    def test_ui_layout_setting_does_not_change_nav_style(self, monkeypatch):
        monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
        monkeypatch.setenv("AGNES_UI_LAYOUT", "topnav")
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {})
        assert get_ui_layout() == "rail"
        assert get_nav_style() == "rail"


def _synthetic_request(path: str = "/"):
    from types import SimpleNamespace as _NS

    from starlette.requests import Request

    app = _NS(state=_NS(chat_config=_NS(enabled=False)))
    scope = {
        "type": "http",
        "app": app,
        "method": "GET",
        "path": path,
        "query_string": b"",
        "headers": [],
        "server": ("test", 80),
        "scheme": "http",
        "client": ("1.2.3.4", 9),
    }
    return Request(scope)


class TestNavStyleTemplateContext:
    """Same probe ``tests/test_instance_favicon_rendering.py`` uses for
    ``instance_favicon`` — a direct call against the context builders rather
    than a rendered page, since the rail/topbar template branch that
    consumes this key is out of scope here."""

    def test_chrome_ctx_includes_nav_style(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        from app.web.router import _chrome_ctx

        ctx = _chrome_ctx(_synthetic_request(), None)
        assert ctx["nav_style"] == "topbar"

    def test_build_context_includes_nav_style(self, tmp_path, monkeypatch):
        """``_build_context`` composes ``_chrome_ctx`` (#996) — the key must
        survive that composition, not just exist on the inner dict."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        from src.db import close_system_db

        close_system_db()
        from app.web.router import _build_context

        ctx = _build_context(_synthetic_request())
        assert ctx["nav_style"] == "topbar"
        close_system_db()

    def test_default_nav_style_in_context_is_rail(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
        monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
        import app.instance_config as ic

        monkeypatch.setattr(ic, "_instance_config", {})
        from app.web.router import _chrome_ctx

        ctx = _chrome_ctx(_synthetic_request(), None)
        assert ctx["nav_style"] == "rail"
