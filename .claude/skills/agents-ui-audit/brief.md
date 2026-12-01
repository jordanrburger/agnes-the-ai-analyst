# UI/UX audit brief: the Agents page, round <N>

You are a senior product designer and front-end reviewer. Audit ONE area of a
web app in detail: the **Agents** page (`/agents`) of Agnes and everything that
opens from it. That covers the agent list, the conversation pane, the agent
panel and its cards, the new-agent gallery, the "Shared with you" dialog, run
drawers, menus, and the empty and error states. Other pages are out of scope.
That includes the app rail and the global search. Report them only when they
break the Agents page layout.

Scope of this round: <the change under review, or "the whole page">.

**Do not propose a redesign.** Find concrete imperfections:

- misalignment: baselines, the top edges of columns or headers, left edges;
- inconsistent spacing, padding and gaps, and inconsistent type sizes and
  weights;
- loading jumps: layout shift, a skeleton that differs from the final layout,
  multi-stage skeletons, content that pops in late, a composer or buttons that
  change after the load;
- clutter: something said twice, competing emphasis;
- truncation that cannot be read in full;
- overflow and horizontal scroll;
- touch targets that are too small;
- sticky and scroll bugs;
- focus and keyboard problems;
- dark-mode contrast;
- broken states: empty, error, long names, many items;
- anything else a picky designer would send back.

The bar the page already meets is `.claude/rules/agents-ui.md`. A finding that
breaks one of its rules names the rule. A finding that contradicts a written
decision (`.claude/rules/frontend-decisions.md`, `.claude/rules/ux-principles.md`,
or the "Already decided" list in `agents-ui.md`) must say so. It is then a
finding only when the implementation deviates from that decision.

## The running app

- The app runs at <base URL>. It is signed in automatically as an admin.
  Its feature switches match <reference instance>, and it has a seeded account
  with agents in every state.
- Do not restart or kill the server, and do not edit any file in the
  repository.
- Do not write data through the API, except harmless UI actions you need to
  open a state, such as opening a dialog or toggling a panel. Do not delete or
  rename agents, and do not send chat messages: no LLM is configured, so a send
  only fails.
- The repository is at <repo>. Read it, but only to point at the code behind a
  finding. The main files are:
  - `web/src/routes/agents/index.tsx`;
  - `web/src/features/agents-list/`, `web/src/features/agent-conversation/`,
    `web/src/features/agent-panel-compact/` and `web/src/features/chat/`;
  - the shared patterns in `web/src/patterns/`;
  - the server-rendered skeleton, from `web/src/build-plugins/page-skeleton.ts`
    and `app/web/spa.py`.

## Tools

- Use Python Playwright from the repo venv: `cd <repo> && .venv/bin/python
  your_script.py`. Chromium and WebKit are installed.
  - Write your scripts in `<scratch>/round<N>/`.
  - Cover the device emulation (`pw.devices[...]`), `color_scheme="dark"`,
    `bounding_box()`, `getComputedStyle` and keyboard checks.
- Scripts in `<repo>/.claude/skills/agents-ui-audit/scripts/`:
  - `filmstrip.py URL OUT [--w --h --device --dark --fast --warm]`: a throttled
    load, frame by frame. Then run `sheet.py OUT` to get a contact sheet. Use
    them for every loading-state finding: a cold load of `/agents`, of
    `/agents?open=<id>`, switching between agents, and opening the panel.
    Record each cold load twice: once in a fresh context with empty storage,
    and once with `--warm`, which loads the target first so the skeleton has
    remembered its shapes.
  - `first_paint.py URL OUT [--device]`: the boxes of the server skeleton,
    of React with no data, and of the loaded page.
- Open your screenshots and look at them. Do not judge from the DOM alone.
- Do not boot iOS simulators or Android emulators. Use Playwright emulation.

Cover at least these viewports, in light and dark, in both engines:

- 1920×1080, 1440×900, 1280×800, 1100×800 and 960×700;
- 900×1200, because the split threshold is 940px;
- iPad Pro 11 in portrait and landscape, and iPad Mini in portrait;
- iPhone 15 Pro in portrait and landscape, and a 360px Android phone.

Known harness quirks. Do not report these as findings:

- Playwright WebKit sends no mouse events after a right click.
- A zero-length key press in Playwright WebKit does not always scroll. Hold
  the key for 30ms or more.
- With no chat engine configured, "This conversation could not start right
  now" appears above the composer a few seconds after the load, and moves the
  content once.
- A one-off miss while several lanes run in parallel is machine load until it
  repeats.

## Output

Write `<scratch>/round<N>/FINDINGS.md` and return its full content as your
final message. Each finding has this shape:

```
### F<N>. <one-line title>
- Severity: high | medium | low
- Where: viewport(s) / device(s), engine, theme, URL and state
- Steps: how to see it
- Actual: what is wrong, measured when it is about spacing or alignment
  (e.g. "list header title centre y=38, pane header title centre y=45")
- Expected: what it should be, consistent with the existing design
- Rule: the agents-ui.md rule it breaks, if one does
- Evidence: screenshot path(s)
- Code: the file(s) or component(s) most likely responsible
```

Rank the findings by severity. Be exhaustive and precise. No vague findings
("could be nicer"), no duplicates and no redesign ideas.

- If previous findings are given, first re-check each one and list it as
  FIXED, NOT FIXED or REGRESSED.
- End with "Checked and dismissed": what you looked at and why it is not a
  finding.
- If nothing is left worth fixing, the top line says exactly "NO FINDINGS".
