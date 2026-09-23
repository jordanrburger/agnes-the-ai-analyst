"""``/chat`` landing hero — the focal mark on a white-labelled instance.

Three configurations, three outcomes (see ``chat.html`` around the
``cld-hero`` branch):

  - ``LOGO_SVG`` + ``LOGO_MARK_SVG`` both set: the operator's own monogram.
  - ``LOGO_SVG`` set, ``LOGO_MARK_SVG`` empty: a derived initial in the same
    slot — NOT the vendor orb. An instance that replaced the nav lockup with
    its own had still met Agnes's orb at 76px in the middle of the landing
    page; the rail already solved the "lockup with no monogram" case with a
    derived initial (``.rail-logo-mono`` in ``_app_rail.html`` / ``rail.css``)
    and the hero now reuses that same idea at hero scale.
  - Neither set: the built-in vendor orb (unbranded instance).

Config is read straight off ``AGNES_INSTANCE_LOGO_SVG`` /
``AGNES_INSTANCE_LOGO_MARK_SVG`` on every request (no caching — see
``app.instance_config.get_instance_logo_svg`` /
``get_instance_logo_mark_svg``, consumed by ``_config_proxy`` in
``app/web/router.py``), so plain ``monkeypatch.setenv`` is the same path an
operator's env actually uses.
"""

from __future__ import annotations

from types import SimpleNamespace


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_rail_chat(seeded_app, monkeypatch) -> None:
    """Make ``/chat`` render its landing hero: rail chrome + an enabled chat
    backend. Admin token clears the CHAT resource-access gate via god-mode."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)


def _hero(seeded_app, monkeypatch) -> str:
    _enable_rail_chat(seeded_app, monkeypatch)
    body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
    return body[body.index('id="chat-hero"') : body.index('id="chat-agent-select"')]


LOCKUP = '<svg id="clbm-lockup" viewBox="0 0 120 24"><path d="M0 0h10v10H0z"/></svg>'
MARK = '<svg id="clbm-mark" viewBox="0 0 32 32"><circle cx="16" cy="16" r="15"/></svg>'


class TestChatLandingBrandMarkFallback:
    def test_both_keys_set_renders_the_configured_mark_and_no_orb(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", LOCKUP)
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_MARK_SVG", MARK)
        hero = _hero(seeded_app, monkeypatch)
        assert "cld-brand-mark" in hero
        assert 'id="clbm-mark"' in hero, "the configured monogram never reached the hero"
        assert "cld-orb-img" not in hero, "vendor orb rendered alongside the operator's own mark"
        assert "agnes-orb.png" not in hero

    def test_lockup_only_renders_the_derived_initial_and_no_orb(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Zephyr Analytics")
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", LOCKUP)
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_MARK_SVG", raising=False)
        hero = _hero(seeded_app, monkeypatch)
        assert "cld-orb-img" not in hero, "no monogram configured, but the vendor orb still rendered"
        assert "agnes-orb.png" not in hero
        assert 'id="clbm-lockup"' not in hero, "the lockup itself is not eligible for this slot"
        assert "cld-brand-mono" in hero, "the derived-initial mark did not render"
        assert ">Z<" in hero, "derived initial should be the brand's first letter, upper-cased"

    def test_neither_key_set_renders_the_orb(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_SVG", raising=False)
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_MARK_SVG", raising=False)
        hero = _hero(seeded_app, monkeypatch)
        assert "cld-orb-img" in hero
        assert "cld-brand-mono" not in hero
        assert "is-brand" not in hero, "an unbranded instance should not opt out of the orb's halo"
