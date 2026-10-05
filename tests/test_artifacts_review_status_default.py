from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_artifacts_review_restart_retry import _HARNESS, REVIEW_JS

_KEY = "agnes.review.status-filter"
_ORDER_KEY = "agnes.review.thread-order"


def _thread(tid: str, status: str, kind: str = "passage", **extra) -> dict:
    return {
        "id": tid,
        "kind": kind,
        "selector": {"exact": tid} if kind == "passage" else {},
        "body": tid,
        "status": status,
        "version_number": 3,
        "author_name": "Alice",
        "author_key": "aaaa",
        "mine": False,
        "replies": [],
        **extra,
    }


_MIXED = [
    _thread("t1", "open"),
    _thread("t2", "addressed", addressed_in_version=3, replies=[{"id": "r2", "body": "done", "mine": False}]),
    _thread("t3", "dismissed"),
    _thread("t4", "open", kind="document"),
]

_RESOLVED = [
    _thread("t1", "addressed", addressed_in_version=2),
    _thread("t2", "dismissed"),
]

_PRELUDE = (
    f"const KEY = '{_KEY}';\nconst ORDER_KEY = '{_ORDER_KEY}';"
    + """
const anchorMsgs = [];
frame.contentWindow = { postMessage(m) { if (m && m.type === 'pub-anchors') anchorMsgs.push(m.anchors.map((a) => a.tid)); } };
const saved = {};
let storageBroken = false;
Object.defineProperty(global, 'localStorage', { configurable: true, value: {
  getItem(k) { if (storageBroken) throw new Error('denied'); return Object.prototype.hasOwnProperty.call(saved, k) ? saved[k] : null; },
  setItem(k, v) { if (storageBroken) throw new Error('denied'); saved[k] = String(v); },
} });
const visible = () => nodes['rv-threads'].children.map((c) => c.id);
const lastAnchors = () => anchorMsgs[anchorMsgs.length - 1];
const pickStatus = (value) => { nodes['rv-status-filter'].value = value; nodes['rv-status-filter'].fire('change'); };
const pickOrder = (value) => { nodes['rv-sort'].value = value; nodes['rv-sort'].fire('change'); };
"""
)


def _run(threads: list, body: str, setup: str = "") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + _PRELUDE
        + setup
        + f"\nstored = {json.dumps(threads)};\n"
        + REVIEW_JS.read_text()
        + "\n(async () => {\nawait settle();\n"
        + body
        + "\n})();\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_new_reader_sees_every_status():
    result = _run(_MIXED, "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value, marked: nodes['rv-filter-btn'].classList.contains('is-on') }));")
    assert result == {
        "visible": ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"],
        "select": "all",
        "marked": False,
    }


def test_open_hides_addressed_and_dismissed_threads():
    result = _run(
        _MIXED,
        """
        console.log(JSON.stringify({ visible: visible(), anchors: lastAnchors(),
          select: nodes['rv-status-filter'].value, count: nodes['rv-count'].textContent,
          bar: nodes['rv-mcount'].textContent, clearHidden: nodes['rv-clear-filters'].hidden,
          nomatchHidden: nodes['rv-nomatch'].hidden }));
        """,
        setup=f"saved['{_KEY}'] = 'open';",
    )
    assert result["visible"] == ["rv-thread-t4", "rv-thread-t1"]
    assert result["anchors"] == ["t1"]
    assert result["select"] == "open"
    assert result["count"] == "2 of 4 threads"
    assert result["bar"] == "2 of 4 threads"
    assert result["clearHidden"] is False
    assert result["nomatchHidden"] is True


def test_a_page_of_only_resolved_threads_says_how_many_are_hidden_and_clear_shows_them():
    result = _run(
        _RESOLVED,
        """
        const before = { visible: visible(), nomatchHidden: nodes['rv-nomatch'].hidden,
          nomatch: nodes['rv-nomatch'].textContent, emptyHidden: nodes['rv-empty'].hidden,
          filtersHidden: nodes['rv-filters'].hidden };
        nodes['rv-clear-filters'].fire('click');
        console.log(JSON.stringify({ before, after: visible(), anchors: lastAnchors(),
          select: nodes['rv-status-filter'].value, count: nodes['rv-count'].textContent }));
        """,
        setup=f"saved['{_KEY}'] = 'open';",
    )
    assert result["before"] == {
        "visible": [],
        "nomatchHidden": False,
        "nomatch": "No open threads. 2 addressed or dismissed are hidden.",
        "emptyHidden": True,
        "filtersHidden": False,
    }
    assert result["after"] == ["rv-thread-t2", "rv-thread-t1"]
    assert result["anchors"] == ["t1", "t2"]
    assert result["select"] == "all"
    assert result["count"] == "2 threads"


def test_one_hidden_thread_reads_in_the_singular():
    result = _run(
        _RESOLVED[:1],
        "console.log(JSON.stringify({ nomatch: nodes['rv-nomatch'].textContent }));",
        setup=f"saved['{_KEY}'] = 'open';",
    )
    assert result["nomatch"] == "No open threads. 1 addressed or dismissed is hidden."


def test_another_status_with_no_match_keeps_the_generic_message():
    result = _run(
        [_thread("t1", "addressed", addressed_in_version=2)],
        """
        pickStatus('dismissed');
        console.log(JSON.stringify({ nomatch: nodes['rv-nomatch'].textContent }));
        """,
    )
    assert result["nomatch"] == "No threads match these filters."


def test_the_chosen_status_is_remembered_and_read_back_on_the_next_visit():
    chosen = _run(
        _MIXED,
        """
        pickStatus('all');
        const all = saved[KEY];
        pickStatus('addressed');
        const addressed = saved[KEY];
        nodes['rv-clear-filters'].fire('click');
        console.log(JSON.stringify({ all, addressed, cleared: saved[KEY] }));
        """,
    )
    assert chosen == {"all": "all", "addressed": "addressed", "cleared": "all"}

    returning = _run(
        _MIXED,
        """
        console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value,
          count: nodes['rv-count'].textContent, clearHidden: nodes['rv-clear-filters'].hidden }));
        """,
        setup=f"saved['{_KEY}'] = 'all';",
    )
    assert returning["visible"] == ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"]
    assert returning["select"] == "all"
    assert returning["count"] == "4 threads"
    assert returning["clearHidden"] is True


def test_picking_a_status_still_filters_when_storage_refuses_the_write():
    result = _run(
        _MIXED,
        """
        pickStatus('dismissed');
        console.log(JSON.stringify({ visible: visible() }));
        """,
        setup="storageBroken = true;",
    )
    assert result["visible"] == ["rv-thread-t3"]


def test_an_unknown_stored_choice_opens_on_all():
    result = _run(
        _MIXED,
        "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value }));",
        setup=f"saved['{_KEY}'] = 'everything';",
    )
    assert result == {"visible": ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"], "select": "all"}


def test_unreadable_storage_opens_on_all():
    result = _run(
        _MIXED,
        "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value }));",
        setup="storageBroken = true;",
    )
    assert result == {"visible": ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"], "select": "all"}


@pytest.mark.parametrize("fragment", ["#rv-thread-t2", "#rv-reply-r2"])
def test_a_link_to_a_hidden_thread_shows_it_without_changing_the_remembered_choice(fragment):
    result = _run(
        _MIXED,
        """
        console.log(JSON.stringify({ visible: visible(), anchors: lastAnchors(),
          select: nodes['rv-status-filter'].value, remembered: saved[KEY] === undefined ? null : saved[KEY] }));
        """,
        setup=f"location.hash = '{fragment}';",
    )
    assert "rv-thread-t2" in result["visible"]
    assert result["anchors"] == ["t1", "t2", "t3"]
    assert result["select"] == "all"
    assert result["remembered"] is None


def test_a_link_to_an_open_thread_leaves_the_resolved_ones_hidden():
    result = _run(
        _MIXED,
        "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value }));",
        setup=f"saved['{_KEY}'] = 'open'; location.hash = '#rv-thread-t1';",
    )
    assert result == {"visible": ["rv-thread-t4", "rv-thread-t1"], "select": "open"}


def test_a_page_with_only_open_threads_does_not_look_filtered():
    result = _run(
        [_thread("t1", "open"), _thread("t2", "open")],
        """
        console.log(JSON.stringify({ count: nodes['rv-count'].textContent, bar: nodes['rv-mcount'].textContent,
          clearHidden: nodes['rv-clear-filters'].hidden, filtersHidden: nodes['rv-filters'].hidden }));
        """,
    )
    assert result == {"count": "2 threads", "bar": "2 threads", "clearHidden": True, "filtersHidden": False}


def test_a_page_without_comments_shows_no_filter_bar():
    result = _run(
        [],
        """
        console.log(JSON.stringify({ filtersHidden: nodes['rv-filters'].hidden, emptyHidden: nodes['rv-empty'].hidden,
          nomatchHidden: nodes['rv-nomatch'].hidden, clearHidden: nodes['rv-clear-filters'].hidden,
          bar: nodes['rv-mcount'].textContent }));
        """,
    )
    assert result == {
        "filtersHidden": True,
        "emptyHidden": False,
        "nomatchHidden": True,
        "clearHidden": True,
        "bar": "No comments yet",
    }


def test_threads_list_newest_first_until_the_reader_asks_for_oldest_first():
    result = _run(
        _MIXED,
        """
        pickStatus('all');
        const newest = { visible: visible(), select: nodes['rv-sort'].value };
        pickOrder('oldest');
        const oldest = { visible: visible(), select: nodes['rv-sort'].value, remembered: saved[ORDER_KEY] };
        nodes['rv-clear-filters'].fire('click');
        pickStatus('open');
        console.log(JSON.stringify({ newest, oldest, filtered: visible(), afterClear: nodes['rv-sort'].value }));
        """,
    )
    assert result["newest"] == {
        "visible": ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"],
        "select": "newest",
    }
    assert result["oldest"] == {
        "visible": ["rv-thread-t1", "rv-thread-t2", "rv-thread-t3", "rv-thread-t4"],
        "select": "oldest",
        "remembered": "oldest",
    }
    assert result["filtered"] == ["rv-thread-t1", "rv-thread-t4"]
    assert result["afterClear"] == "oldest"


def test_the_chosen_order_is_read_back_on_the_next_visit_and_an_unknown_one_is_ignored():
    body = "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-sort'].value }));"
    returning = _run(_MIXED, body, setup=f"saved['{_ORDER_KEY}'] = 'oldest'; saved['{_KEY}'] = 'open';")
    assert returning == {"visible": ["rv-thread-t1", "rv-thread-t4"], "select": "oldest"}
    unknown = _run(_MIXED, body, setup=f"saved['{_ORDER_KEY}'] = 'sideways'; saved['{_KEY}'] = 'open';")
    assert unknown == {"visible": ["rv-thread-t4", "rv-thread-t1"], "select": "newest"}


@pytest.mark.parametrize(("order", "scrolled"), [("oldest", ["rv-thread-t1"]), ("newest", [])])
def test_a_comment_posted_under_oldest_first_is_scrolled_into_view(order, scrolled):
    result = _run(
        [_thread("t0", "open")],
        """
        const seen = [];
        El.prototype.scrollIntoView = function () { seen.push(this.id); };
        nodes['rv-doc-comment'].value = 'a new note';
        nodes['rv-doc-post'].fire('click');
        await settle();
        console.log(JSON.stringify({ visible: visible(), seen }));
        """,
        setup=f"saved['{_ORDER_KEY}'] = '{order}';",
    )
    expected = ["rv-thread-t0", "rv-thread-t1"] if order == "oldest" else ["rv-thread-t1", "rv-thread-t0"]
    assert result == {"visible": expected, "seen": scrolled}


@pytest.mark.parametrize("kind", ["passage", "document"])
def test_a_comment_posted_while_its_status_is_filtered_out_is_shown(kind):
    post = (
        "selectPassage('t0'); nodes['rv-comment'].value = 'raise it'; nodes['rv-post'].fire('click');"
        if kind == "passage"
        else "nodes['rv-doc-comment'].value = 'raise it'; nodes['rv-doc-post'].fire('click');"
    )
    result = _run(
        [_thread("t0", "addressed", addressed_in_version=3)],
        "await settle();\n"
        + post
        + """
        await settle();
        console.log(JSON.stringify({ visible: visible(), status: nodes['rv-status-filter'].value, kept: saved[KEY] }));
        """,
        setup=f"saved['{_KEY}'] = 'addressed';",
    )
    assert "rv-thread-t1" in result["visible"]
    assert result["status"] == "all"
    assert result["kept"] == "addressed"


@pytest.mark.parametrize("created", ["{\"id\": \"t1\"}", "{}"])
def test_the_posted_thread_is_shown_even_when_someone_else_posts_before_the_refresh(created):
    result = _run(
        [_thread("t0", "addressed", addressed_in_version=3)],
        f"replies = [{{ status: 201, text: '{created}' }}];\n"
        + """
        const base = global.fetch;
        global.fetch = (url, init) => {
          const r = base(url, init);
          if (init && init.method === 'POST') stored.push(Object.assign({}, stored[0], { id: 'tX', body: 'other' }));
          return r;
        };
        await settle();
        nodes['rv-doc-comment'].value = 'raise it';
        nodes['rv-doc-post'].fire('click');
        await settle();
        console.log(JSON.stringify({ visible: visible(), status: nodes['rv-status-filter'].value }));
        """,
        setup=f"saved['{_KEY}'] = 'addressed';",
    )
    assert "rv-thread-t1" in result["visible"]
    assert result["status"] == "all"


def test_a_chosen_status_is_named_beside_the_filter_button_and_can_be_cleared_there():
    result = _run(
        _MIXED,
        """
        const chips = () => nodes['rv-chips'].children.map((c) => c.children[0].textContent);
        const before = chips();
        nodes['rv-chips'].children[0].children[1].fire('click');
        console.log(JSON.stringify({ before, after: chips(), select: nodes['rv-status-filter'].value,
          kept: saved[KEY], visible: visible().length }));
        """,
        setup=f"saved['{_KEY}'] = 'addressed';",
    )
    assert result == {"before": ["Status: Addressed"], "after": [], "select": "all", "kept": "all", "visible": 4}


def test_all_statuses_shows_no_status_chip():
    result = _run(_MIXED, "console.log(JSON.stringify({ chips: nodes['rv-chips'].children.length }));")
    assert result == {"chips": 0}


def test_status_and_order_sit_in_a_menu_that_is_closed_until_asked_for():
    from app.artifacts.pages import review_page

    page = review_page("shrA", "Doc", version=3, comments_open=True, signed_in=True)
    button = page.index('id="rv-filter-btn"')
    menu = page.index('id="rv-filter-pop"')
    menu_tag = page[page.rindex("<", 0, menu) : page.index(">", menu)]
    assert " hidden" in menu_tag
    assert 'aria-controls="rv-filter-pop"' in page[button : page.index(">", button)]
    assert 'aria-expanded="false"' in page[button : page.index(">", button)]
    for control in ('id="rv-status-filter"', 'id="rv-sort"', 'id="rv-people-search"', 'id="rv-clear-filters"'):
        assert page.index(control) > menu
    assert 'id="rv-people-btn"' not in page
    assert page.count("<button") == page.count("</button>")


def test_the_filter_button_opens_the_menu_and_escape_or_a_click_elsewhere_closes_it():
    result = _run(
        _MIXED,
        """
        const state = () => [nodes['rv-filter-pop'].hidden, nodes['rv-filter-btn'].getAttribute('aria-expanded')];
        let focused = null;
        nodes['rv-filter-btn'].focus = () => { focused = 'button'; };
        nodes['rv-filter-btn'].fire('click');
        const opened = state();
        pickStatus('all');
        const afterPick = state();
        nodes['rv-fmenu'].fire('keydown', { key: 'Escape' });
        const afterEsc = state().concat([focused]);
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-filter-btn'].fire('click');
        const toggled = state();
        nodes['rv-filter-btn'].fire('click');
        document.listeners.click.forEach((f) => f({ target: new El('div') }));
        console.log(JSON.stringify({ opened, afterPick, afterEsc, toggled, afterOutside: state() }));
        """,
    )
    assert result["opened"] == [False, "true"]
    assert result["afterPick"] == [False, "true"]
    assert result["afterEsc"] == [True, "false", "button"]
    assert result["toggled"] == [True, "false"]
    assert result["afterOutside"] == [True, "false"]


def test_a_click_inside_the_menu_keeps_it_open():
    result = _run(
        _MIXED,
        """
        nodes['rv-filter-btn'].fire('click');
        const inside = nodes['rv-fmenu'].fire('click');
        document.listeners.click.forEach((f) => f(inside));
        console.log(JSON.stringify({ hidden: nodes['rv-filter-pop'].hidden }));
        """,
    )
    assert result["hidden"] is False


def test_the_filter_button_is_marked_while_threads_are_hidden():
    result = _run(
        _MIXED,
        """
        const marked = () => nodes['rv-filter-btn'].classList.contains('is-on');
        const hiding = marked();
        pickStatus('all');
        console.log(JSON.stringify({ hiding, showingAll: marked() }));
        """,
        setup=f"saved['{_KEY}'] = 'open';",
    )
    assert result == {"hiding": True, "showingAll": False}


def test_the_menu_closes_on_a_click_whose_propagation_a_field_stops():
    result = _run(
        [_thread("t1", "open"), _thread("t2", "open", author_name="Bob", author_key="bbbb")],
        """
        nodes['rv-fmenu'].appendChild(nodes['rv-people-search']);
        nodes['rv-filter-btn'].fire('click');
        const before = nodes['rv-filter-pop'].hidden;
        captured.forEach((f) => f({ target: nodes['rv-people-search'] }));
        const afterInside = nodes['rv-filter-pop'].hidden;
        captured.forEach((f) => f({ target: new El('textarea') }));
        console.log(JSON.stringify({ captured: captured.length, before, afterInside,
          afterOutside: nodes['rv-filter-pop'].hidden }));
        """,
        setup="""
        const captured = [];
        const plainListen = document.addEventListener;
        document.addEventListener = function (name, handler, capture) {
          if (name === 'click' && capture === true) captured.push(handler);
          return plainListen.call(this, name, handler);
        };
        """,
    )
    assert result == {"captured": 1, "before": False, "afterInside": False, "afterOutside": True}


def test_the_people_list_unfolds_only_once_the_people_field_is_entered():
    result = _run(
        [_thread("t1", "open"), _thread("t2", "open", author_name="Bob", author_key="bbbb")],
        """
        const list = () => (nodes['rv-people-list']
          ? { hidden: nodes['rv-people-list'].hidden, rows: nodes['rv-people-list'].children.length }
          : { hidden: true, rows: 0 });
        const closed = { section: nodes['rv-people'].hidden, list: list() };
        nodes['rv-filter-btn'].fire('click');
        const menuOpen = list();
        nodes['rv-people-search'].fire('focus');
        const entered = list();
        nodes['rv-people-list'].children[1].find((n) => n.tagName === 'INPUT').fire('change');
        const picked = { list: list(), visible: visible() };
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-filter-btn'].fire('click');
        console.log(JSON.stringify({ closed, menuOpen, entered, picked, reopened: list() }));
        """,
    )
    assert result["closed"] == {"section": False, "list": {"hidden": True, "rows": 0}}
    assert result["menuOpen"] == {"hidden": True, "rows": 0}
    assert result["entered"] == {"hidden": False, "rows": 2}
    assert result["picked"] == {"list": {"hidden": False, "rows": 2}, "visible": ["rv-thread-t2"]}
    assert result["reopened"]["hidden"] is True


def test_typing_in_the_people_field_unfolds_the_list_too():
    result = _run(
        [_thread("t1", "open"), _thread("t2", "open", author_name="Bob", author_key="bbbb")],
        """
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].value = 'bo';
        nodes['rv-people-search'].fire('input');
        console.log(JSON.stringify({ hidden: nodes['rv-people-list'].hidden,
          rows: nodes['rv-people-list'].children.length }));
        """,
    )
    assert result == {"hidden": False, "rows": 1}


_DROPDOWN_SETUP = """
const captured = [];
const plainListen = document.addEventListener;
document.addEventListener = function (name, handler, capture) {
  if (name === 'click' && capture === true) captured.push(handler);
  return plainListen.call(this, name, handler);
};
const wire = () => {
  const field = document.getElementById('rv-people-field');
  ['rv-people-search', 'rv-people-list'].forEach((id) => field.appendChild(document.getElementById(id)));
  ['rv-status-filter', 'rv-people-field'].forEach((id) => nodes['rv-fmenu'].appendChild(document.getElementById(id)));
};
const clickAt = (target) => captured.forEach((f) => f({ target }));
const shown = () => [nodes['rv-filter-pop'].hidden, nodes['rv-people-list'].hidden];
"""


def test_the_people_list_is_a_dropdown_that_closes_when_the_reader_moves_elsewhere_in_the_menu():
    result = _run(
        [_thread("t1", "open"), _thread("t2", "open", author_name="Bob", author_key="bbbb")],
        """
        wire();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        const entered = shown();
        clickAt(nodes['rv-people-list'].children[0]);
        const afterClickInList = shown();
        clickAt(nodes['rv-status-filter']);
        const afterClickOnStatus = shown();
        nodes['rv-people-search'].fire('click');
        const afterClickBackInField = shown();
        nodes['rv-fmenu'].fire('focusin', { target: nodes['rv-status-filter'] });
        const afterFocusMovedToStatus = shown();
        nodes['rv-people-search'].fire('focus');
        nodes['rv-fmenu'].fire('focusin', { target: nodes['rv-people-list'].children[0] });
        const afterFocusInsideList = shown();
        clickAt(new El('textarea'));
        console.log(JSON.stringify({ entered, afterClickInList, afterClickOnStatus, afterClickBackInField,
          afterFocusMovedToStatus, afterFocusInsideList, afterClickOutside: shown() }));
        """,
        setup=_DROPDOWN_SETUP,
    )
    assert result == {
        "entered": [False, False],
        "afterClickInList": [False, False],
        "afterClickOnStatus": [False, True],
        "afterClickBackInField": [False, False],
        "afterFocusMovedToStatus": [False, True],
        "afterFocusInsideList": [False, False],
        "afterClickOutside": [True, True],
    }


def test_the_people_list_hangs_under_its_field_in_the_markup():
    from app.artifacts.pages import review_page

    page = review_page("shrA", "Doc", version=3, comments_open=True, signed_in=True)
    field = page.index('id="rv-people-field"')
    end = page.index("</div>", field)
    assert field < page.index('id="rv-people-search"') < page.index('id="rv-people-list"') < end
    assert 'for="rv-people-search"' in page[:field]
