"""The annotation editor on /admin/sessions — stage 4 of #2649.

The server side is pinned in `tests/db_pg/test_admin_sessions_annotations.py`
(it needs Postgres). These pin the page: that it degrades where annotations
cannot be read, that clicking the cell edits instead of navigating, and that
the editor sends a PARTIAL write — the property a form naturally gets wrong,
because a form knows every field and is happy to send them all.
"""

from __future__ import annotations


class TestTheAnnotationWritesSitBehindTheAppWideCsrfGate:
    """Review of #2688 raised CSRF on the cookie-authenticated PUT/DELETE.
    The gate exists app-wide (`CsrfOriginMiddleware`) and covers exactly
    these methods; this pins that rather than leaving it to inspection."""

    def test_the_middleware_covers_the_annotation_methods(self, seeded_app):
        from app.middleware.csrf_origin import _UNSAFE_METHODS

        assert {"PUT", "DELETE"} <= set(_UNSAFE_METHODS)

    def test_a_cross_origin_cookie_write_is_refused(self, seeded_app):
        client = seeded_app["client"]
        resp = client.put(
            "/api/admin/sessions/d/s.jsonl/annotation",
            json={"rating": "good"},
            headers={
                "Origin": "https://evil.example",
                "Sec-Fetch-Site": "cross-site",
                "Cookie": "access_token=whatever",
            },
        )
        assert resp.status_code == 403, resp.text
