"""tests/test_web_library_data_apps.py — the Library's Data apps band.

Rail-only by construction (the /library route serves library_legacy.html to
topnav before the sections pipeline runs); these tests pin the rail render.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_app(slug="revenue-dash", name="Revenue dashboard", owner_id="admin1"):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(
            slug=slug,
            name=name,
            owner_user_id=owner_id,
            description="Streamlit revenue overview",
        )
    finally:
        conn.close()












