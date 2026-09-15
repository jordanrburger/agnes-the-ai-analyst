"""The Python port must equal the JS it replaces, case for case (spec §5.4 step 3).

The fixture is a CAPTURE of chat_dashboard.js's own output (regenerate with
scripts/dev/suggestions_capture.cjs). It is the migration's whole safety
argument: the list may move server-side, it may not change while it moves.
"""

import json
from pathlib import Path

from app.auth_context import CREDENTIAL_SESSION, AuthContext
from app.chat.suggestions import build_suggestions

_FIXTURE = Path(__file__).parent / "fixtures" / "suggestions" / "js_output.json"

_CASES = {
    "member_with_data": ({"tables_total": 7, "is_admin": False}, False),
    "admin_with_data": ({"tables_total": 7, "is_admin": True}, True),
    "member_zero": ({"tables_total": 0, "is_admin": False}, False),
    "admin_zero": ({"tables_total": 0, "is_admin": True}, True),
}


def _auth(is_admin):
    return AuthContext(
        user={"id": "u1"},
        account_id="u1",
        email="a@example.com",
        credential=CREDENTIAL_SESSION,
        is_admin=is_admin,
        admin_elevated=is_admin,
        features={},
    )


def test_python_output_matches_the_captured_js_output():
    captured = json.loads(_FIXTURE.read_text())
    for case, (snapshot, is_admin) in _CASES.items():
        js = captured[case]
        py = build_suggestions(_auth(is_admin), snapshot)["items"]
        assert [i["id"] for i in py] == [j["id"] for j in js], case
        assert [i["label"] for i in py] == [j["title"] for j in js], case
        assert [i["icon"] for i in py] == [j["icon_key"] for j in js], case
        assert [i["description"] for i in py] == [j["description"] for j in js], case
        assert [i["action"]["text"] for i in py] == [j["opener"] for j in js], case
