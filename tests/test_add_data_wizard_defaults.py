"""#2572 — what the "Add data source" wizard does before the admin decides.

Reported by a customer: connecting a Keboola project and clicking through
the wizard put every selected table on the server AND bundled all of them
into one shared package called "New package". Three defaults did that, none
of which anyone had chosen:

1. step 2 registered every Keboola row as ``materialized``;
2. step 3 opened with all the tables already in one package;
3. that package needed no name to be created.

**This file covers 2 and 3.** Item 1 — starting step 2 on ``remote`` (live)
— is held back: a Keboola ``remote`` row attributed to a named connection,
which is the only kind the wizard registers, never becomes queryable.
``_create_remote_attach_table`` hard-codes the one ``kbc`` alias to the
instance-wide ``KEBOOLA_STORAGE_TOKEN``, and the finish-time sync trigger
selects ``list_local()``, which excludes ``remote``. So the picker's default
is pinned here as unchanged, deliberately, until that is wired.

These tests run the shipped wizard functions under node (see
``tests/helpers/data_sources_page_js.py``) and assert on what they return and
POST — not on strings in the source, which is what let the old defaults look
intentional for so long.
"""

from __future__ import annotations

import json

import pytest

from tests.helpers.data_sources_page_js import run_js

TABLES = '[{id:"orders",name:"orders",bucket:"in.c-sales"},{id:"users",name:"users",bucket:"in.c-crm"}]'


class TestStepThreeStartsWithNothingBundled:
    def test_the_board_opens_with_every_table_unpackaged(self):
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            OUT = {{ trays: _wizardBoard.trays.length, out: _wizardBoard.out.map((t) => t.id) }};
            """
        )
        assert got == {"trays": 0, "out": ["orders", "users"]}

    def test_nothing_is_created_when_the_admin_bundles_nothing(self):
        """Finishing straight through must write no package at all — the
        tables are registered and wait in the unpackaged tray."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            await _createPackagesAndContinue();
            OUT = {{ cta: __el("ds-wizard-bundle-btn").textContent,
                     posts: __calls.fetch.map((f) => f.url), step: __calls.steps }};
            """
        )
        assert got["posts"] == []
        assert got["cta"] == "Continue (no packages)"
        assert got["step"] == [4]


class TestAPackageIsNamedOrItIsNotCreated:
    def test_a_new_tray_starts_with_no_name(self):
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            OUT = {{ name: _wizardBoard.trays[0].name, focused: __calls.focused }};
            """
        )
        assert got["name"] == ""
        # …and the cursor is in the field that is now blocking Finish.
        assert got["focused"] == ["trayname:t1"]

    def test_an_unnamed_tray_is_still_a_readable_move_target(self):
        """Found in the browser: a tray with no name rendered a BLANK button
        in the move bar, between the named packages and "Leave out". The
        stand-in is a label only — the tray's `name` stays empty, so Finish
        still refuses it."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            __checked = ["users"];
            _updateMovebar();
            OUT = {{ bar: __el("ds-movebar-targets").innerHTML,
                     name: _wizardBoard.trays[0].name }};
            """
        )
        assert "<i>Unnamed package</i>" in got["bar"]
        assert got["name"] == ""

    def test_the_cta_refuses_and_says_which_thing_is_missing(self):
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders", "users"];
            _moveSelected("__new");
            const one = {{ text: __el("ds-wizard-bundle-btn").textContent,
                          disabled: __el("ds-wizard-bundle-btn").disabled }};
            __checked = ["users"];
            _moveSelected("__new");
            OUT = {{ one, two: {{ text: __el("ds-wizard-bundle-btn").textContent,
                                disabled: __el("ds-wizard-bundle-btn").disabled }} }};
            """
        )
        assert got["one"] == {"text": "Name the package to continue", "disabled": True}
        assert got["two"] == {"text": "Name all 2 packages to continue", "disabled": True}

    def test_creating_an_unnamed_package_is_refused_at_the_writing_end_too(self):
        """The disabled button is not the guard — the function that POSTs is.
        Nothing may reach `/api/admin/data-packages` without a name."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            await _createPackagesAndContinue();
            OUT = {{ error: __el("ds-bundle-error").textContent,
                     shown: __el("ds-bundle-error").style.display,
                     posts: __calls.fetch, steps: __calls.steps,
                     focused: __calls.focused }};
            """
        )
        assert got["posts"] == []
        assert got["steps"] == []
        assert got["error"] == "Name the package before creating it."
        assert got["shown"] == "block"
        # Focused twice: once by the move, once by the refusal.
        assert got["focused"][-1] == "trayname:t1"

    def test_a_name_of_only_whitespace_is_no_name(self):
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            _wizardBoard.trays[0].name = "   ";
            _updateBundleCta();
            await _createPackagesAndContinue();
            OUT = {{ disabled: __el("ds-wizard-bundle-btn").disabled, posts: __calls.fetch.length }};
            """
        )
        assert got == {"disabled": True, "posts": 0}

    def test_a_named_package_is_created_with_the_name_the_admin_typed(self):
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            _wizardBoard.trays[0].name = "Sales core";
            _updateBundleCta();
            const cta = __el("ds-wizard-bundle-btn").textContent;
            await _createPackagesAndContinue();
            OUT = {{ cta, posts: __calls.fetch.map((f) => ({{ url: f.url, body: f.body }})),
                     steps: __calls.steps, error: __el("ds-bundle-error").textContent }};
            """
        )
        assert got["cta"] == "Create 1 package & continue"
        assert json.loads(got["posts"][0]["body"]) == {"name": "Sales core", "slug": "sales-core"}
        assert got["posts"][1]["url"] == "/api/admin/data-packages/pkg1/tables"
        assert got["steps"] == [4]
        assert got["error"] == ""

    def test_no_package_is_ever_posted_under_the_placeholder_name(self):
        """The literal defect: "New package" as a real package name. The
        board can no longer produce one by any route it offers."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");         // move bar
            _wizardBoard.trays.push({{ id: "t9", name: "", tables: [] }});  // ＋ New package button
            _seedBoard("bucket");            // and both seeds
            const seeded = _wizardBoard.trays.map((t) => t.name);
            _seedBoard("one");
            OUT = {{ seeded, one: _wizardBoard.trays.map((t) => t.name) }};
            """
        )
        assert "New package" not in got["seeded"]
        # No connection in `_connections` here, so "one" has nothing to
        # suggest — and suggests nothing rather than a placeholder.
        assert got["one"] == [""]

    def test_renaming_a_tray_mid_creation_cannot_create_it_twice(self):
        """Regression (Devin on #2621): the create button's `disabled` stopped
        being a lock the moment `_updateBundleCta` started writing it, because
        the rename handler calls that on every keystroke. Typing while the
        POSTs are in flight re-enabled the button, and a second click re-entered
        the loop over the same trays — `committed` is only stamped once a
        response lands — creating the package twice, the second time under the
        409 suffix slug."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            _wizardBoard.trays[0].name = "Sales";
            _updateBundleCta();
            // A create that has not answered yet, and a rename landing during
            // it. Only the package POST is held open — the table-attach calls
            // that follow it must still resolve, or `first` never settles.
            const releases = [];
            const ok = {{ ok: true, status: 200, json: async () => ({{ id: "pkg1" }}) }};
            __fetchImpl = (url) => (url === "/api/admin/data-packages"
              ? new Promise((r) => releases.push(() => r(ok)))
              : Promise.resolve(ok));
            const nCreates = () => __calls.fetch.filter((f) => f.url === "/api/admin/data-packages").length;
            const first = _createPackagesAndContinue();
            _wizardBoard.trays[0].name = "Sales core";
            _updateBundleCta();                       // what the input handler does
            const midFlight = __el("ds-wizard-bundle-btn").disabled;
            const second = _createPackagesAndContinue();   // the second click
            // Counted BEFORE releasing: a second click that got through has
            // already issued its own POST by now. Reading it here keeps the
            // unguarded failure an assertion rather than a hung promise.
            const creates = nCreates();
            releases.forEach((r) => r());
            await first; await second;
            OUT = {{ midFlight, creates, after: __el("ds-wizard-bundle-btn").disabled }};
            """
        )
        assert got["midFlight"] is True, "the button must stay shut while a create is in flight"
        assert got["creates"] == 1, "a second click created the package again"
        assert got["after"] is False

    @pytest.mark.parametrize("failing_status", [400, 500])
    def test_a_failed_creation_leaves_the_admin_on_the_board(self, failing_status):
        """Unchanged behaviour, re-pinned because the CTA now owns the
        button's disabled state: a refused POST must not strand the admin on
        a dead button."""
        got = run_js(
            f"""
            _wizardTables = {TABLES};
            _seedBoard("none");
            __checked = ["orders"];
            _moveSelected("__new");
            _wizardBoard.trays[0].name = "Sales";
            __fetchImpl = async () => ({{ ok: false, status: {failing_status},
                                         json: async () => ({{ detail: "nope" }}) }});
            await _createPackagesAndContinue();
            OUT = {{ disabled: __el("ds-wizard-bundle-btn").disabled, steps: __calls.steps,
                     toasts: __calls.toasts.map((t) => t.ok) }};
            """
        )
        assert got["disabled"] is False
        assert got["steps"] == []
        assert got["toasts"] == [False]
