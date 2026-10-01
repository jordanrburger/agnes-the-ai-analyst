from __future__ import annotations

from tests.test_artifacts_review_restart_retry import _run

_SETUP = """
stored = [{ id: 't1', body: 'Quote me', kind: 'passage', selector: { exact: 'x' }, status: 'open',
            version_number: 3, replies: [] }];
await settle();
const before = nodes['rv-thread-t1'];
"""

_REPORT = """
const after = nodes['rv-thread-t1'];
console.log(JSON.stringify({ rebuilt: after !== before, active: after.classList.contains('is-active') }));
"""


def test_finishing_a_text_selection_inside_a_comment_keeps_the_card_and_the_selection():
    result = _run(
        _SETUP
        + "window.getSelection = () => ({ isCollapsed: false, toString: () => 'Quote' });"
        + "before.fire('click');"
        + _REPORT
    )
    assert result == {"rebuilt": False, "active": False}


def test_a_plain_click_on_a_comment_still_makes_it_active():
    result = _run(
        _SETUP
        + "window.getSelection = () => ({ isCollapsed: true, toString: () => '' });"
        + "before.fire('click');"
        + _REPORT
    )
    assert result == {"rebuilt": True, "active": True}
