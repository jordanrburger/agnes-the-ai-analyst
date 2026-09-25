"""A broken brand file must be reported at startup, not on the first render.

`docs/branding.md` promises "logged once at startup and the instance falls back
to the bundled default". The loader delivered the fallback and the single log
line, but nothing resolved a brand until a themed page asked for one — so on an
instance with an explicit `nav_style` (the only other caller) the warning waited
for the first page view, and on a quiet instance it never arrived at all. An
operator who mounts a brand file and restarts is entitled to learn from that
restart's log whether the file took.

This runs the REAL ASGI lifespan rather than asserting on the source of
`app/main.py`. One test, one lifespan: entering it is a full startup.
`seeded_app_fresh` — not the session-shared app — because the app's lifespan may
be entered only once per instance.
"""

from __future__ import annotations

import logging

from app import branding


def test_an_invalid_brand_file_is_reported_by_startup(seeded_app_fresh, tmp_path, monkeypatch, caplog):
    path = tmp_path / "brand.json"
    path.write_text('{"id": "broken"}', encoding="utf-8")  # no name, no theme
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    branding.reset_brand_cache()

    client = seeded_app_fresh["client"]
    with caplog.at_level(logging.WARNING, logger="app.branding"), client:
        pass

    messages = [r.getMessage() for r in caplog.records if r.name == "app.branding"]
    assert messages, "startup resolved no brand, so an invalid file goes unreported until a page renders"
    assert any(str(path) in m for m in messages), f"the warning must name the offending file: {messages}"

    branding.reset_brand_cache()
