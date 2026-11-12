"""Static-source guards for the newcomer coach-mark tour (`TOURS.welcome`).

The tour engine is pure client-side (no headless browser in CI), so these
assert the source contract the way test_tour_journey_flags.py and
test_design_system_contract.py do.

What this protects:

1. **The step order is the newcomer's own path.** A first-timer lands on an
   empty /chat, so the tour opens on the composer — asking is the product —
   then Library, what "in stack" means, adding your own, sharing it. The
   previous tour walked /stack → /catalog, neither of which is a rail
   destination any more (#1088).
2. **Every anchor exists on the page the step names.** A coach-mark whose
   selector resolves to nothing is silently skipped, so a renamed id degrades
   into a step nobody ever sees rather than a visible break. Each selector is
   checked against the template that has to carry it.
3. **The unattended launch stays gated.** It fires once, for someone who has
   never touched any journey step, on a fresh chat — and gets out of the way
   the moment they actually ask something.
"""

from pathlib import Path

import pytest

TOUR_JS = Path("app/web/static/js/tour.js")
ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
RAIL_HTML = Path("app/web/templates/_app_rail.html")
BASE_DS_HTML = Path("app/web/templates/base_ds.html")


def _js() -> str:
    return TOUR_JS.read_text(encoding="utf-8")


def _onboarding() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


def _welcome_block() -> str:
    """The `welcome:` array literal out of TOURS, comments and all."""
    js = _js()
    body = js.split("  welcome: [", 1)[1]
    return body.split("\n  ],", 1)[0]


def _steps(named: bool = False) -> list[dict]:
    """The welcome steps AS THE BROWSER WOULD SEE THEM for one switch state:
    tour.js evaluated under node with `window._agNamedDestinations` stamped,
    the way `_app_scripts.html` stamps it. Two states, because the sequence
    differs — under the named-destinations switch the Library card gives way
    to a Marketplace card and a Data packages card."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is required to evaluate tour.js")
    flag = "{_agNamedDestinations: true}" if named else "{}"
    script = (
        f"globalThis.window = {flag}; "
        f"const m = await import('file://{TOUR_JS.resolve()}'); "
        "console.log(JSON.stringify(m.TOURS.welcome.map(s => ({key: s.key, page: s.page, "
        "selector: s.selector || '', title: s.title, centered: !!s.centered}))))"
    )
    out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


# --- Step sequence -------------------------------------------------------


def test_every_step_has_a_stable_key():
    """Other modules address steps by NAME — the checklist opens the card that
    teaches its own row via tourIndexOf(id, key). A step without a key can't be
    addressed, and a duplicate key silently sends two rows to one card."""
    keys = [s["key"] for s in _steps()]
    assert keys == ["ask", "library", "in-stack", "add", "share", "done"]
    keys_on = [s["key"] for s in _steps(named=True)]
    assert keys_on == ["ask", "marketplace", "data-packages", "in-stack", "add", "share", "done"]
    assert len(set(keys)) == len(keys) and len(set(keys_on)) == len(keys_on)
    assert "export function tourIndexOf(id, key)" in _js()


# --- Agents: shown AND explained -----------------------------------------


# --- Anchors point at controls, not at look-alikes ------------------------


def test_the_in_stack_step_rings_the_add_control_and_the_filter():
    """The step teaches both halves of one concept — what "in stack" MEANS (the
    filter names the set) and how something joins it (the Add button) — so both
    carry the ring, and the popover anchors on the Add control because that is
    what the copy asks you to click.

    Two bugs got here. The filter used to LEAD the selector chain, so the row
    whose whole job is "put something in your stack" spotlighted a filter. Then
    leading with `[data-add-to-stack]` wasn't enough either: the Library ships
    every group collapsed, so on a first visit that control has a zero-size box
    and resolution fell straight back to the filter — hence `reveal`."""
    step = _welcome_block().split("      key: 'in-stack',", 1)[1].split("\n    },", 1)[0]
    assert step.split("selector: '", 1)[1].split("'", 1)[0] == "[data-add-to-stack]"
    # The ringed "filter" is the Scope segment — it replaced the "In stack
    # only" toggle when the Catalog/Marketplace fold landed.
    assert "extraSpotlight: ['#lib-stack-toggle']" in step
    # Opens the group that HOLDS an Add control, and settles for the scope
    # control only if no group has one at all.
    assert "revealHost: { container: '[data-lib-sec]', toggle: '[data-sec-toggle]' }" in step
    assert "fallbackSelector: '#lib-stack-toggle" in step
    js = _js()
    assert "function _applyExtraSpotlights(step, anchor)" in js
    # Rings are cleaned up on step change AND on end, or they outlive the tour.
    assert js.count("_clearExtraSpotlights()") >= 2


# --- The connect micro-tour ----------------------------------------------


# --- Anchors exist on the pages the steps name ---------------------------


def test_the_share_step_can_open_the_group_that_holds_its_anchor():
    """The Library ships every group collapsed on a first visit, so the sharing
    badge is in the DOM with a zero-size box.

    The step used to name its openers by section key (`files`, `skill`), which was
    guesswork twice over: it opened groups that turned out not to contain a
    badge, and it silently found nothing for any group nobody had listed — a
    shareable row in Plugins or Recipes. `revealHost` walks up from the anchor
    instead, so the group that gets opened is always the one the target is in."""
    js = _js()
    share = _welcome_block().split("      key: 'share',", 1)[1].split("\n    },", 1)[0]
    assert "revealHost: { container: '[data-lib-sec]', toggle: '[data-sec-toggle]' }" in share
    reveal = js.split("function _revealAnchorHost(step) {", 1)[1].split("\n}", 1)[0]
    assert "el.closest(host.container)" in reveal
    # Never collapse something the user already opened...
    assert "aria-expanded" in reveal and "'true'" in reveal
    # ...and put back any group that was opened but didn't hold the target, so a
    # step doesn't rearrange the reader's page to point at one row.
    assert "container.contains(found)" in reveal
    visible = js.split("function _visibleMatch(selector) {", 1)[1].split("\n}", 1)[0]
    assert "querySelectorAll" in visible
    assert "offsetWidth" in visible and "getClientRects()" in visible


# --- Unattended launch ---------------------------------------------------


def test_auto_launch_runs_once_and_never_over_a_running_tour():
    js = _js()
    body = js.split("export function autoLaunchTour(id) {", 1)[1].split("\n}", 1)[0]
    assert "isSeen(id)" in body, "a tour that has been seen must never re-launch itself"
    assert "_active" in body and "_pendingResumesHere()" in body, (
        "must not stack a second engine over a running or resuming tour"
    )
    # ...but yielding to a pending record is now scoped to one that would ACTUALLY
    # resume here. `getPending()` — any record at all — meant abandoning the
    # welcome tour on /library suppressed an unrelated card on /agents for the
    # next twelve seconds, with nothing on screen to explain why.
    guard = _js().split("function _pendingResumesHere() {", 1)[1].split("\n}", 1)[0]
    assert "RESUME_FRESH_MS" in guard
    assert "pathMatches(step.page, window.location.pathname)" in guard


# --- Checklist parity ----------------------------------------------------


def test_the_rail_restates_the_sub_action_style_it_cannot_inherit():
    """chat.css only loads on /chat, and the checklist popover is mounted on every
    rail page — so with only a font-size override here, "Choose where Agnes
    reaches you" rendered as a raw browser link (blue, purple once visited,
    underlined) inside a card built entirely from --ds-* ink."""
    rail = Path("app/web/static/css/rail.css").read_text(encoding="utf-8")
    block = rail.split(".cloud-chat-journey-sub-action {", 1)[1].split("}", 1)[0]
    assert "color: var(--ds-text-muted)" in block
    assert "text-decoration: none" in block


# --- The tour follows the named-destinations switch ------------------------


def test_the_share_step_also_rings_a_cards_sharing_control():
    """Destination pages open in card view, which hides the table rows and their
    `data-share` badge — the step was silently dropped there. The card's
    editable sharing control carries `data-card-share` and the chain tries it
    second, after the row, before the read-only explainer badge."""
    share = _welcome_block().split("      key: 'share',", 1)[1].split("\n    },", 1)[0]
    assert share.split("selector: '", 1)[1].split("'", 1)[0] == "[data-share], [data-card-share], [data-share-info]"
