"""Searching inside a long Filter-menu category never resurrects a dead option.

A category past ten options grows a search field (`setupCatSearch` in
filter_toolbar.js). The Library also hides, per option, a value that would
return nothing under the current narrowing: search "budget" on the Marketplace
and the thirteen marketplaces with no match drop out of the menu, so none is a
click to an empty page. The two used to share the option's `hidden`, so typing
in the category's field and clearing it un-hid every dead end at once.

The engine really RUNS here — the shipped app/web/static/js/filter_toolbar.js,
node-executed over tests/fixtures/dom_shim.js, as tests/test_web_chats_filter_
clear.py does.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "app" / "web" / "static" / "js" / "filter_toolbar.js"
SHIM = ROOT / "tests" / "fixtures" / "dom_shim.js"

_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const { doc, win, dispatch } = require(process.env.SHIM);

function el(tag, attrs, kids) {
  const e = doc.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'text') e.textContent = v;
    else if (k === 'class') e.className = v;
    else e.setAttribute(k, v);
  }
  (kids || []).forEach(k => e.appendChild(k));
  return e;
}
const NAMES = ['Customer Care', 'Data Platform', 'Engineering', 'Finance', 'Legal', 'Marketing',
               'Merchandising', 'Partnerships', 'People Ops', 'Sales', 'Security', 'Supply Chain'];
const key = n => n.toLowerCase().replace(/ /g, '-');
const opts = NAMES.map(n => el('label', { class: 'fbar-menu__opt' }, [
  el('input', { type: 'checkbox', 'data-facet': 'marketplace', value: key(n) }),
  el('span', { class: 'fbar-menu__opt-text', text: n }),
  el('span', { class: 'fbar-menu__opt-n', text: '1' }),
]));
const pop = el('div', { class: 'fbar-cat__pop' }, opts);
const cat = el('div', { class: 'fbar-cat', 'data-cat': 'marketplace' }, [
  el('button', { class: 'fbar-cat__btn' }, [el('span', { class: 'fbar-cat__label', text: 'Marketplace' })]),
  pop,
]);
const menu = el('div', { id: 'f-menu', class: 'fbar-menu fbar-menu--cats', role: 'menu' }, [cat]);
menu.hidden = true;
const list = el('div', { id: 'f-list' }, NAMES.map(n =>
  el('div', { class: 'f-row', 'data-item-id': key(n), 'data-marketplace': key(n), 'data-search': n.toLowerCase() })));
const filterBtn = el('button', { id: 'f-btn' });
doc.appendChild(el('body', {}, [filterBtn, menu, list]));

const ctx = vm.createContext(Object.assign(win, { window: win, document: doc, console, setTimeout, clearTimeout }));
vm.runInContext(fs.readFileSync(process.env.ENGINE, 'utf8'), ctx);
ctx.FilterToolbar.init({
  rows: '#f-list .f-row',
  facets: [{ key: 'marketplace', attr: 'data-marketplace', label: 'Marketplace' }],
  filterBtn: '#f-btn', menu: '#f-menu',
});

const field = pop.querySelector('.fbar-cat__searchinput');
const none = pop.querySelector('.fbar-cat__none');
const shown = () => opts.filter(o => !o.hidden && !o.classList.contains('fbar-menu__opt--miss'))
  .map(o => o.querySelector('.fbar-menu__opt-text').textContent);
const type = q => { field.value = q; dispatch(field, 'input'); };

const out = { has_field: !!field };
// The PAGE withdraws every option but Finance (the Library's per-option counts
// do this when the list is narrowed to "budget").
opts.forEach(o => { o.hidden = o.querySelector('.fbar-menu__opt-text').textContent !== 'Finance'; });
out.page_narrowed = shown();
type('a');   out.typed_a = shown();       out.typed_a_none = none.hidden;
type('');    out.cleared = shown();
type('zzz'); out.typed_miss = shown();    out.typed_miss_none = none.hidden;
type('leg'); out.typed_dead = shown();    out.typed_dead_none = none.hidden;
type('');
// The page restores everything (search cleared): the field's own misses must
// not linger either.
opts.forEach(o => { o.hidden = false; });
type('sup'); out.all_live_sup = shown();
type('');    out.all_live_cleared = shown().length;
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def run():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    proc = subprocess.run(
        [node, "-e", _HARNESS],
        env={"ENGINE": str(ENGINE), "SHIM": str(SHIM), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_long_category_grows_a_search_field(run):
    assert run["has_field"] is True


def test_clearing_the_field_keeps_the_pages_dead_ends_hidden(run):
    assert run["page_narrowed"] == ["Finance"]
    # Typing matches only among what the page still offers …
    assert run["typed_a"] == ["Finance"]
    assert run["typed_a_none"] is True
    # … and clearing it hands back exactly that, not all twelve.
    assert run["cleared"] == ["Finance"]


def test_no_matches_counts_only_what_the_page_still_offers(run):
    assert run["typed_miss"] == []
    assert run["typed_miss_none"] is False
    # "Legal" is a name in the list but withdrawn by the page — searching it is
    # still "No matches", never an empty-looking popover with no message.
    assert run["typed_dead"] == []
    assert run["typed_dead_none"] is False


def test_the_fields_own_narrowing_still_works(run):
    assert run["all_live_sup"] == ["Supply Chain"]
    assert run["all_live_cleared"] == 12
