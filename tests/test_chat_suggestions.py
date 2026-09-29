"""build_suggestions — the Python port of chat_dashboard.js's selection."""

from app.auth_context import CREDENTIAL_SESSION, AuthContext
from app.chat.suggestions import ICON_KEYS, build_suggestions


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
        assert set(item) == {"id", "label", "icon", "description", "action", "sources"}
        assert item["icon"] in ICON_KEYS
        assert item["description"].strip()
        assert item["action"]["kind"] == "prompt"
        assert item["action"]["text"].strip()
        assert isinstance(item["sources"], list)


def test_zero_task_copy_is_white_label_safe(monkeypatch):
    """TEAG-215 brand sweep: the zero-state starters' `description`/`text`
    named the product literally ("Agnes") instead of the configured brand —
    the same class of bug fixed in app/chat/runner.py's no-answer notice and
    the chat_errors.js/chat_dashboard.js/chat_session_status.js sweep. A
    white-labeled instance's own brand must appear here too, and the
    unconfigured default must still read "Agnes" (nothing regresses for an
    instance that never set one)."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme IQ")
    admin = build_suggestions(_auth(True), {"tables_total": 0, "is_admin": True})["items"]
    member = build_suggestions(_auth(), {"tables_total": 0, "is_admin": False})["items"]
    by_id = {i["id"]: i for i in admin + member}
    assert by_id["zero-how-to-connect"]["description"] == "What Acme IQ needs from your warehouse, and in what order"
    assert by_id["zero-what-possible"]["description"] == "What Acme IQ can answer once data is connected"
    assert "Acme IQ" in by_id["zero-get-access"]["action"]["text"]
    for item in admin + member:
        assert "Agnes" not in item["description"]
        assert "Agnes" not in item["action"]["text"]


def test_zero_task_copy_defaults_to_agnes_when_unconfigured(monkeypatch):
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)
    admin = build_suggestions(_auth(True), {"tables_total": 0, "is_admin": True})["items"]
    by_id = {i["id"]: i for i in admin}
    assert by_id["zero-how-to-connect"]["description"] == "What Agnes needs from your warehouse, and in what order"


def test_every_task_set_uses_a_known_icon_key():
    """M1 (review round 1): the wire shape's icon vocabulary (ICON_KEYS) is a
    closed vocabulary only by convention — nothing validated `_ADMIN_TASKS` /
    `_ADMIN_ZERO_TASKS` / `_MEMBER_ZERO_TASKS` against it (only the
    member-with-data set was walked by `test_items_carry_the_wire_shape`
    above). A typo there would render an empty icon tile
    (`ICONS[item.icon] || ""` in chat_dashboard.js) with no test failing.
    Walk all four selectable sets here."""
    snapshots = [
        {"tables_total": 3, "is_admin": False},  # _MEMBER_TASKS
        {"tables_total": 3, "is_admin": True},  # _ADMIN_TASKS
        {"tables_total": 0, "is_admin": False},  # _MEMBER_ZERO_TASKS
        {"tables_total": 0, "is_admin": True},  # _ADMIN_ZERO_TASKS
    ]
    for snapshot in snapshots:
        items = build_suggestions(_auth(bool(snapshot["is_admin"])), snapshot)["items"]
        assert items, snapshot
        for item in items:
            assert item["icon"] in ICON_KEYS, (snapshot, item["id"], item["icon"])
