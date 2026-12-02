# Personas

Invented people in invented situations, for walking a journey through Agnes
the way someone with a goal would. They are the six people of the demo world
(the invented company Lindenbrook Outdoor, defined in
[`world.json`](../../.claude/skills/verify-agnes-app/demo/world.json)), so
every situation below is backed by data a local instance already has: the
person finds their artifacts, comments, agents and numbers there.

Who uses them and how:

- a designer or product owner asks "walk this journey as Jonah on a Monday
  before the board meeting";
- the agent runs the [journey walkthrough](../../.claude/skills/agnes-journey-walkthrough/SKILL.md)
  in the running local Agnes and returns a critique with screenshots;
- the person picks what to change, and it is built as a prototype
  ([how to work with the agent](../prototyping-for-designers.md)).

An AI persona is not a real user. It finds problems with orientation, words,
steps and states; it does not tell you what people need. Check important
conclusions with a few real people.

## How to read a persona

Each one has:

- **Who**: role, how they use Agnes, what they know.
- **Wants**: the goal that brings them to Agnes, in their words.
- **Situation**: when, under what pressure, on what device.
- **Success**: what must be true when they leave, observable on screen.
- **Journey and data**: the journey of the demo world it walks
  ([`journeys.md`](../../.claude/skills/verify-agnes-app/demo/journeys.md)),
  the records that make the situation real (keys from `world.json`) and the
  scenario that gives a hard state, if any.
- **Acts as**: the account the walkthrough signs in with. Non-admin people
  need an instance launched with `AGNES_VERIFY_AUTH=real` (the seed gives each
  a password). The seed creates the agents, most artifacts and the inbox items
  as the admin account, so a persona who owns them is played by the admin.

Add a persona when a journey needs someone the list does not cover; keep it
invented and generic, with no real customer, person or company.

## Jonah Pike, finance controller

- **Who**: Finance controller. Opens Agnes a few times a week to read and
  comment on reports; does not build anything. Knows the numbers better than
  the tool.
- **Wants**: "Before the board meeting I need to know the Q3 review is the
  final version and that my margin question was answered."
- **Situation**: Monday 8:40, meeting at 9:00, laptop. Twenty minutes, other
  mail waiting.
- **Success**: within two minutes he has opened `Q3 revenue review`, can tell
  it is the final version ("Final for the board"), has found his thread
  "Margin source" with the answer, and has closed or answered it.
- **Journey and data**: artifacts list → detail → comments. `q3-revenue`
  (3 versions, 4 threads: his own open thread with an answer, an addressed,
  a dismissed and a mention). Hard states: `artifact-comments-error`,
  `artifact-detail-loading`.
- **Acts as**: `jonah.pike@lindenbrook.example` (real-auth mode).

## Tomas Brandt, data analyst

- **Who**: Data analyst. Set up the team's agents and is the one who gets
  pinged when they fail. Comfortable with SQL, impatient with clicks.
- **Wants**: "Monday morning I want to see which of my agents need me after
  the weekend, fix that, and get on with my week."
- **Situation**: Monday 8:15, first coffee, laptop; on the phone on the way
  in if something looked red.
- **Success**: from `/agents` he can tell in one look which agents need him
  and why (the failed Revenue watcher run, the Campaign helper question, the
  Stock scout run that has been running for three hours), can open the failed
  run and read its error, and knows his next step for each.
- **Journey and data**: agent → schedule → run. `revenue-watcher`
  (`demo-run-rev-3` failed: the query timed out), `campaign-helper`
  (`demo-run-camp-2` needs input), `stock-scout` (`demo-run-stock-2` running
  too long), inbox items `demo-note-rev-failed` and
  `demo-note-camp-question`. Hard states: `agent-runs-error`,
  `agent-schedules-empty`; `seed-demo.sh --many agents` for a crowded list.
- **Acts as**: the admin account, which owns the seeded agents
  (`admin@verify.localhost` in real-auth mode, `dev@localhost` in dev mode).

## Mara Quell, head of sales

- **Who**: Head of Sales, in Sales and Leadership. Reads summaries, asks
  questions in comments, rarely edits.
- **Wants**: "Did anyone pick up my question on web-shop growth, and where
  does it go next?"
- **Situation**: Wednesday between two calls, phone (375 px).
- **Success**: she finds her thread "Web shop growth" on `Q3 revenue review`,
  sees it was addressed and that the split moved to the Q4 plan, without
  zooming or scrolling sideways.
- **Journey and data**: artifacts list → detail → comments on a phone.
  `q3-revenue`, thread by `mara` with status `addressed`.
- **Acts as**: `mara.quell@lindenbrook.example` (real-auth mode).

## Ines Okafor, marketing lead

- **Who**: Marketing lead, in Marketing and Leadership. Writes campaign briefs
  and mentions colleagues in comments.
- **Wants**: "I mentioned someone about the Graz campaign; I want to see
  whether they reacted, and answer the Campaign helper's question."
- **Situation**: Friday afternoon, planning next week, laptop.
- **Success**: she finds the thread she started ("Campaign effect") and its
  state, and finds the Campaign helper question about QR codes.
- **Journey and data**: artifacts detail → comments; `spring-brief`,
  `q3-revenue` thread by `ines` with a mention. The Campaign helper question
  is in the admin's inbox, not hers: as Ines she cannot reach it, which is
  itself a finding about who an agent's question goes to.
- **Acts as**: `ines.okafor@lindenbrook.example` (real-auth mode).

## Priya Sandoval, operations manager

- **Who**: Operations manager. Reads the weekly operations update and the
  store traffic dashboard every Monday.
- **Wants**: "Show me this week's operations update and anything the stock
  agent flagged."
- **Situation**: Monday 7:50 before the store managers' call, tablet
  (768 px).
- **Success**: she opens `Weekly operations update, week 47` and the
  `Store traffic dashboard` and can read both at tablet width.
- **Journey and data**: artifacts list → detail; `ops-week-47`,
  `store-traffic` (no comment threads: the empty comments state is real).
- **Acts as**: `priya.sandoval@lindenbrook.example` (real-auth mode).

## Leo Varga, store associate with no extra grants

- **Who**: Store associate. In no group; sees only what everyone sees.
- **Wants**: "My manager sent me the board pack link; I want to read it."
- **Situation**: in the store, phone, a link from a chat message.
- **Success**: he understands at once that he cannot open it, why, and what
  to do next (ask for access), instead of a blank page or an error code.
- **Journey and data**: the no-permission column of both journeys:
  `board-pack` is owner-only; as Leo the agents list is the empty welcome.
  The steps are in `journeys.md` under *No permission, step by step*.
- **Acts as**: `leo.varga@lindenbrook.example` (real-auth mode).
