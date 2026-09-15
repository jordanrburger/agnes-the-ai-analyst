"""build_suggestions — the Python port of chat_dashboard.js's selection."""

from app.chat.suggestions import ICON_KEYS, build_suggestions

from app.auth_context import CREDENTIAL_SESSION, AuthContext


def _auth(is_admin=False):
    return AuthContext(
        user={"id": "u1"},
        account_id="u1",
        email="a@example.com",
        credential=CREDENTIAL_SESSION,
        is_admin=is_admin,
        admin_elevated=is_admin,
        features={},
    )


def test_member_with_data_gets_the_four_member_starters():
    items = build_suggestions(_auth(), {"tables_total": 7, "is_admin": False})["items"]
    assert [i["id"] for i in items] == ["summarize", "find-owner", "explain-metric", "compare-revenue"]


def test_admin_with_data_gets_the_admin_starters():
    items = build_suggestions(_auth(True), {"tables_total": 7, "is_admin": True})["items"]
    assert [i["id"] for i in items] == [
        "admin-who-sees-what",
        "admin-unreachable",
        "admin-definitions",
        "admin-try-as-analyst",
    ]


def test_zero_data_splits_by_what_the_caller_can_act_on():
    member = build_suggestions(_auth(), {"tables_total": 0, "is_admin": False})["items"]
    admin = build_suggestions(_auth(True), {"tables_total": 0, "is_admin": True})["items"]
    assert [i["id"] for i in member] == ["zero-what-is-here", "zero-get-access"]
    assert [i["id"] for i in admin] == ["zero-how-to-connect", "zero-what-possible"]


def test_unknown_capabilities_fall_through_to_the_normal_set():
    items = build_suggestions(_auth(), {})["items"]
    assert [i["id"] for i in items] == ["summarize", "find-owner", "explain-metric", "compare-revenue"]


def test_items_carry_the_wire_shape():
    for item in build_suggestions(_auth(), {"tables_total": 3, "is_admin": False})["items"]:
        assert set(item) == {"id", "label", "icon", "action", "sources"}
        assert item["icon"] in ICON_KEYS
        assert item["action"]["kind"] == "prompt"
        assert item["action"]["text"].strip()
        assert isinstance(item["sources"], list)
