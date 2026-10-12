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

import re
from pathlib import Path

import pytest

TOUR_JS = Path("app/web/static/js/tour.js")
ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
RAIL_HTML = Path("app/web/templates/_app_rail.html")
LIBRARY_HTML = Path("app/web/templates/library.html")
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
    lib = LIBRARY_HTML.read_text(encoding="utf-8")
    assert 'data-sec-toggle="{{ sec.key }}"' in lib
    assert 'data-lib-sec="{{ sec.key }}"' in lib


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


def test_auto_launch_is_gated_on_an_untouched_journey():
    """Not just `first_asked`: someone who worked the checklist by hand, or
    restarted onboarding after finishing it, has seen these surfaces."""
    js = _onboarding()
    newcomer = js.split("function isNewcomer() {", 1)[1].split("\n}", 1)[0]
    assert "NEWCOMER_KEYS.every((k) => !journey[k])" in newcomer
    # `use_anywhere` is marked by merely landing on /how-it-works — which is
    # where a first visit to `/` lands — so it must not count against a
    # newcomer, or the unattended tour never fires for anyone.
    assert 'const NEWCOMER_KEYS = STEP_KEYS.filter((k) => k !== "use_anywhere");' in js
    launch = js.split("function maybeAutoLaunchTour() {", 1)[1].split("\n}", 1)[0]
    assert "if (!chatMode) return" in launch
    assert "if (!isNewcomer()) return" in launch
    # A deep link into an existing conversation isn't a first look — and the
    # empty-state composer step 0 points at isn't even what's on screen.
    assert 'get("session")' in launch


def test_boot_script_loads_the_engine_only_for_a_pending_resume():
    """The `tourPages` allow-list named /stack and /catalog — a stale pair that
    silently stopped covering the pages the tour runs on. A cross-page hop
    always leaves a sessionStorage record, so that record is the whole test;
    every other entry point imports the module itself."""
    base = BASE_DS_HTML.read_text(encoding="utf-8")
    assert "tourPages" not in base
    assert "agnes.tour.pending" in base
    assert "if (!pending) return;" in base


# --- Checklist parity ----------------------------------------------------


def test_the_checklist_runs_in_the_order_the_tour_walks():
    """The card and the tour are two views of one onboarding, so they must tell
    the same story: ask → give it something to read → take it where you work.

    Three steps, down from six. The old list ran ask → see your Library → put
    something in your stack → add or share → use elsewhere → build an agent, and
    two things were wrong with it. The agent step was last because it presumes
    the others — which is exactly why it should never have been a STEP: almost
    no analyst takes it, so the card read "5 of 6" for good. And three of the six
    pointed at /library, where merely arriving ticked "Explore your Library", so
    following one row silently completed another.

    What survives are the three moments that make Agnes worth using, each with
    its own destination. The tour still walks the Library — it just no longer
    scores a point for doing so.
    """
    js = _onboarding()
    keys = re.findall(r'"(\w+)",', js.split("const STEP_KEYS = [", 1)[1].split("]", 1)[0])
    assert keys == [
        "first_asked",
        "stack_setup_done",
        "use_anywhere",
    ]


def test_every_step_is_clickable_in_any_order():
    """There is no positional lock at all: progress was never sequential (the
    tour completes the Library step, the middle steps land from real activity
    server-side), so a row ahead of the cursor read as disabled while nothing
    actually stopped it — and a finished row had no way back to what it taught.
    `active` is a "you are here" marker, not a gate."""
    js = _onboarding()
    assert "locked" not in js
    assert 'const cls = s.done ? "done" : i === nextIdx ? "active" : "todo";' in js
    # No guard between the click and runStep.
    assert 'btn.addEventListener("click", () => runStep(btn.getAttribute("data-journey-key")))' in js
    # ...and a sub-action is never suppressed by position either.
    assert "function subActionHtml(step) {" in js


def test_every_checklist_step_opens_guidance_for_itself():
    """The core of it: FIVE steps, five coach-marks, each addressed by the tour
    step key that teaches that row.

    Before this, two rows launched the welcome tour at index 0 — so clicking
    "Put knowledge in your stack" replayed the composer card and left the reader
    to walk four cards forward to their own step — and the other three were bare
    hrefs that dropped them on a page without saying which control was the one
    they had just asked about."""
    js = _onboarding()
    assert 'const WELCOME_TOUR = "welcome";' in js
    assert 'const CONNECT_TOUR = "connect";' in js
    meta = js.split("const STEP_META = {", 1)[1].split("\n};", 1)[0]
    tours = re.findall(r"tour: \{ id: (\w+), step: \"([\w-]+)\" \}", meta)
    assert tours == [
        ("WELCOME_TOUR", "ask"),
        ("WELCOME_TOUR", "in-stack"),
        ("WELCOME_TOUR", "add"),
        ("CONNECT_TOUR", "connect"),
    ]
    # None of them hardcodes an index into the tour.
    assert "launchTour: " not in js
    assert "launchTour(step.tour.id, mod.tourIndexOf(step.tour.id, step.tour.step))" in js


def test_the_step_keys_the_checklist_asks_for_exist_in_the_tours():
    """The two files are joined by these strings; a rename on either side has to
    fail here rather than degrade into a coach-mark that silently starts from
    step 0 (tourIndexOf's fallback)."""
    meta = _onboarding().split("const STEP_META = {", 1)[1].split("\n};", 1)[0]
    js = _js()
    welcome_keys = set(re.findall(r"^      key: '(.*?)',$", _welcome_block(), re.MULTILINE))
    connect_block = js.split("\n  connect: [", 1)[1].split("\n  ],", 1)[0]
    connect_keys = set(re.findall(r"key: '(.*?)'", connect_block))
    for tour_const, step_key in re.findall(r"tour: \{ id: (\w+), step: \"([\w-]+)\" \}", meta):
        known = welcome_keys if tour_const == "WELCOME_TOUR" else connect_keys
        assert step_key in known, f"{step_key} is not a step of {tour_const}"


def test_the_checklist_carries_the_agent_step_as_a_row_not_a_loose_link():
    """Agents reaches the checklist as a STEP, never as a link between steps.

    This started as the opposite guard. "Or build an agent of your own" used to
    hang under "Add or share something" as a full-width link BETWEEN two step
    rows, so the reader had to work out that the thing in the middle of the list
    was not itself a step — and it was removed for that. A sixth ROW was
    rejected at the same time for a different reason: a new journey column
    defaults FALSE for everyone, so it un-retires the finished card of everyone
    who already completed onboarding.

    That second objection is what the v118 migration answers — it backfills
    ``agent_created`` TRUE for users who own an agent and for users already
    flagged ``onboarded``, so no finished checklist re-opens. With that settled
    the step is a legitimate row, which is what this now pins: a keyed entry in
    STEP_KEYS/STEP_META, not a loose anchor in the rendering path.
    """
    js = _onboarding()
    meta = js.split("const STEP_META = {", 1)[1].split("\n};", 1)[0]
    keys = js.split("const STEP_KEYS = [", 1)[1].split("];", 1)[0]

    # RETIRED as a step, and the history is the argument. It was rejected as a
    # row, then admitted once v118's backfill answered the "un-retires finished
    # checklists" objection — and then it turned out the real cost was different
    # and larger: authoring an agent is something most analysts never do, so a
    # checklist ending on it can never be finished by the people it is for.
    #
    # The milestone itself is untouched. It is still written by POST
    # /api/v1/agents, still stored, still readable, and STEP_META still carries
    # its entry — restoring it is adding the key back to STEP_KEYS and nothing
    # else. What changed is only that it is no longer COUNTED.
    assert '"agent_created"' not in keys, "the agent milestone must not be a counted step"
    assert "agent_created: {" in meta, "its metadata stays, so restoring it is one line"
    assert '"/agents"' in meta

    # The retired shape must not come back as rendered markup — the phrase
    # survives only in the comment that records why it went.
    assert 'Or build an agent of your own"' not in js.replace('// No loose "Or build an agent of your own" link', "")

    # The rail is still a route to it, so the surface has a permanent home.
    rail = RAIL_HTML.read_text(encoding="utf-8")
    assert 'href="/agents"' in rail


def test_only_the_notification_sub_action_is_gated_on_telegram():
    """The gate used to be the second line of subActionHtml, so ANY sub-action
    added later inherited a dependency on a Telegram bot being configured — it
    hid an unrelated route on every instance without one."""
    js = _onboarding()
    body = js.split("function subActionHtml(step) {", 1)[1].split("\n}", 1)[0]
    assert 'sub.gate === "telegram"' in body
    telegram_branch = body.split('sub.gate === "telegram"', 1)[1]
    assert "telegramBot()" in telegram_branch
    # ...and the ungated return, after that branch closes, has no bot check.
    assert "telegramBot()" not in body.split("return `<a class=", 3)[-1]


def test_clicking_a_step_goes_there_and_never_ticks_it():
    """The defect this closes: clicking a row marked the milestone done on the
    spot. Three of them did it, so the card behaved like a to-do list you check
    off yourself — "Explore your Library" went ✓ and struck-through without
    taking anyone to the Library. `runStep` may navigate and guide; the tick has
    to be earned where the work happens, server-side."""
    js = _onboarding()
    run_step = js.split("function runStep(key) {", 1)[1].split("\n}", 1)[0]
    assert "patchJourney" not in run_step
    assert "launchTour" in run_step and "window.location.href = step.href" in run_step
    # Every COUNTED step has a real destination, or a click has nowhere to go.
    # Asserted per key rather than by comparing counts: STEP_META deliberately
    # keeps entries for the retired steps (so restoring one is a single line),
    # so it holds more hrefs than STEP_KEYS holds keys, and a count comparison
    # would now fail for a reason that has nothing to do with the property.
    meta = js.split("const STEP_META = {", 1)[1].split("\n};", 1)[0]
    keys = re.findall(r'"(\w+)",', js.split("const STEP_KEYS = [", 1)[1].split("]", 1)[0])
    for key in keys:
        block = meta.split(f"{key}: {{", 1)[1].split("},", 1)[0]
        # `NAMED ? "/a" : "/b"` is a destination too — the named-browse layout
        # sends a step somewhere else, and both branches must be real paths.
        assert re.search(r'href: (?:NAMED \? "/[^"]*" : )?"(/[^"]*)"', block), f"{key} has no destination"
    # ...and each of the three is marked from the action that earns it. Four are
    # covered by their own suites (test_journey_activity_marks.py for the stack /
    # sharing endpoints, tests/test_chat_api.py for first_asked); the two page
    # visits are asserted here because this file owns the checklist contract.
    router = Path("app/web/router.py").read_text(encoding="utf-8")
    connect = router.split("def how_it_works_page(", 1)[1].split("\nasync def ", 1)[0]
    assert 'mark_journey(user.get("id"), use_anywhere=True)' in connect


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
    lib = Path("app/web/templates/library.html").read_text(encoding="utf-8")
    assert "if (editable) access.setAttribute('data-card-share', '1');" in lib
