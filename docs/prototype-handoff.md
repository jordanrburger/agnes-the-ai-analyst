# Taking over a prototype

For the frontend developer who receives a prototype. A designer or product
owner had the coding agent build a clickable prototype in the real React of a
local Agnes (the `agnes-ui-flow` skill); this page says what you get, how
to judge it, and how to record what you decided. The designer's side is in
[`prototyping-for-designers.md`](prototyping-for-designers.md).

## What a prototype branch is

- **Branch `proto/<topic>`**, cut from a known commit of `main`. It is never
  merged: on `proto/*` the agent's shell hook (`scripts/dev/pre_pr_guards.py`)
  refuses `gh pr merge`, `gh pr ready` and a non-draft `gh pr create`; a
  person at their own terminal is not stopped, so for them it is a rule. You build
  the production change on your own branch, using the prototype as the
  specification and, where it holds up, as a starting point for the code.
  Your agent builds it through the same flow in implementation mode
  ([`agnes-ui-flow`](../.claude/skills/agnes-ui-flow/SKILL.md)): the state
  inventory and the reviewer's findings of the prototype are a good start
  for yours.
- **It may mock.** What did not exist was mocked in the web code and marked
  "Simulated" on screen; what existed comes through the real API of the local
  instance with the invented demo data (Lindenbrook Outdoor).
- **It skips production paperwork**: no changelog fragment, no user
  documentation, no new tests, no feature switch. Those are yours.

## What the handoff carries

Everything is in `prototype/HANDOFF.md` on the branch, with screenshots
under `prototype/screens/`. `python3 scripts/dev/prototype_handoff.py init`
writes it from the agent's handoff note (owner, base commit, dates, the six
note lines, the before and after screenshots); the agent fills the rest and
`prototype_handoff.py check` refuses a handoff with an empty section
(Frontend review, which is yours, may stay empty while the status is `open`).

| Part | What it says |
|---|---|
| Header | `Branch`, `Owner` (who asked for it and answers questions), `Base` (the commit of `main` it was cut from), `Created`, `Expires`, `Status` |
| Intended behaviour | what the person should be able to do, in their words, and what the prototype shows of it |
| Scenarios | the persona and demo-world records, and the `scenario.sh` states (empty, loading, error) the behaviour was shown in |
| Routes and steps | the paths of the changed screens and the clicks to reach each changed part |
| Before and after | screenshots at 1440 and 375 px, light and dark; the journey walkthrough's `compare.md` when there was one |
| Simulated | each mocked part, and what the real one needs from the backend |
| Open decisions | questions the person has not answered yet |
| Known defects | what the independent review found and the agent did not fix |
| Proposals | patterns shown that the catalogue does not approve for that page, and existing patterns the prototype changed to fix a review finding, with the pages that use them |
| What production still needs | API, permissions, audit, parity with CLI and MCP, empty and error states, docs, changelog, tests, a switch if any |
| Frontend review | your part, below |

## Run it

```bash
git fetch origin proto/<topic>
git worktree add ../agnes-proto-<topic> proto/<topic>
cd ../agnes-proto-<topic>
.claude/skills/verify-agnes-app/scripts/start.sh
```

On a `proto/*` branch the launcher seeds the demo world, so the screens look
as they did for the designer. Open the routes from the handoff and click the
steps. `scenario.sh use <name>` gives the hard states the handoff names.
`cleanup.sh` stops the instance.

## Share it as an artifact

To let someone click through a prototype without running Agnes, publish it as
one private artifact:

```bash
python3 scripts/dev/prototype_artifact.py publish --profile dev
```

It runs from the prototype's checkout with its local demo instance up
(`start.sh`) and does four things:

1. **Record.** Drives the local instance through the main screens of the demo
   world and every in-app link one click from them (`--path`, `--states
   <states.md>`, `--depth`, `--limit`, `--start` widen or move it) and keeps
   each answer the app asked for. It refuses any instance that is not this
   checkout's verify launch on `127.0.0.1`, healthy and isolated by Doctor,
   seeded from `demo/world.json`, answering as a demo account and holding no
   account outside the demo world. An answer that carries a credential or is
   larger than 512 KiB is left out.
2. **Build.** Builds the branch's own React app with a second Vite config
   (`web/src/prototype-artifact/vite.config.ts`) into one script and one
   stylesheet with every font and image inlined, takes the SPA document the
   local instance served for the start screen, inlines its stylesheets, scripts
   and images, and adds the recording and a small replay script in front.
3. **Check.** Refuses a document over 27 MiB (the reader's limit is 30 MiB),
   one whose recording names another source than the local demo world, and one
   whose recording or bootstrap carries a token, a cookie, a CSRF token or an
   e-mail address outside the demo world.
4. **Publish.** `agnes --profile dev artifact create` as a private artifact
   (`instance` visibility, audience of nobody but the owner) and prints the
   link. The production profile is refused.

Inside the reader's sandbox (opaque origin, `connect-src` limited to the reader,
no `eval`, frames or workers) the page runs the unchanged app router on an
in-memory history. The replay answers `fetch` and `XMLHttpRequest` from the
recording; a read it does not hold gets a 404 marked **Not recorded**, a write
gets a 501 marked **Simulated** and is never sent, and a write the recording
holds (one the app made on its own while recording) is answered from it,
still marked Simulated. Live connections never connect, frames show nothing,
images not recorded fall back to what the app shows on a failed image, and a
full page navigation stays inside the prototype. Storage and cookies live in
memory for the visit. A mark caused by a click shows for a few seconds; the
**Prototype on recorded data** button lists every mark and the recorded
screens.

`python3 scripts/dev/prototype_artifact_verify.py <link> --out <dir>` opens a
published link in Chromium at 1440, 768 and 375 wide, light and dark, reaches
every recorded screen by clicking and reports console errors, uncaught errors
and CSP violations inside the document, with screenshots.

Known limits: a chat turn, a running agent and anything else that streams
cannot run; an artifact's own document cannot be shown inside the prototype
(the reader forbids frames); Sheets need WebAssembly, which the reader's
policy does not allow; relative times ("3 h ago") are counted from when the
link is opened, not from when it was recorded.

## Judge it against the catalogue before you build

A prototype is built from the shared patterns, but it may have bent them, and
it may show a pattern that is not approved for that page. Before you write
production code, compare it with
[`web/src/patterns/README.md`](../web/src/patterns/README.md):

1. **Archetype**: which archetype the page is, and whether the prototype kept
   it.
2. **Slots and components**: for each changed part, the catalogue entry it
   uses, or `new` when there is none. A `new` part is either replaced by an
   existing pattern or proposed as a pattern change through the usual review,
   never copied in as a one-off.
3. **Proposals**: each one listed in the handoff is decided (adopt through the
   catalogue, or drop) before it reaches production.
4. **Rules**: the UX principles the screen touches
   ([`docs/ux-principles/`](ux-principles/)) and the frontend decisions
   (`.claude/rules/frontend-decisions.md`); `agnes-reviewer-ui` reviews the
   production change as on any branch.

The prototype's diff against its base shows what the agent changed:
`git diff <Base>..proto/<topic> -- web/`.

## Record acceptance or blockers

Write it in `prototype/HANDOFF.md` on the prototype branch and push that
commit (a prototype branch accepts pushes; it never merges):

- `Status: accepted by <name> <YYYY-MM-DD>` when you take it over. Under
  **Frontend review**: the catalogue comparison above, and the link to your
  production issue or pull request.
- `Status: blocked: <reason>` when it cannot be built as shown. Under
  **Frontend review**: what blocks it and whom it waits on (the owner for an
  open decision, the backend for an API).

`prototype_handoff.py check` then also requires the Frontend review section.
The owner sees the status the next time they open the branch.

A team that prefers to review on GitHub may carry the prototype in a **draft
pull request labelled `prototype`**, opened by the owner against `main`, with
the handoff as its body; acceptance or blockers then go in a review comment as
well. The draft is never marked ready and never merged; it is closed when the
production pull request opens or the prototype is archived.

## Expiry and archive

`Expires` defaults to 30 days after `Created`. The owner moves the date when
the prototype is still in play. `python3 scripts/dev/prototype_handoff.py
expired` lists every local and `origin` `proto/*` branch whose handoff is
still `open` past its date. An expired prototype is archived by its owner,
or by the frontend owner when the owner is gone, as a tag, so the work stays
findable and the branch list stays short:

```bash
git tag archive/proto/<topic> origin/proto/<topic>
git push origin archive/proto/<topic>
git push origin --delete proto/<topic>
```

Set `Status: archived` in the last commit before you tag it when the branch
is still open. A prototype that was taken over is archived the same way once
the production change has merged.
