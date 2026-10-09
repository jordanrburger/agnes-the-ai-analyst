from __future__ import annotations

import pytest

from tests.test_agents_spending_token_js import _run

_ROUTES = (
    "const MAND = { id: 'm1', agent_id: 'ag1', session_id: null, status: 'active', amount_usd: '5', period: 'none',"
    " per_purchase_cap_usd: null, expires_at: '2026-12-01T00:00:00Z', task: 'buy data', revision: 3, spenders: [] };"
    "let funding = { source: 'none' };"
    "let mandates = [];"
    "let groups = [{ id: 'g-all', name: 'Everyone', is_everyone: true }, { id: 'g-ops', name: 'Operations', is_everyone: false }];"
    "let purchases = { purchases: [], totals: { settled_usd: null, outstanding_usd: null } };"
    "const echo = (b) => ({ ok: true, status: 200, body: Object.assign({}, MAND, { revision: MAND.revision + 1,"
    " spenders: (b.spenders || []).map((r) => ({ type: r.type, id: r.id, name: r.id, email: null, added_by: 'u1', added_at: 'x' })) }) });"
    "let patch = echo;"
    "reply = (url, init) => {"
    "  if (init.method === 'PATCH') return patch(JSON.parse(init.body));"
    "  if (url.indexOf('/api/sharing/groups') === 0) return { ok: true, status: 200, body: groups };"
    "  if (url.indexOf('/wallet/funding') > 0) return { ok: true, status: 200, body: funding };"
    "  if (url.indexOf('/wallet/my/purchases') > 0) return { ok: true, status: 200, body: purchases };"
    "  if (url.indexOf('/wallet/mandates') > 0) return { ok: true, status: 200, body: mandates };"
    "  return { ok: true, status: 200, body: [] };"
    "};"
    "async function render(a) {"
    "  await window.AgentSpending.open(a); await tick(); await tick();"
    "  return window.AgentSpending.sectionHtml(a, 7, false);"
    "}"
)


def _go(body: str) -> dict:
    return _run(_ROUTES + body)


def test_owner_with_no_spenders_sees_the_picker_and_loads_only_selectable_groups():
    out = _go("mandates = [MAND]; out.html = await render(agent()); out.calls = calls.map((c) => c.url);")
    html = out["html"]
    assert "Others who may spend from this budget" in html
    assert "Only you can spend from this budget." in html
    assert 'data-sp-share="email"' in html and "data-sp-spender-add-user" in html
    assert "data-sp-spender-add-group" in html
    assert "Operations" in html
    assert "Everyone" not in html
    assert not [u for u in out["calls"] if "/wallet/funding" in u]


def test_owner_with_a_person_and_a_group_spender_can_remove_each():
    out = _go(
        "mandates = [Object.assign({}, MAND, { spenders: ["
        "{ type: 'user', id: 'u2', name: 'Bob', email: 'bob@example.com', added_by: 'u1', added_at: '2026-10-01T00:00:00Z' },"
        "{ type: 'group', id: 'g-ops', name: 'Operations', email: null, added_by: 'u1', added_at: '2026-10-01T00:00:00Z' }] })];"
        "out.html = await render(agent());"
    )
    html = out["html"]
    assert "Bob (bob@example.com)" in html
    assert "Group Operations" in html
    assert 'data-sp-spender-remove="user:u2"' in html
    assert 'data-sp-spender-remove="group:g-ops"' in html
    assert "Only you can spend from this budget." not in html


def test_adding_a_person_patches_the_whole_list_with_the_revision_it_read():
    out = _go(
        "mandates = [Object.assign({}, MAND, { spenders: [{ type: 'group', id: 'g-ops', name: 'Operations', added_by: 'u1', added_at: 'x' }] })];"
        "const a = agent(); await render(a);"
        "fire('input', { 'data-sp-share': 'email' }, ' bob@example.com ');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick();"
        "out.patch = calls.filter((c) => c.method === 'PATCH');"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert out["patch"] == [
        {
            "url": "/api/v1/wallet/mandates/m1",
            "method": "PATCH",
            "body": {
                "expected_revision": 3,
                "spenders": [{"type": "group", "id": "g-ops"}, {"type": "user", "id": "bob@example.com"}],
            },
        }
    ]


def test_adding_a_group_and_removing_one_send_their_lists():
    out = _go(
        "mandates = [Object.assign({}, MAND, { spenders: [{ type: 'user', id: 'u2', name: 'Bob', email: 'bob@example.com', added_by: 'u1', added_at: 'x' }] })];"
        "const a = agent(); await render(a);"
        "fire('change', { 'data-sp-share': 'group' }, 'g-ops');"
        "fire('click', { 'data-sp-spender-add-group': '' }); await tick(); await tick();"
        "fire('click', { 'data-sp-spender-remove': 'user:u2' }); await tick(); await tick();"
        "out.bodies = calls.filter((c) => c.method === 'PATCH').map((c) => c.body);"
    )
    assert out["bodies"][0]["spenders"] == [{"type": "user", "id": "u2"}, {"type": "group", "id": "g-ops"}]
    assert out["bodies"][1] == {"expected_revision": 4, "spenders": [{"type": "group", "id": "g-ops"}]}


def test_removing_the_last_spender_sends_an_empty_list_not_an_omitted_one():
    out = _go(
        "mandates = [Object.assign({}, MAND, { spenders: [{ type: 'user', id: 'u2', name: 'Bob', email: null, added_by: 'u1', added_at: 'x' }] })];"
        "await render(agent());"
        "fire('click', { 'data-sp-spender-remove': 'user:u2' }); await tick(); await tick();"
        "out.body = calls.filter((c) => c.method === 'PATCH')[0].body;"
    )
    assert out["body"] == {"expected_revision": 3, "spenders": []}


def test_revision_conflict_recovers_from_detail_mandate_and_shows_the_message():
    out = _go(
        "mandates = [MAND];"
        "const fresh = Object.assign({}, MAND, { revision: 9, spenders: [{ type: 'user', id: 'u7', name: 'Carol', email: null, added_by: 'u1', added_at: 'x' }] });"
        "patch = () => ({ ok: false, status: 409, body: { detail: { code: 'mandate_revision_conflict', message: 'reload', mandate: fresh } } });"
        "const a = agent(); await render(a);"
        "fire('input', { 'data-sp-share': 'email' }, 'bob@example.com');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick();"
        "out.html = body.innerHTML;"
        "out.reads = calls.filter((c) => c.method === 'GET' && c.url.indexOf('/wallet/mandates') > 0).length;"
        "patch = echo;"
        "fire('click', { 'data-sp-spender-remove': 'user:u7' }); await tick(); await tick();"
        "out.next = calls.filter((c) => c.method === 'PATCH').pop().body;"
    )
    assert "This budget changed while you were editing; review and save again." in out["html"]
    assert "Carol" in out["html"]
    assert out["reads"] == 1
    assert out["next"] == {"expected_revision": 9, "spenders": []}


def test_purchase_in_flight_shows_its_message_and_keeps_the_typed_person():
    out = _go(
        "mandates = [MAND];"
        "patch = () => ({ ok: false, status: 409, body: { detail: { code: 'purchase_in_flight', message: 'raw' } } });"
        "const a = agent(); await render(a);"
        "fire('input', { 'data-sp-share': 'email' }, 'bob@example.com');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick();"
        "out.html = body.innerHTML;"
    )
    assert "A purchase is in progress; try again in a moment." in out["html"]
    assert 'value="bob@example.com"' in out["html"]


def test_mandate_changed_is_not_handled_by_the_picker():
    out = _go(
        "mandates = [MAND];"
        "patch = () => ({ ok: false, status: 409, body: { detail: { code: 'mandate_changed', message: 'The budget changed.', mandate: MAND } } });"
        "const a = agent(); await render(a);"
        "fire('input', { 'data-sp-share': 'email' }, 'bob@example.com');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick();"
        "out.html = body.innerHTML;"
        "out.reads = calls.filter((c) => c.method === 'GET' && c.url.indexOf('/wallet/mandates') > 0).length;"
    )
    assert "while you were editing" not in out["html"]
    assert out["reads"] == 1


def test_spender_on_a_shared_budget_sees_the_payer_and_only_their_own_purchases_with_no_balance():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada <Owner>', mandate_id: null };"
        "purchases = { purchases: [{ purchase_id: 'p1', merchant: { display_name: 'Weather Co', origin: 'https://w.example' },"
        " payer: { id: 'u1' }, spent_by: { id: 'u2' }, amount_usd: '0.25', payment_state: 'settled', reserved_at: '2026-10-02T10:00:00Z', resource_url: 'https://w.example/x' },"
        " { purchase_id: 'p2', payer: { id: 'u1' }, spent_by: { id: 'u2' }, merchant: null, amount_usd: null, payment_state: 'reserved', reserved_at: null, resource_url: 'https://z.example/y' }],"
        " totals: { settled_usd: null, outstanding_usd: null, remaining_usd: null } };"
        "out.html = await render(agent({ mine: false }));"
        "out.urls = calls.map((c) => c.url);"
    )
    html = out["html"]
    assert "Paid from Ada &lt;Owner&gt;'s budget" in html
    assert "Weather Co" in html and "$0.25" in html
    assert "data-sp-use-own" in html
    assert "Use my own budget instead" in html
    for banned in ("$null", "NaN", "$0.00", "undefined", "null"):
        assert banned not in html
    assert "data-sp-totals" not in html
    assert html.count("data-sp-purchase") == 2
    assert any("/wallet/my/purchases" in u and "agent=ag1" in u for u in out["urls"])


def test_spender_view_has_no_owner_only_controls():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada', mandate_id: null };"
        "mandates = [Object.assign({}, MAND, { spenders: [{ type: 'user', id: 'u2', name: 'Bob', added_by: 'u1', added_at: 'x' }] })];"
        "out.html = await render(agent({ mine: false }));"
        "out.calls = calls.map((c) => c.url);"
    )
    html = out["html"]
    for absent in (
        "Others who may spend from this budget",
        "data-sp-spender",
        "data-sp-share=",
        "Create agent token",
        "data-sp-edit-open",
        "data-sp-revoke",
        "Bob",
    ):
        assert absent not in html
    assert not [u for u in out["calls"] if "/api/sharing/groups" in u]


def test_shared_with_switched_from_shows_the_notice():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada', switched_from: { mandate_id: 'old', reason: 'expired' },"
        " notice: 'Your own budget lapsed, so Ada pays.' };"
        "out.html = await render(agent({ mine: false }));"
    )
    assert "data-sp-switched" in out["html"]
    assert "Your own budget lapsed, so Ada pays." in out["html"]


def test_use_my_own_budget_opens_the_create_form_and_can_go_back():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada' };"
        "const a = agent({ mine: false }); await render(a);"
        "fire('click', { 'data-sp-use-own': '' });"
        "out.form = window.AgentSpending.sectionHtml(a, 7, false);"
        "fire('click', { 'data-sp-use-shared': '' });"
        "out.back = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "data-sp-save" in out["form"]
    assert "Keep using Ada's budget" in out["form"]
    assert "data-sp-save" not in out["back"]
    assert "Paid from Ada" in out["back"]


def test_non_owner_with_their_own_budget_sees_their_card_and_no_sharing_controls():
    out = _go(
        "funding = { source: 'own', mandate_id: 'm1' }; mandates = [MAND];"
        "out.html = await render(agent({ mine: false }));"
    )
    html = out["html"]
    assert "data-sp-edit-open" in html and "data-sp-revoke" in html
    assert "Others who may spend from this budget" not in html
    assert "Paid from" not in html
    assert "data-sp-shared" not in html


def test_non_owner_with_no_budget_sees_the_refusal_guidance_and_the_create_form():
    out = _go("funding = { source: 'none' }; out.html = await render(agent({ mine: false }));")
    html = out["html"]
    assert "No budget pays for your runs of this agent yet." in html
    assert "ask the agent's owner to share theirs" in html
    assert "no_active_mandate" in html
    assert "data-sp-save" in html
    assert "Others who may spend from this budget" not in html


@pytest.mark.parametrize("mine", ["true", "false"])
def test_null_balances_never_render_as_money(mine):
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada', remaining_usd: null, outstanding_usd: null };"
        "mandates = [Object.assign({}, MAND, { remaining_usd: null, outstanding_usd: null })];"
        f"out.html = await render(agent({{ mine: {mine} }}));"
    )
    for banned in ("$null", "NaN", "$undefined", "$0.00"):
        assert banned not in out["html"]


def test_spender_history_omits_purchases_paid_from_their_own_budget():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada' };"
        "purchases = { purchases: ["
        "{ purchase_id: 'p1', payer: { id: 'u2' }, spent_by: { id: 'u2' }, merchant: { display_name: 'Old Own' }, amount_usd: '2', payment_state: 'settled' },"
        "{ purchase_id: 'p2', payer: { id: 'u1' }, spent_by: { id: 'u2' }, merchant: { display_name: 'Shared Buy' }, amount_usd: '1', payment_state: 'settled' }],"
        " totals: { settled_usd: '3', outstanding_usd: '0' } };"
        "out.html = await render(agent({ mine: false }));"
    )
    assert "Shared Buy" in out["html"]
    assert "Old Own" not in out["html"]
    assert "Paid so far" not in out["html"]


def test_conflict_without_spenders_reloads_instead_of_trusting_the_partial_mandate():
    out = _go(
        "mandates = [Object.assign({}, MAND, { spenders: [{ type: 'user', id: 'u2', name: 'Bob', email: null, added_by: 'u1', added_at: 'x' }] })];"
        "patch = () => ({ ok: false, status: 409, body: { detail: { code: 'mandate_revision_conflict', mandate: Object.assign({}, MAND, { revision: 9, spenders: undefined }) } } });"
        "const a = agent(); await render(a);"
        "fire('input', { 'data-sp-share': 'email' }, 'carol@example.com');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick(); await tick();"
        "patch = echo;"
        "fire('input', { 'data-sp-share': 'email' }, 'carol@example.com');"
        "fire('click', { 'data-sp-spender-add-user': '' }); await tick(); await tick();"
        "out.last = calls.filter((c) => c.method === 'PATCH').pop().body;"
        "out.reads = calls.filter((c) => c.method === 'GET' && c.url.indexOf('/wallet/mandates') > 0).length;"
    )
    assert out["reads"] == 2
    assert out["last"]["spenders"] == [{"type": "user", "id": "u2"}, {"type": "user", "id": "carol@example.com"}]


def test_revoking_own_budget_re_reads_funding_and_shows_the_shared_one():
    out = _go(
        "funding = { source: 'own', mandate_id: 'm1' }; mandates = [MAND];"
        "const a = agent({ mine: false }); await render(a);"
        "funding = { source: 'shared', payer_name: 'Ada' };"
        "reply = ((inner) => (url, init) => init.method === 'DELETE' ? { ok: true, status: 204, body: null } : inner(url, init))(reply);"
        "fire('click', { 'data-sp-revoke': 'm1' }); await tick(); await tick(); await tick(); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "data-sp-shared" in out["html"]
    assert "No budget" not in out["html"]


def test_shared_history_follows_the_cursor_past_pages_of_own_purchases():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada' };"
        "const own = { purchase_id: 'o', payer: { id: 'u2' }, spent_by: { id: 'u2' }, merchant: { display_name: 'Own' }, amount_usd: '1', payment_state: 'settled' };"
        "const shr = { purchase_id: 's', payer: { id: 'u1' }, spent_by: { id: 'u2' }, merchant: { display_name: 'Older Shared' }, amount_usd: '1', payment_state: 'settled' };"
        "reply = ((inner) => (url, init) => url.indexOf('/wallet/my/purchases') > 0"
        " ? (url.indexOf('cursor=c2') > 0"
        " ? { ok: true, status: 200, body: { purchases: [shr], next_cursor: null, last_page: true } }"
        " : { ok: true, status: 200, body: { purchases: [own], next_cursor: 'c2', last_page: false } })"
        " : inner(url, init))(reply);"
        "out.html = await render(agent({ mine: false }));"
    )
    assert "Older Shared" in out["html"]
    assert "Nothing bought yet" not in out["html"]


def test_a_failed_history_page_is_flagged_not_shown_as_empty():
    out = _go(
        "funding = { source: 'shared', payer_name: 'Ada' };"
        "const own = { purchase_id: 'o', payer: { id: 'u2' }, spent_by: { id: 'u2' }, merchant: { display_name: 'Own' }, amount_usd: '1', payment_state: 'settled' };"
        "reply = ((inner) => (url, init) => url.indexOf('/wallet/my/purchases') > 0"
        " ? (url.indexOf('cursor=c2') > 0"
        " ? { ok: false, status: 500, body: null }"
        " : { ok: true, status: 200, body: { purchases: [own], next_cursor: 'c2', last_page: false } })"
        " : inner(url, init))(reply);"
        "out.html = await render(agent({ mine: false }));"
    )
    assert "data-sp-incomplete" in out["html"]
    assert "Nothing bought yet" not in out["html"]
