from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from connectors.sharepoint.access.principals import map_permissions, map_site_group_members, mask_login
from connectors.sharepoint.sp_rest import Forbidden, SpRest, levels_without_open_items
from src.sharepoint_access.store_types import Exclusion, Principal

ENTRIES = json.loads((Path(__file__).parent / "fixtures/sharepoint_permissions/entries.json").read_text())
TENANT = "00000000-0000-0000-0000-0000000000aa"
SITE = "site-1"
U1 = "00000000-0000-0000-0000-000000000001"
G1 = "00000000-0000-0000-0000-000000000009"
EVERYONE = "c:0(.s|true"
ALL_USERS = f"c:0-.f|rolemanager|spo-grid-all-users/{TENANT.upper()}"
M365_OWNERS = f"c:0o.c|federateddirectoryclaimprovider|{G1}_o"
M365_MEMBERS = f"c:0o.c|federateddirectoryclaimprovider|{G1}"


def site_user(login: str, roles: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "id": "x",
        "roles": roles or ["read"],
        "grantedToV2": {"siteUser": {"id": "7", "loginName": login}},
        **extra,
    }


def P(kind: str, ref: str) -> Principal:
    return Principal(kind, ref)


E00, E01 = ENTRIES["e00"], ENTRIES["e01"]
USER_ENTRY = ENTRIES["e03"]
GROUP_ENTRY = ENTRIES["e14"]
APP_ENTRY = ENTRIES["e05"]
ORG_EMPTY = ENTRIES["e06"]
ORG_REDEEMED = ENTRIES["e11"]
USERS_LINK = ENTRIES["e13"]
INHERITED = ENTRIES["e07"]
USER_ID = USER_ENTRY["grantedToV2"]["user"]["id"]
GROUP_ID = GROUP_ENTRY["grantedToV2"]["group"]["id"]
REDEEMER = ORG_REDEEMED["grantedToIdentitiesV2"][0]["user"]["id"]
USERS_LINK_ID = USERS_LINK["grantedToIdentitiesV2"][0]["user"]["id"]


def x(pid: str, kind: str, reason: str, principal: str | None = None, **kw: Any) -> Exclusion:
    return Exclusion(pid, kind, principal, reason, **kw)


CASES: list[tuple[str, list[dict[str, Any]], set[Principal], list[Exclusion], bool]] = [
    ("user", [USER_ENTRY], {P("entra_user", USER_ID)}, [], True),
    (
        "user_upper_id",
        [{"id": "a", "roles": ["READ"], "grantedToV2": {"user": {"id": "ABC"}}}],
        {P("entra_user", "abc")},
        [],
        True,
    ),
    ("group", [GROUP_ENTRY], {P("entra_group", GROUP_ID)}, [], True),
    ("site_group", [E00], {P("sp_site_group", f"{SITE}|{E00['grantedToV2']['siteGroup']['id']}")}, [], True),
    ("everyone", [site_user(EVERYONE)], {P("tenant_all", TENANT)}, [], True),
    ("everyone_except_external", [site_user(ALL_USERS)], {P("tenant_members", TENANT)}, [], True),
    ("m365_owners", [site_user(M365_OWNERS)], {P("m365_group_owners", G1)}, [], True),
    (
        "m365_members_claim",
        [site_user(M365_MEMBERS)],
        set(),
        [x("x", "siteUser:m365_members_claim", "unmapped_shape", M365_MEMBERS)],
        True,
    ),
    (
        "site_user_login",
        [site_user("i:0#.f|membership|user1@example.invalid")],
        set(),
        [x("x", "siteUser:login", "unmapped_shape", "i:0#.f|membership|user1@example.invalid")],
        True,
    ),
    (
        "site_user_other",
        [site_user("c:0-.f|other|y")],
        set(),
        [x("x", "siteUser:other", "unmapped_shape", "c:0-.f|other|y")],
        True,
    ),
    ("application", [APP_ENTRY], set(), [], True),
    ("org_link_unredeemed", [ORG_EMPTY], set(), [], True),
    (
        "org_link_redeemed",
        [ORG_REDEEMED],
        set(),
        [
            x(
                ORG_REDEEMED["id"],
                "link:organization",
                "redeemed_link",
                None,
                link_scope="organization",
                redeemer_ids=(REDEEMER,),
            )
        ],
        True,
    ),
    (
        "anonymous_link",
        [{"id": "l", "roles": ["read"], "link": {"scope": "anonymous"}, "grantedToIdentitiesV2": []}],
        set(),
        [],
        True,
    ),
    ("users_link", [USERS_LINK], {P("entra_user", USERS_LINK_ID)}, [], True),
    (
        "restricted_view",
        [{**USER_ENTRY, "roles": ["restrictedView"]}],
        set(),
        [x(USER_ENTRY["id"], "user", "unknown_role", USER_ID)],
        True,
    ),
    (
        "empty_roles",
        [{**GROUP_ENTRY, "roles": []}],
        set(),
        [x(GROUP_ENTRY["id"], "group", "unknown_role", GROUP_ID)],
        True,
    ),
    (
        "unmapped_shape",
        [{"id": "z", "roles": ["read"], "grantedToV2": {"device": {}}}],
        set(),
        [x("z", "grantedToV2:device", "unmapped_shape")],
        True,
    ),
    ("no_grantee", [{"id": "z", "roles": ["read"]}], set(), [x("z", "unknown", "unmapped_shape")], True),
    (
        "inherited_only",
        [INHERITED],
        {P("sp_site_group", f"{SITE}|{INHERITED['grantedToV2']['siteGroup']['id']}")},
        [],
        False,
    ),
    (
        "empty_inherited_key_counts",
        [{**E01, "inheritedFrom": {}}],
        {P("sp_site_group", f"{SITE}|{E01['grantedToV2']['siteGroup']['id']}")},
        [],
        False,
    ),
    (
        "mixed_direct_and_inherited",
        [INHERITED, USER_ENTRY],
        {P("sp_site_group", f"{SITE}|{INHERITED['grantedToV2']['siteGroup']['id']}"), P("entra_user", USER_ID)},
        [],
        True,
    ),
    ("no_entries", [], set(), [], False),
]


@pytest.mark.parametrize(
    ("entries", "principals", "exclusions", "direct"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_map_permissions(entries, principals, exclusions, direct):
    mapped = map_permissions(entries, tenant_id=TENANT, site_id=SITE)
    assert mapped.principals == frozenset(principals)
    assert list(mapped.exclusions) == exclusions
    assert mapped.has_direct_entry is direct


MEMBER_CASES = [
    (
        "user",
        {"PrincipalType": 1, "LoginName": "i:0#.f|membership|u@example.invalid", "AadObjectId": {"NameId": "ABC"}},
        P("entra_user", "abc"),
    ),
    ("user_without_oid", {"PrincipalType": 1, "LoginName": "i:0#.f|membership|u@example.invalid"}, None),
    ("tenant_group", {"PrincipalType": 4, "LoginName": f"c:0t.c|tenant|{G1}"}, P("entra_group", G1)),
    ("m365_group", {"PrincipalType": 4, "LoginName": M365_MEMBERS}, P("entra_group", G1)),
    ("m365_owners", {"PrincipalType": 4, "LoginName": M365_OWNERS}, P("m365_group_owners", G1)),
    ("everyone", {"PrincipalType": 4, "LoginName": EVERYONE}, P("tenant_all", TENANT)),
    ("everyone_except_external", {"PrincipalType": 4, "LoginName": ALL_USERS}, P("tenant_members", TENANT)),
    ("sharepoint_group", {"PrincipalType": 8, "LoginName": "Some Group"}, None),
]


@pytest.mark.parametrize(("user", "expected"), [c[1:] for c in MEMBER_CASES], ids=[c[0] for c in MEMBER_CASES])
def test_map_site_group_members(user, expected):
    principals, skipped = map_site_group_members([user], TENANT)
    if expected is None:
        assert principals == frozenset()
        assert skipped == (user["LoginName"],)
    else:
        assert principals == frozenset({expected})
        assert skipped == ()


def level(name: str, low: Any, kind: int = 0, hidden: bool = False) -> dict[str, Any]:
    return {"Name": name, "RoleTypeKind": kind, "Hidden": hidden, "BasePermissions": {"High": "0", "Low": low}}


@pytest.mark.parametrize(
    ("definitions", "expected"),
    [
        ([level("Read", "196705")], []),
        ([level("View Only", "0x21")], []),
        ([level("No Open", "1")], ["No Open"]),
        ([level("No Open int", 0x1 | 0x2)], ["No Open int"]),
        ([level("Hidden", "1", hidden=True)], []),
        ([level("Built in", "1", kind=2)], []),
        ([level("No view", "2")], []),
    ],
)
def test_levels_without_open_items(definitions, expected):
    assert levels_without_open_items(definitions) == expected


class _FakeHttp:
    def __init__(self, status: int) -> None:
        self.status = status

    def allow_sharepoint_host(self, web_url: str) -> str:
        return "example.sharepoint.com"

    async def request(self, method: str, url: str, **_: Any) -> httpx.Response:
        return httpx.Response(self.status, json={"value": []})


def test_group_members_forbidden_is_a_value_not_an_error():
    rest = SpRest(_FakeHttp(403), "https://example.sharepoint.com/sites/a")  # type: ignore[arg-type]
    assert isinstance(asyncio.run(rest.group_members(3)), Forbidden)


def test_log_masking_hides_the_local_part_of_a_login():
    assert mask_login("i:0#.f|membership|jane.doe@example.com") == "i:0#.f|membership|j***@example.com"
    assert mask_login("jane.doe@example.com") == "j***@example.com"
    assert mask_login(EVERYONE) == EVERYONE
