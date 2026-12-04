from __future__ import annotations

import io
import re
import struct
import uuid
import zipfile
import zlib
from datetime import UTC, datetime

import pytest

from tests.remote._admin import (
    agent_chat_setup_on,
    dotted,
    known_field,
    nested,
    padded,
    post_sections,
    preserved,
    revoke_token,
    track,
)
from tests.remote._client import brief, error_code, json_or_none

pytestmark = pytest.mark.remote

DAY_S = 86400
EXPIRY_TOLERANCE_S = 3600
QUERY_DEFAULT_LIMIT = 1000
QUERY_ROW_CEILING = 1_000_000
QUERY_RANGE_ROWS = 20000
SAMPLE_DEFAULT_ROWS = 5
UNNAMED_AGENT_CASES = frozenset({"R5-A02-name_empty", "R5-A03-name_blank", "R5-A04-name_missing"})
AGENT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
COLLECTION_SLUG_RE = re.compile(r"^[a-z0-9-]+$")
OMIT = object()

PAT_RULE = "R1: every PAT expires within one year; >365 days, ttl > 1 year and no expiry are refused 400"
PAGINATION_RULE = "R2: pagination bounds from the Query(ge/le) declarations; collection files clamp silently"
QUERY_RULE = "R3: /api/query limit defaults to 1000, non-positive falls back, above the ceiling is clamped"
UPLOAD_RULE = "R4: tier1/tier2/bundle extensions are accepted, anything else rejects the whole upload with 422"
GROUP_RULE = "R5a: a group name is trimmed and must not be blank; a taken name is 409 on create and rename"
COLLECTION_RULE = "R5b: collection name 1..255 chars, slug <=100 and normalized to [a-z0-9-]; create and PATCH agree"
AGENT_RULE = "R5c: agent slug ^[a-z0-9][a-z0-9-]{0,63}$, never 'default' or UUID-shaped; name required"
CHAT_UPLOAD_RULE = "R6: POST /api/chat/uploads requires chat_id naming the caller's own chat (404 otherwise)"
PROFILE_RULE = "R7: execution profile values are bounded by the instance policy ceilings, owner session only"
SERVER_CONFIG_RULE = "R8: numeric server-config settings validate against their documented min/max"


def _case_name(request, prefix: str) -> str:
    return prefix + "w2a-" + re.sub(r"[^a-z0-9]+", "-", request.node.callspec.id.lower()).strip("-")


def _statuses(expected: int | tuple[int, ...]) -> tuple[int, ...]:
    return expected if isinstance(expected, tuple) else (expected,)


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


@pytest.fixture(scope="module")
def creds(admin, analyst_a, analyst_a_session, seeder, personas):
    return {
        "admin": admin,
        "a": analyst_a,
        "a_jwt": analyst_a_session,
        "b_jwt": seeder.client("analyst_b", "session"),
    }


def _create_agent(client, seeder, body: dict, owner=None):
    response = client.post("/api/v1/agents", json=body)
    if response.status_code < 300:
        agent_id = _body(response).get("id")
        if agent_id:
            track(seeder, f"W2A agent ({agent_id})", owner or client, f"/api/v1/agents/{agent_id}")
    return response


@pytest.fixture(scope="module")
def own_agent(creds, seeder, remote_config):
    name = f"{remote_config.prefix}w2a-agent"
    slug = f"{remote_config.slug_prefix}w2a-agent"
    response = _create_agent(creds["a_jwt"], seeder, {"name": name, "slug": slug})
    if response.status_code in (403, 404, 501):
        pytest.skip(f"agent profiles unavailable on the instance: {brief(response)}")
    assert response.status_code == 201, f"W2A precondition: analyst_a creates an agent; {brief(response)}"
    return _body(response)


def _expires_after_s(body: dict) -> float | None:
    raw = body.get("expires_at")
    if not raw:
        return None
    return (datetime.fromisoformat(str(raw)) - datetime.now(UTC)).total_seconds()


def _token_payload(request, prefix: str, body: dict) -> dict:
    payload = dict(body)
    if "name" not in payload:
        payload["name"] = _case_name(request, prefix)
    elif payload["name"] is OMIT:
        del payload["name"]
    return payload


def _check_mint(admin, response, expected, days: float | None, rule: str) -> None:
    token_id = _body(response).get("id") if response.status_code < 300 else None
    try:
        assert response.status_code in _statuses(expected), f"{rule}; {brief(response)}"
        if days is not None:
            remaining = _expires_after_s(_body(response))
            assert remaining is not None, f"{rule}: the minted token must carry expires_at"
            assert abs(remaining - days * DAY_S) <= EXPIRY_TOLERANCE_S, (
                f"{rule}: expected expiry in {days} days, got {remaining / DAY_S:.2f} days"
            )
    finally:
        if token_id:
            revoke_token(admin, token_id)


USER_TOKEN_CASES = [
    pytest.param({"expires_in_days": 1}, 201, 1, id="R1-U01-days_1"),
    pytest.param({"expires_in_days": 364}, 201, 364, id="R1-U02-days_364"),
    pytest.param({"expires_in_days": 365}, 201, 365, id="R1-U03-days_365"),
    pytest.param({"expires_in_days": 366}, 400, None, id="R1-U04-days_366"),
    pytest.param({"expires_in_days": 0}, 400, None, id="R1-U05-days_0"),
    pytest.param({"expires_in_days": -1}, 400, None, id="R1-U06-days_negative"),
    pytest.param({"expires_in_days": None}, 400, None, id="R1-U07-days_null"),
    pytest.param({}, 201, 90, id="R1-U08-days_omitted_defaults_90"),
    pytest.param({"expires_in_days": "never"}, 422, None, id="R1-U09-days_string"),
    pytest.param({"expires_in_days": 30.5}, 422, None, id="R1-U10-days_fraction"),
    pytest.param({"ttl_seconds": 365 * DAY_S}, 201, 365, id="R1-U11-ttl_one_year"),
    pytest.param({"ttl_seconds": 365 * DAY_S + 1}, 400, None, id="R1-U12-ttl_over_one_year"),
    pytest.param({"ttl_seconds": 0}, 400, None, id="R1-U13-ttl_0"),
    pytest.param({"name": "   ", "expires_in_days": 30}, 400, None, id="R1-U14-name_blank"),
    pytest.param({"name": OMIT, "expires_in_days": 30}, 422, None, id="R1-U15-name_missing"),
    pytest.param({"expires_in_days": "30"}, 201, 30, id="R1-U17-days_numeric_string"),
]


@pytest.mark.parametrize(("body", "expected", "days"), USER_TOKEN_CASES)
def test_user_token_expiry(request, creds, admin, remote_config, body, expected, days):
    payload = _token_payload(request, remote_config.prefix, body)
    response = creds["a_jwt"].post("/auth/tokens", json=payload)
    _check_mint(admin, response, expected, days, PAT_RULE)


def test_user_token_mint_needs_session_R1_U16(creds, admin, remote_config):
    response = creds["a"].post(
        "/auth/tokens", json={"name": f"{remote_config.prefix}w2a-viapat", "expires_in_days": 30}
    )
    _check_mint(admin, response, 403, None, "R1-U16: minting a PAT requires an interactive session")


def test_agent_token_mint_needs_session_R1_G07(creds, admin, remote_config, own_agent):
    response = creds["a"].post(
        f"/api/v1/agents/{own_agent['id']}/tokens",
        json={"name": f"{remote_config.prefix}w2a-agtok-pat", "expires_in_days": 30},
    )
    _check_mint(admin, response, 403, None, "R1-G07: minting an agent PAT requires an interactive session")


@pytest.fixture(scope="module")
def service_account(admin, seeder, remote_config):
    response = admin.post(
        "/api/admin/service-accounts",
        json={"name": f"{remote_config.prefix}w2a-sa", "slug": f"{remote_config.slug_prefix}w2a-sa"},
    )
    if response.status_code == 501:
        pytest.skip(f"service accounts need the Postgres app-state backend; {brief(response)}")
    assert response.status_code == 201, f"W2A precondition: admin creates a service account; {brief(response)}"
    account_id = _body(response)["id"]
    track(seeder, f"W2A service account ({account_id})", admin, f"/api/users/{account_id}?hard=true")
    return account_id


@pytest.mark.parametrize(
    ("cred", "days"),
    [
        pytest.param("admin", 365, id="R1-S01-admin_pat_days_365"),
        pytest.param("admin", 366, id="R1-S02-admin_pat_days_366"),
        pytest.param("a_jwt", 30, id="R1-S03-analyst_session"),
    ],
)
def test_service_account_token_gate(request, creds, admin, remote_config, service_account, cred, days):
    response = creds[cred].post(
        f"/api/admin/service-accounts/{service_account}/tokens",
        json={"name": _case_name(request, remote_config.prefix), "expires_in_days": days},
    )
    _check_mint(admin, response, 403, None, "R1c: service-account mint is admin-only and session-only")


@pytest.fixture(scope="module")
def execution_policy(creds, own_agent):
    response = creds["a_jwt"].get(f"/api/v1/agents/{own_agent['id']}/execution-profile")
    assert response.status_code == 200, f"R7-00: the owner reads the execution profile; {brief(response)}"
    policy = _body(response).get("policy") or {}
    assert policy.get("max_turns_ceiling"), "R7-00: the response must carry the instance policy ceilings"
    yield policy
    cleared = creds["a_jwt"].put(f"/api/v1/agents/{own_agent['id']}/execution-profile", json={})
    assert cleared.status_code == 200, f"W2A cleanup: clearing the execution profile failed; {brief(cleared)}"


def test_execution_profile_readable_R7_00(execution_policy):
    assert execution_policy.get("tool_timeout_s_ceiling"), "R7-00: policy must name tool_timeout_s_ceiling"


PROFILE_CASES = [
    pytest.param(lambda p, s: {"max_turns": 1}, 200, None, id="R7-T01-max_turns_1"),
    pytest.param(lambda p, s: {"max_turns": p["max_turns_ceiling"]}, 200, None, id="R7-T02-max_turns_ceiling"),
    pytest.param(
        lambda p, s: {"max_turns": p["max_turns_ceiling"] + 1},
        422,
        "max_turns_above_ceiling",
        id="R7-T03-max_turns_above_ceiling",
    ),
    pytest.param(lambda p, s: {"max_turns": 0}, 422, "invalid_max_turns", id="R7-T04-max_turns_0"),
    pytest.param(lambda p, s: {"max_turns": -1}, 422, "invalid_max_turns", id="R7-T05-max_turns_negative"),
    pytest.param(lambda p, s: {"max_turns": "ten"}, 422, None, id="R7-T06-max_turns_string"),
    pytest.param(lambda p, s: {"max_turns": 2.5}, 422, None, id="R7-T07-max_turns_fraction"),
    pytest.param(lambda p, s: {"tool_timeout_s": 1}, 200, None, id="R7-O01-tool_timeout_1"),
    pytest.param(
        lambda p, s: {"tool_timeout_s": p["tool_timeout_s_ceiling"]}, 200, None, id="R7-O02-tool_timeout_ceiling"
    ),
    pytest.param(
        lambda p, s: {"tool_timeout_s": p["tool_timeout_s_ceiling"] + 1},
        422,
        "tool_timeout_above_ceiling",
        id="R7-O03-tool_timeout_above_ceiling",
    ),
    pytest.param(lambda p, s: {"tool_timeout_s": 0}, 422, "invalid_tool_timeout", id="R7-O04-tool_timeout_0"),
    pytest.param(lambda p, s: {"run_budget_usd": 0.01}, 200, None, id="R7-B01-budget_one_cent"),
    pytest.param(lambda p, s: {"run_budget_usd": p["run_budget_usd_ceiling"]}, 200, None, id="R7-B02-budget_ceiling"),
    pytest.param(
        lambda p, s: {"run_budget_usd": round(p["run_budget_usd_ceiling"] + 0.01, 2)},
        422,
        "run_budget_above_ceiling",
        id="R7-B03-budget_above_ceiling",
    ),
    pytest.param(lambda p, s: {"run_budget_usd": 0}, 422, "invalid_run_budget", id="R7-B04-budget_0"),
    pytest.param(lambda p, s: {"run_budget_usd": -5}, 422, "invalid_run_budget", id="R7-B05-budget_negative"),
    pytest.param(lambda p, s: {"run_budget_usd": "abc"}, 422, None, id="R7-B06-budget_string"),
    pytest.param(lambda p, s: {"max_turn": 5}, 422, None, id="R7-X01-unknown_field"),
    pytest.param(
        lambda p, s: {"sandbox_template": f"{s}nope"},
        422,
        "sandbox_template_not_allowed",
        id="R7-X02-template_not_allowed",
    ),
    pytest.param(
        lambda p, s: {"egress_allow": ["api.example.com"]},
        422,
        "egress_host_not_allowed",
        id="R7-E01-egress_host_not_allowed",
    ),
    pytest.param(
        lambda p, s: {"egress_allow": ["localhost"]}, 422, "invalid_egress_host", id="R7-E02-egress_localhost"
    ),
    pytest.param(lambda p, s: {"egress_allow": "api.example.com"}, 422, None, id="R7-E03-egress_not_a_list"),
    pytest.param(lambda p, s: {"egress_allow": []}, 200, None, id="R7-E04-egress_empty_list"),
    pytest.param(lambda p, s: {}, 200, None, id="R7-X05-empty_body_clears"),
]


@pytest.mark.parametrize(("make_body", "expected", "code"), PROFILE_CASES)
def test_execution_profile_bounds(creds, own_agent, execution_policy, remote_config, make_body, expected, code):
    body = make_body(execution_policy, remote_config.slug_prefix)
    if "api.example.com" in (execution_policy.get("allowed_egress_hosts") or []) and code == "egress_host_not_allowed":
        pytest.skip("api.example.com is on this instance's egress allow-list")
    response = creds["a_jwt"].put(f"/api/v1/agents/{own_agent['id']}/execution-profile", json=body)
    assert response.status_code == expected, f"{PROFILE_RULE}; {brief(response)}"
    if code:
        assert error_code(response) == code, f"{PROFILE_RULE}: named code {code!r} expected; {brief(response)}"
    if not body and expected == 200:
        assert _body(response).get("profile") is None, f"{PROFILE_RULE}: an empty body clears the profile"


@pytest.mark.parametrize(
    ("cred", "expected"),
    [
        pytest.param("a", (403,), id="R7-X03-pat_refused"),
        pytest.param("b_jwt", (403, 404), id="R7-X04-non_owner_refused"),
    ],
)
def test_execution_profile_write_gate(creds, own_agent, execution_policy, cred, expected):
    response = creds[cred].put(f"/api/v1/agents/{own_agent['id']}/execution-profile", json={"max_turns": 5})
    assert response.status_code in expected, f"{PROFILE_RULE}; {brief(response)}"


STATS_CASES = [
    pytest.param({"limit": 0}, 422, None, id="R2-P1-01-limit_0"),
    pytest.param({"limit": 1}, 200, 1, id="R2-P1-02-limit_1"),
    pytest.param({"limit": 200}, 200, 200, id="R2-P1-03-limit_200"),
    pytest.param({"limit": 201}, 422, None, id="R2-P1-04-limit_201"),
    pytest.param({"limit": "abc"}, 422, None, id="R2-P1-05-limit_string"),
    pytest.param({"offset": 0}, 200, None, id="R2-P1-06-offset_0"),
    pytest.param({"offset": -1}, 422, None, id="R2-P1-07-offset_negative"),
    pytest.param({"offset": 100000}, 200, 0, id="R2-P1-08-offset_past_end"),
    pytest.param({"days": 0}, 422, None, id="R2-P1-09-days_0"),
    pytest.param({"days": 1}, 200, None, id="R2-P1-10-days_1"),
    pytest.param({"days": 365}, 200, None, id="R2-P1-11-days_365"),
    pytest.param({"days": 366}, 422, None, id="R2-P1-12-days_366"),
    pytest.param({}, 200, None, id="R2-P1-13-defaults"),
]


@pytest.mark.parametrize(("params", "expected", "max_rows"), STATS_CASES)
def test_session_stats_pagination(creds, params, expected, max_rows):
    response = creds["a"].get("/api/me/stats/sessions", params=params)
    assert response.status_code == expected, f"{PAGINATION_RULE}; {brief(response)}"
    if max_rows is not None:
        rows = _body(response).get("rows") or []
        assert len(rows) <= max_rows, f"{PAGINATION_RULE}: at most {max_rows} rows, got {len(rows)}"


MARKETPLACE_CASES = [
    pytest.param({"page": 0}, 422, None, id="R2-P2-01-page_0"),
    pytest.param({"page": 1}, 200, None, id="R2-P2-02-page_1"),
    pytest.param({"page": 9999}, 200, 0, id="R2-P2-03-page_past_end"),
    pytest.param({"page_size": 0}, 422, None, id="R2-P2-04-page_size_0"),
    pytest.param({"page_size": 1}, 200, 1, id="R2-P2-05-page_size_1"),
    pytest.param({"page_size": 100}, 200, 100, id="R2-P2-06-page_size_100"),
    pytest.param({"page_size": 101}, 422, None, id="R2-P2-07-page_size_101"),
    pytest.param({"page": -1}, 422, None, id="R2-P2-08-page_negative"),
    pytest.param({"page_size": "x"}, 422, None, id="R2-P2-09-page_size_string"),
]


@pytest.mark.parametrize(("params", "expected", "max_items"), MARKETPLACE_CASES)
def test_marketplace_pagination(creds, params, expected, max_items):
    response = creds["a"].get("/api/marketplace/items", params=params)
    assert response.status_code == expected, f"{PAGINATION_RULE}; {brief(response)}"
    if max_items is not None:
        items = _body(response).get("items") or []
        assert len(items) <= max_items, f"{PAGINATION_RULE}: at most {max_items} items, got {len(items)}"


def _create_collection(client, seeder, admin, body: dict):
    response = client.post("/api/collections", json=body)
    if response.status_code < 300:
        collection_id = _body(response).get("id")
        if collection_id:
            track(seeder, f"W2A collection ({collection_id})", admin, f"/api/collections/{collection_id}")
    return response


@pytest.fixture(scope="module")
def own_collection(creds, seeder, admin, remote_config):
    name = f"{remote_config.prefix}w2a-col"
    response = _create_collection(creds["a"], seeder, admin, {"name": name})
    assert response.status_code == 201, f"W2A precondition: analyst_a creates a collection; {brief(response)}"
    return _body(response)


FILE_LIST_CASES = [
    pytest.param({"limit": 0}, 200, {"limit": 1}, id="R2-F-01-limit_0_clamped_1"),
    pytest.param({"limit": 1}, 200, {"limit": 1}, id="R2-F-02-limit_1"),
    pytest.param({"limit": 200}, 200, {"limit": 200}, id="R2-F-03-limit_200"),
    pytest.param({"limit": 201}, 200, {"limit": 200}, id="R2-F-04-limit_201_clamped_200"),
    pytest.param({"limit": -3}, 200, {"limit": 1}, id="R2-F-05-limit_negative_clamped_1"),
    pytest.param({"offset": -5, "limit": 2}, 200, {"limit": 2, "offset": 0}, id="R2-F-06-offset_negative_clamped_0"),
    pytest.param({"limit": "abc"}, 422, {}, id="R2-F-07-limit_string"),
]


@pytest.mark.parametrize(("params", "expected", "echo"), FILE_LIST_CASES)
def test_collection_file_list_clamps(creds, own_collection, params, expected, echo):
    response = creds["a"].get(f"/api/collections/{own_collection['id']}/files", params=params)
    assert response.status_code == expected, f"{PAGINATION_RULE}; {brief(response)}"
    body = _body(response)
    got = {key: body.get(key) for key in echo}
    assert got == echo, f"{PAGINATION_RULE}: expected the clamped {echo}, got {got}"


SAMPLE_CASES = [
    pytest.param({"n": 0}, 422, None, id="R2-N-01-n_0"),
    pytest.param({"n": 1}, 200, 1, id="R2-N-02-n_1"),
    pytest.param({"n": 100}, 200, 100, id="R2-N-03-n_100"),
    pytest.param({"n": 101}, 422, None, id="R2-N-04-n_101"),
    pytest.param({"n": "abc"}, 422, None, id="R2-N-05-n_string"),
    pytest.param({}, 200, SAMPLE_DEFAULT_ROWS, id="R2-N-06-n_omitted_defaults_5"),
]


@pytest.mark.parametrize(("params", "expected", "rows"), SAMPLE_CASES)
def test_sample_row_bounds(admin, seeded_tables, params, expected, rows):
    response = admin.get(f"/api/v2/sample/{seeded_tables.granted}", params=params)
    assert response.status_code == expected, f"{PAGINATION_RULE}; {brief(response)}"
    if rows is not None:
        got = len(_body(response).get("rows") or [])
        assert got == rows, f"{PAGINATION_RULE}: sample must return {rows} rows, got {got}"


QUERY_CASES = [
    pytest.param(OMIT, QUERY_RANGE_ROWS, 200, QUERY_DEFAULT_LIMIT, True, id="R3-Q01-limit_omitted"),
    pytest.param(1, QUERY_RANGE_ROWS, 200, 1, True, id="R3-Q02-limit_1"),
    pytest.param(QUERY_RANGE_ROWS - 1, QUERY_RANGE_ROWS, 200, QUERY_RANGE_ROWS - 1, True, id="R3-Q03-limit_n_minus_1"),
    pytest.param(QUERY_RANGE_ROWS, QUERY_RANGE_ROWS, 200, QUERY_RANGE_ROWS, False, id="R3-Q04-limit_n"),
    pytest.param(QUERY_RANGE_ROWS + 1, QUERY_RANGE_ROWS, 200, QUERY_RANGE_ROWS, False, id="R3-Q05-limit_n_plus_1"),
    pytest.param(0, QUERY_RANGE_ROWS, 200, QUERY_DEFAULT_LIMIT, True, id="R3-Q06-limit_0_defaults"),
    pytest.param(-1, QUERY_RANGE_ROWS, 200, QUERY_DEFAULT_LIMIT, True, id="R3-Q07-limit_negative_defaults"),
    pytest.param("abc", QUERY_RANGE_ROWS, 422, None, None, id="R3-Q08-limit_string"),
    pytest.param(1.5, QUERY_RANGE_ROWS, 422, None, None, id="R3-Q09-limit_fraction"),
    pytest.param(None, QUERY_RANGE_ROWS, 422, None, None, id="R3-Q10-limit_null"),
    pytest.param("500", QUERY_RANGE_ROWS, 200, 500, True, id="R3-Q11-limit_numeric_string"),
    pytest.param(
        QUERY_ROW_CEILING + 1,
        QUERY_ROW_CEILING + 1,
        200,
        QUERY_ROW_CEILING,
        True,
        id="R3-Q12-limit_above_ceiling_clamped",
    ),
]


@pytest.mark.parametrize(("limit", "range_rows", "expected", "rows", "truncated"), QUERY_CASES)
def test_query_row_limit(creds, limit, range_rows, expected, rows, truncated):
    payload: dict = {"sql": f"SELECT * FROM range({range_rows})"}
    if limit is not OMIT:
        payload["limit"] = limit
    response = creds["a"].post("/api/query", json=payload)
    assert response.status_code == expected, f"{QUERY_RULE}; {brief(response)}"
    if rows is None:
        return
    body = _body(response)
    got = len(body.get("rows") or [])
    assert got == rows, f"{QUERY_RULE}: expected {rows} rows, got {got} (row_count={body.get('row_count')})"
    assert body.get("truncated") is truncated, f"{QUERY_RULE}: truncated must be {truncated}"


def _png_1x1() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\xff\xff")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def _zip_with_text() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("inner.txt", "W2A zip member\n")
    return buffer.getvalue()


UPLOAD_CASES = [
    pytest.param("w2a.txt", b"W2A boundary text\n", (201,), id="R4-F01-txt"),
    pytest.param("w2a-upper.TXT", b"W2A upper-case extension\n", (201,), id="R4-F02-txt_upper_case"),
    pytest.param("w2a.csv", b"a,b\n1,2\n", (201,), id="R4-F03-csv"),
    pytest.param("w2a.png", _png_1x1(), (201,), id="R4-F04-png", marks=pytest.mark.llm),
    pytest.param("w2a.zip", _zip_with_text(), (201,), id="R4-F05-zip_bundle"),
    pytest.param("w2a.tiff", b"II*\x00\x08\x00\x00\x00", (422,), id="R4-F06-tiff_unsupported"),
    pytest.param("w2a.msg", b"\xd0\xcf\x11\xe0W2A", (422,), id="R4-F07-msg_unsupported"),
    pytest.param("w2a.exe", b"MZW2A", (422,), id="R4-F08-exe_unsupported"),
    pytest.param("w2a-noext", b"W2A no extension\n", (422,), id="R4-F09-no_extension"),
    pytest.param("w2a-empty.txt", b"", (400, 422), id="R4-F10-empty_file"),
]


@pytest.mark.parametrize(("filename", "content", "expected"), UPLOAD_CASES)
def test_collection_upload_types(creds, own_collection, filename, content, expected):
    response = creds["a"].post(
        f"/api/collections/{own_collection['id']}/files",
        files=[("files", (filename, content, "application/octet-stream"))],
    )
    assert response.status_code in expected, f"{UPLOAD_RULE}; {brief(response)}"


def test_collection_upload_needs_files_field_R4_F11(creds, own_collection):
    response = creds["a"].post(f"/api/collections/{own_collection['id']}/files", data={"note": "no files"})
    assert response.status_code == 422, f"{UPLOAD_RULE}; {brief(response)}"


@pytest.fixture(scope="module")
def group_pair(admin, seeder, remote_config, personas):
    groups = {}
    for key in ("g1", "g2"):
        name = f"{remote_config.prefix}w2a-{key}"
        response = admin.post("/api/admin/groups", json={"name": name})
        assert response.status_code == 201, f"W2A precondition: admin creates group {key}; {brief(response)}"
        group_id = _body(response)["id"]
        track(seeder, f"W2A group ({group_id})", admin, f"/api/admin/groups/{group_id}")
        groups[key] = {"id": group_id, "name": name}
    return groups


def _create_group(client, seeder, admin, body: dict):
    response = client.post("/api/admin/groups", json=body)
    if response.status_code < 300:
        group_id = _body(response).get("id")
        if group_id:
            track(seeder, f"W2A group ({group_id})", admin, f"/api/admin/groups/{group_id}")
    return response


GROUP_CREATE_CASES = [
    pytest.param("admin", lambda p, g: {"name": f"{p}w2a-g01"}, 201, id="R5-G01-create_valid"),
    pytest.param("admin", lambda p, g: {"name": ""}, (400, 422), id="R5-G02-create_empty"),
    pytest.param("admin", lambda p, g: {"name": "   "}, 400, id="R5-G03-create_blank"),
    pytest.param("admin", lambda p, g: {}, 422, id="R5-G04-create_name_missing"),
    pytest.param("admin", lambda p, g: {"name": g["g1"]["name"]}, 409, id="R5-G05-create_duplicate"),
    pytest.param("admin", lambda p, g: {"name": f"  {g['g1']['name']}  "}, 409, id="R5-G06-create_duplicate_padded"),
    pytest.param("a", lambda p, g: {"name": f"{p}w2a-g07"}, 403, id="R5-G07-create_as_analyst"),
    pytest.param("admin", lambda p, g: {"name": f"{p}A"}, 409, id="R5-G08-create_duplicate_of_seeded"),
    pytest.param("admin", lambda p, g: {"name": f"{p}w2a-g09"}, 201, id="R5-G09-create_second_valid"),
]


@pytest.mark.parametrize(("cred", "make_body", "expected"), GROUP_CREATE_CASES)
def test_group_create_names(creds, admin, seeder, remote_config, group_pair, cred, make_body, expected):
    response = _create_group(creds[cred], seeder, admin, make_body(remote_config.prefix, group_pair))
    assert response.status_code in _statuses(expected), f"{GROUP_RULE}; {brief(response)}"


def _rename(admin, group: dict, name: str):
    return admin.patch(f"/api/admin/groups/{group['id']}", json={"name": name})


def _restore_group_names(admin, group_pair) -> None:
    failures = []
    for group in group_pair.values():
        response = _rename(admin, group, group["name"])
        if response.status_code != 200:
            failures.append(brief(response))
    if failures:
        pytest.fail("W2A group names NOT restored: " + "; ".join(failures), pytrace=False)


GROUP_RENAME_CASES = [
    pytest.param("g1", lambda p, g: g["g2"]["name"], (409,), id="R5-G10-rename_to_taken"),
    pytest.param("g1", lambda p, g: "   ", (400,), id="R5-G11-rename_blank"),
    pytest.param("g1", lambda p, g: f"{p}w2a-g12", (200,), id="R5-G12-rename_valid"),
    pytest.param("g1", lambda p, g: "", (400,), id="R5-G13-rename_empty"),
    pytest.param("g1", lambda p, g: f"{p}w2a-g15", (200,), id="R5-G15-rename_valid_again"),
    pytest.param("g2", lambda p, g: " ", (400,), id="R5-G16-rename_single_space"),
    pytest.param("g2", lambda p, g: f"{p}w2a-g18", (200,), id="R5-G18-rename_back"),
]


@pytest.mark.parametrize(("key", "make_name", "expected"), GROUP_RENAME_CASES)
def test_group_rename_names(admin, remote_config, group_pair, key, make_name, expected):
    group = group_pair[key]
    try:
        response = _rename(admin, group, make_name(remote_config.prefix, group_pair))
        assert response.status_code in expected, f"{GROUP_RULE}; {brief(response)}"
        if response.status_code == 200:
            stored = _body(response).get("name")
            assert stored and stored.strip(), f"{GROUP_RULE}: a rename must never store a blank name, got {stored!r}"
    finally:
        _restore_group_names(admin, group_pair)


@pytest.mark.parametrize(
    ("first", "first_name", "second", "second_name", "expected"),
    [
        pytest.param("g1", "", "g2", "  ", (400,), id="R5-G14-rename_blank_while_another_is_blank"),
        pytest.param("g2", " ", "g1", "", (400, 409), id="R5-G17-rename_collides_with_blank_name"),
    ],
)
def test_group_rename_collision_wording(admin, group_pair, first, first_name, second, second_name, expected):
    try:
        _rename(admin, group_pair[first], first_name)
        response = _rename(admin, group_pair[second], second_name)
        detail = error_code(response) or ""
        assert response.status_code in expected, f"{GROUP_RULE}; {brief(response)}"
        assert "duckdb" not in detail.lower(), (
            f"{GROUP_RULE}: a rename collision must read like the create collision, not blame the DuckDB "
            f"app-state backend; status={response.status_code}"
        )
    finally:
        _restore_group_names(admin, group_pair)


COLLECTION_CREATE_CASES = [
    pytest.param(lambda p, s: {"name": f"{p}w2a-c01"}, 201, None, id="R5-C01-create_valid"),
    pytest.param(lambda p, s: {"name": ""}, 422, None, id="R5-C02-create_empty"),
    pytest.param(lambda p, s: {}, 422, None, id="R5-C03-create_name_missing"),
    pytest.param(lambda p, s: {"name": padded(p, 255, "c")}, 201, None, id="R5-C04-name_255"),
    pytest.param(lambda p, s: {"name": padded(p, 256, "c")}, 422, None, id="R5-C05-name_256"),
    pytest.param(lambda p, s: {"name": f"{p}w2a-c06", "slug": padded(s, 100, "s")}, 201, None, id="R5-C06-slug_100"),
    pytest.param(lambda p, s: {"name": f"{p}w2a-c07", "slug": padded(s, 101, "s")}, 422, None, id="R5-C07-slug_101"),
    pytest.param(
        lambda p, s: {"name": f"{p}w2a-c08", "slug": f"{s.upper()}W2A/Norm Slug"},
        201,
        None,
        id="R5-C08-slug_normalized",
    ),
    pytest.param(lambda p, s: {"name": 12345}, 422, None, id="R5-C10-name_integer"),
    pytest.param(lambda p, s: {"name": f"  {p}w2a-c14  "}, 201, "{p}w2a-c14", id="R5-C14-name_padded_trimmed"),
    pytest.param(lambda p, s: {"name": f" {p}w2a-c16 "}, 201, "{p}w2a-c16", id="R5-C16-name_padded_trimmed_again"),
]


@pytest.mark.parametrize(("make_body", "expected", "stored_name"), COLLECTION_CREATE_CASES)
def test_collection_create_names(creds, admin, seeder, remote_config, make_body, expected, stored_name):
    body = make_body(remote_config.prefix, remote_config.slug_prefix)
    response = _create_collection(creds["a"], seeder, admin, body)
    assert response.status_code == expected, f"{COLLECTION_RULE}; {brief(response)}"
    if expected != 201:
        return
    created = _body(response)
    slug = str(created.get("slug") or "")
    assert COLLECTION_SLUG_RE.match(slug) and len(slug) <= 100, f"{COLLECTION_RULE}: stored slug {slug!r}"
    if stored_name is not None:
        assert created.get("name") == stored_name.format(p=remote_config.prefix), (
            f"{COLLECTION_RULE}: create must trim the name like PATCH does, got {created.get('name')!r}"
        )


def test_collection_duplicate_slug_R5_C09(creds, admin, seeder, remote_config):
    slug = f"{remote_config.slug_prefix}w2a-c09"
    first = _create_collection(creds["a"], seeder, admin, {"name": f"{remote_config.prefix}w2a-c09", "slug": slug})
    assert first.status_code == 201, f"W2A precondition: first collection with the slug; {brief(first)}"
    second = _create_collection(creds["a"], seeder, admin, {"name": f"{remote_config.prefix}w2a-c09b", "slug": slug})
    assert second.status_code == 409, f"{COLLECTION_RULE}; {brief(second)}"


COLLECTION_PATCH_CASES = [
    pytest.param(lambda p: "   ", (400, 422), None, id="R5-C11-patch_blank"),
    pytest.param(lambda p: "", (400, 422), None, id="R5-C12-patch_empty"),
    pytest.param(lambda p: f"{p}w2a-c13", (200,), "{p}w2a-c13", id="R5-C13-patch_valid"),
    pytest.param(lambda p: f"  {p}w2a-c15  ", (200,), "{p}w2a-c15", id="R5-C15-patch_padded_trimmed"),
]


@pytest.mark.parametrize(("make_name", "expected", "stored"), COLLECTION_PATCH_CASES)
def test_collection_patch_names(creds, own_collection, remote_config, make_name, expected, stored):
    path = f"/api/collections/{own_collection['id']}"
    try:
        response = creds["a"].patch(path, json={"name": make_name(remote_config.prefix)})
        assert response.status_code in expected, f"{COLLECTION_RULE}; {brief(response)}"
        if stored is not None:
            want = stored.format(p=remote_config.prefix)
            got = _body(response).get("name")
            assert got == want, f"{COLLECTION_RULE}: PATCH must store the trimmed name, got {got!r}"
    finally:
        restored = creds["a"].patch(path, json={"name": own_collection["name"]})
        assert restored.status_code == 200, f"W2A cleanup: collection name NOT restored; {brief(restored)}"


AGENT_CREATE_CASES = [
    pytest.param(lambda p, s: {"name": f"{p}w2a-a01", "slug": f"{s}w2a-a01"}, 201, id="R5-A01-name_and_slug"),
    pytest.param(lambda p, s: {"name": ""}, 400, id="R5-A02-name_empty"),
    pytest.param(lambda p, s: {"name": "   "}, 400, id="R5-A03-name_blank"),
    pytest.param(lambda p, s: {}, (400, 422), id="R5-A04-name_missing"),
    pytest.param(lambda p, s: {"name": f"{p}w2a-a05", "slug": padded(s, 64, "x")}, 201, id="R5-A05-slug_64"),
    pytest.param(lambda p, s: {"name": f"{p}w2a-a06", "slug": padded(s, 65, "y")}, 400, id="R5-A06-slug_65"),
    pytest.param(
        lambda p, s: {"name": f"{p}w2a-a07", "slug": f"{s[0].upper()}{s[1:]}upper"}, 400, id="R5-A07-slug_upper"
    ),
    pytest.param(lambda p, s: {"name": f"{p}w2a-a08", "slug": f"-{s}lead"}, 400, id="R5-A08-slug_leading_hyphen"),
    pytest.param(
        lambda p, s: {"name": f"{p}w2a-a09", "slug": f"{s.replace('-', '_')}us"}, 400, id="R5-A09-slug_underscore"
    ),
    pytest.param(lambda p, s: {"name": f"{p}w2a-a10", "slug": "default"}, 400, id="R5-A10-slug_reserved_default"),
    pytest.param(lambda p, s: {"name": f"{p}w2a-a11", "slug": str(uuid.uuid4())}, 400, id="R5-A11-slug_uuid_shaped"),
    pytest.param(lambda p, s: {"name": padded(f"{p}w2a-", 70, "n")}, 201, id="R5-A13-auto_slug_from_70_char_name"),
    pytest.param(lambda p, s: {"name": padded(f"{p}w2a-", 120, "n")}, 201, id="R5-A14-auto_slug_from_120_char_name"),
    pytest.param(lambda p, s: {"name": padded(f"{p}w2a-", 80, "r")}, 201, id="R5-A17-auto_slug_from_80_char_name"),
    pytest.param(
        lambda p, s: {"name": f"{p}w2a-a18", "slug": padded(f"{s}w2a-", 80, "r")}, 400, id="R5-A18-explicit_slug_80"
    ),
]


@pytest.mark.parametrize(("make_body", "expected"), AGENT_CREATE_CASES)
def test_agent_create_names(request, admin, creds, seeder, remote_config, make_body, expected):
    if request.node.callspec.id in UNNAMED_AGENT_CASES and agent_chat_setup_on(admin):
        pytest.skip("agent_chat_setup is on here, so an agent created without a name gets a generated one")
    response = _create_agent(creds["a_jwt"], seeder, make_body(remote_config.prefix, remote_config.slug_prefix))
    assert response.status_code in _statuses(expected), f"{AGENT_RULE}; {brief(response)}"
    if expected == 201:
        slug = str(_body(response).get("slug") or "")
        assert AGENT_SLUG_RE.match(slug), (
            f"{AGENT_RULE}: every stored slug, auto-derived or explicit, must satisfy the slug grammar; "
            f"got a {len(slug)}-char slug"
        )


def test_agent_duplicate_slug_R5_A12(creds, seeder, remote_config):
    slug = f"{remote_config.slug_prefix}w2a-a12"
    first = _create_agent(creds["a_jwt"], seeder, {"name": f"{remote_config.prefix}w2a-a12", "slug": slug})
    assert first.status_code == 201, f"W2A precondition: first agent with the slug; {brief(first)}"
    second = _create_agent(creds["a_jwt"], seeder, {"name": f"{remote_config.prefix}w2a-a12b", "slug": slug})
    assert second.status_code == 409, f"{AGENT_RULE}; {brief(second)}"


def test_agent_create_needs_session_R5_A15(admin, creds, seeder, remote_config):
    response = _create_agent(creds["a"], seeder, {"name": f"{remote_config.prefix}w2a-a15"}, owner=creds["a_jwt"])
    if agent_chat_setup_on(admin):
        assert response.status_code == 201, (
            f"{AGENT_RULE}: with agent_chat_setup on, a person's own token creates an agent; {brief(response)}"
        )
    else:
        assert response.status_code == 403, f"{AGENT_RULE}: creating an agent requires a session; {brief(response)}"


def test_agent_truncated_slug_lookup_R5_A16(creds, seeder, remote_config):
    created = _create_agent(creds["a_jwt"], seeder, {"name": padded(f"{remote_config.prefix}w2a-", 70, "t")})
    assert created.status_code == 201, f"W2A precondition: agent with a long name; {brief(created)}"
    slug = str(_body(created).get("slug") or "")
    response = creds["a_jwt"].get(f"/api/v1/agents/{slug[:64]}")
    assert response.status_code in (200, 404), f"{AGENT_RULE}: lookup must answer cleanly; {brief(response)}"


def _create_chat(client, seeder, title: str) -> str | None:
    response = client.post("/api/chat/sessions", json={"title": title})
    if response.status_code != 201:
        return None
    chat_id = _body(response).get("id")
    if chat_id:
        track(seeder, f"W2A chat ({chat_id})", client, f"/api/chat/sessions/{chat_id}/permanent")
    return chat_id


@pytest.fixture(scope="module")
def chats(creds, admin, seeder, remote_config):
    own = _create_chat(creds["a_jwt"], seeder, f"{remote_config.prefix}w2a-own-chat")
    if own is None:
        pytest.skip("analyst_a cannot start a chat session on this instance")
    other = _create_chat(admin, seeder, f"{remote_config.prefix}w2a-other-chat")
    return {"own": own, "other": other}


CHAT_UPLOAD_CASES = [
    pytest.param(lambda c: {"kind": "data"}, True, (422,), id="R6-U01-chat_id_missing"),
    pytest.param(lambda c: {"kind": "data", "chat_id": ""}, True, (404, 422), id="R6-U02-chat_id_empty"),
    pytest.param(lambda c: {"kind": "data", "chat_id": str(uuid.uuid4())}, True, (404,), id="R6-U03-chat_unknown"),
    pytest.param(lambda c: {"kind": "data", "chat_id": c["other"]}, True, (404,), id="R6-U04-chat_of_another_user"),
    pytest.param(lambda c: {"chat_id": c["own"]}, True, (422,), id="R6-U05-kind_missing"),
    pytest.param(lambda c: {"kind": "data", "chat_id": c["own"]}, False, (422,), id="R6-U06-file_missing"),
    pytest.param(lambda c: {"kind": "image", "chat_id": c["own"]}, True, (415,), id="R6-U07-csv_as_image"),
    pytest.param(lambda c: {"kind": "data", "chat_id": c["own"]}, True, (200,), id="R6-U08-own_chat_data_csv"),
]


@pytest.mark.parametrize(("make_fields", "with_file", "expected"), CHAT_UPLOAD_CASES)
def test_chat_upload_requires_own_chat(creds, remote_config, chats, make_fields, with_file, expected):
    fields = make_fields(chats)
    if fields.get("chat_id", "") is None:
        pytest.skip("the admin could not start a chat session, so there is no other user's chat")
    files = [("file", (f"{remote_config.prefix}w2a-chat.csv", b"a,b\n1,2\n", "text/csv"))] if with_file else None
    response = creds["a"].post("/api/chat/uploads", data=fields, files=files)
    assert response.status_code in expected, f"{CHAT_UPLOAD_RULE}; {brief(response)}"


HINT_DEPENDENT = object()
TIMEOUT: tuple[str, ...] = ("extraction", "timeout_s")
STALL: tuple[str, ...] = ("extraction", "stall_after_s")
RETRY: tuple[str, ...] = ("support", "retry_interval")

SERVER_CONFIG_CASES = [
    pytest.param(TIMEOUT, 59, 422, id="R8-T01-timeout_59"),
    pytest.param(TIMEOUT, 60, 200, id="R8-T02-timeout_60"),
    pytest.param(TIMEOUT, 86400, 200, id="R8-T03-timeout_86400"),
    pytest.param(TIMEOUT, 86401, 422, id="R8-T04-timeout_86401"),
    pytest.param(TIMEOUT, 0, HINT_DEPENDENT, id="R8-T05-timeout_0_unbounded_per_hint"),
    pytest.param(TIMEOUT, 0, HINT_DEPENDENT, id="R8-T05b-timeout_0_unbounded_per_hint_repro"),
    pytest.param(TIMEOUT, "600", 422, id="R8-T06-timeout_string"),
    pytest.param(TIMEOUT, 600.5, 422, id="R8-T07-timeout_fraction"),
    pytest.param(TIMEOUT, True, 422, id="R8-T08-timeout_boolean"),
    pytest.param(TIMEOUT, None, 200, id="R8-T09-timeout_null"),
    pytest.param(STALL, 59, 422, id="R8-S01-stall_59"),
    pytest.param(STALL, 60, 200, id="R8-S02-stall_60"),
    pytest.param(STALL, 86400, 200, id="R8-S03-stall_86400"),
    pytest.param(STALL, 86401, 422, id="R8-S04-stall_86401"),
    pytest.param(STALL, -60, 422, id="R8-S05-stall_negative"),
    pytest.param(STALL, None, 200, id="R8-S06-stall_null"),
    pytest.param(RETRY, 59, 422, id="R8-R01-retry_59"),
    pytest.param(RETRY, 60, 200, id="R8-R02-retry_60"),
    pytest.param(RETRY, 90, 422, id="R8-R03-retry_not_multiple_of_60"),
    pytest.param(RETRY, 120, 200, id="R8-R04-retry_120"),
    pytest.param(RETRY, 0, 422, id="R8-R05-retry_0"),
    pytest.param(RETRY, "900", 422, id="R8-R06-retry_string"),
    pytest.param(RETRY, None, 200, id="R8-R07-retry_null"),
]


@pytest.mark.parametrize(("path", "value", "expected"), SERVER_CONFIG_CASES)
def test_server_config_numeric_bounds(admin, path, value, expected):
    rule = SERVER_CONFIG_RULE
    if expected is HINT_DEPENDENT:
        hint = str(known_field(admin, path[0], path[1]).get("hint") or "")
        documents_unbounded = "0 = unbounded" in hint
        expected = 200 if documents_unbounded else 422
        rule = f"{rule}; the {dotted(path)} hint says '0 = unbounded': {documents_unbounded}"
    with preserved(admin, path):
        response = post_sections(admin, nested(path, value))
    assert response.status_code == expected, f"{rule}; {brief(response)}"
