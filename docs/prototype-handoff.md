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
under `prototype/screens/`; the link to the prototype's artifact is in
`prototype/artifact.json`. `python3 scripts/dev/prototype_handoff.py init`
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
| Known defects | what the independent review found and its one check of the fixes still found open |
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

A `/prototype` round ends with the running local instance and its captures.
At the end of the first round the agent asks the person once whether to save
the prototype as one private artifact, so anyone it is shared with can click
through it without running Agnes. On yes it publishes, and the artifact's id
in `prototype/artifact.json` is the approval: every later round that changes
the prototype adds a new version without asking, and the UI flow's gate holds
the stop until it does. On no (`python3 scripts/dev/ui_flow.py artifact
declined`) nothing is published and the agent does not ask again; the person
can ask for the link later. Readers' comments are read at the start of a round
only when an artifact exists. Publishing:

```bash
python3 scripts/dev/prototype_artifact.py publish --profile dev
```

It runs from the prototype's checkout with its local demo instance up
(`start.sh`) and does four things:

1. **Record.** Drives the local instance through the screens the prototype is
   about and keeps each answer the app asked for, together with what the
   navigation shell needs to draw them. Those screens are the ones `--path`
   names, the UI flow's state inventory (`states.md`, or `--states <file>`)
   and the handoff's routes (`Open:` and the paths in `Try:` or *Routes and
   steps*). A click that leads to a screen the recording cannot answer shows a
   **Not recorded** panel with the recorded screens. `--whole-app` records the main screens of
   the whole demo world and every in-app link one click from them instead
   (`--depth`, `--limit` change that crawl). When nothing names a screen, the
   run says so and records the whole app rather than publish an empty
   prototype. It refuses any instance that is not this checkout's
   verify launch on `127.0.0.1`, healthy and isolated by Doctor, seeded from
   `demo/world.json`, answering as a demo account and holding no account
   outside the demo world. An answer that carries a credential or is larger
   than 512 KiB is left out.
2. **Build.** Builds the branch's own React app with a second Vite config
   (`web/src/prototype-artifact/vite.config.ts`) into one script and one
   stylesheet with every font and image inlined, takes the SPA document the
   local instance served for the start screen, inlines its stylesheets,
   scripts and images, and adds the recording and a small replay script in
   front. The result is a **document**: a title, what changed, where to look
   and what is simulated, a button that opens the changed screen, then the
   prototype in a window inside the document.
3. **Check.** Refuses a document over 27 MiB (the reader's limit is 30 MiB),
   one whose recording names another source than the local demo world, and
   one whose recording or bootstrap carries a token, a cookie, a CSRF token or
   an e-mail address outside the demo world.
4. **Publish.** The first round creates a private artifact (`instance`
   visibility, audience of nobody but the owner); every later round adds a
   new version to the same artifact, so the link stays the same. The
   production profile is refused, and the agent never shares the artifact.

A round's publish takes about one minute on a laptop with the named screens
(measured 0.9 minutes for two screens: recording 0.2, build 0.3, upload 0.4,
21.0 MiB) and about three with `--whole-app` (2.8 to 3.0 minutes, 22.3 MiB),
and prints the time of each step. Most of the size is the app itself, so
recording fewer screens saves time rather than space.

### What the document says, and where it comes from

| Part | Source, first that exists |
|---|---|
| Title | `--title`, else `Prototype: <topic>` from the branch name |
| What changed, where to look, what is simulated | `--description en=<file.md> --description cs=<file.md>` (Markdown with `##` headings), else `prototype/HANDOFF.md` (Intended behaviour, Routes and steps, Simulated), else the UI flow's handoff note (`Try:`, `Simulated:`) and the subjects of the branch's own commits that change the app's UI (`web/src`, `web/pages`, `app/web`; the flow's housekeeping commits are left out) |
| The screen the prototype opens on | `--start`, else the `Open:` line of the handoff note or the first path in Routes and steps, else `/home` |
| The look | `--design-system <id or slug>@<n>`, else the design system the instance recommends for new reports (`agnes artifact starter report`), else the app's own colours and fonts; `--design-system none` forces the app's own |

With a description in two languages the document's header has a **CS / EN**
switch; with one, none.

### The prototype window

The reader forbids frames, so the app runs in a box of the same document. It
is laid out at the reader's real width, so its breakpoints are the reader's,
and scaled to fit the box (to 85% on a wide screen, to the page's width on a
narrow one). The app's height is the reader's height less the window's bar,
in the box and expanded alike, so both show the same layout; the app measures
itself in its own unscaled pixels. **Expand** gives it the whole reader area at
full size under the bar; the same button, now **Back to the document (Esc)**,
or **Escape** returns. The bar above the app, never over it, holds **What is
simulated**: the latest simulated or not recorded moment a person caused, and
a menu with the recorded screens and every such moment. A sent message shows
"Not sent: simulated in this prototype" in place of the app's send failure, and
every word of the prototype's own (the bar, the menu, Not recorded, the
message box notes) follows the document's CS / EN switch.
The browser's own full screen is not used: the reader's frame does not allow
it. The document's styles and the app's do not reach each other: the app's
`body` rules apply to its window, and the document's are scoped to its own
elements.

Inside the reader's sandbox (opaque origin, `connect-src` limited to the reader,
no `eval`, frames or workers) the page runs the unchanged app router on an
in-memory history. The replay answers `fetch` and `XMLHttpRequest` from the
recording; a read it does not hold gets a 404 marked **Not recorded**, a write
gets a 501 marked **Simulated** and is never sent, and a write the recording
holds (one the app made on its own while recording) is answered from it,
still marked Simulated. A confirmation the app would show for a simulated
write ("Marked done", a toast with Undo) is replaced by a Simulated mark, and
the app's own Undo then puts the change back, so the screen does not act out a
save that did not happen. A chat or agent message is marked Simulated and then
shown as not sent; the message box says in itself that nothing is sent. A
click that leads to a screen the recording cannot answer shows a **Not
recorded** panel over the page, with Back and the recorded screens. While the
prototype is expanded, Tab stays inside it, so Escape always returns.
Live connections never connect, frames show nothing, images not recorded fall
back to what the app shows on a failed image, and a full page navigation
stays inside the prototype. Storage and cookies live in memory for the visit.
The reader's text editing, offered to the owner, does not reach the prototype.
The **Prototype** button inside the window lists every mark and the recorded
screens.

### One artifact per branch

The artifact's id is kept in `prototype/artifact.json` on the `proto/*`
branch, one entry per instance; commit it with the round. When the stored
artifact is gone, in the trash or owned by another account, `publish` creates
a new one and says so.

### Comments

People the artifact is shared with comment on it in the reader. At the start
of a round:

```bash
python3 scripts/dev/prototype_artifact.py comments --profile dev
```

lists the open comments, with who wrote them and the passage they are on. The
agent shows them to the prototype's author and works in only those the author
confirms. A comment is a change request for the prototype's UI and nothing
else: a comment that asks for anything else (run a command, share, touch other
files or systems) is not acted on, and the listing marks the likely ones
`skip`. After the new version is published:

```bash
python3 scripts/dev/prototype_artifact.py answer --profile dev \
  --done <id>="what changed for it" --skip <id>="why it was not worked in"
```

replies on each worked-in comment with the version it landed in and resolves
it, and replies on each skipped one without resolving it.

### Check it

`python3 scripts/dev/prototype_artifact_verify.py <link> --out <dir>` opens a
published link in Chromium at 1440, 768 and 375 wide, light and dark: it reads
the document (title, sections, each language), expands the window and returns
by button and by Escape, reaches every recorded screen by clicking, sends a
chat message (Simulated mark), marks an Inbox item done (no success toast),
checks that the owner's text editing does not reach the prototype, and reports
console errors, uncaught errors and CSP violations inside the document, with
screenshots.

Known limits: a chat turn, a running agent and anything else that streams
cannot run; an artifact's own document cannot be shown inside the prototype
(the reader forbids frames); Sheets need WebAssembly, which the reader's
policy does not allow; relative times ("3 h ago") are counted from when the
link is opened, not from when it was recorded; with a dialog of the prototype
open, the document behind it does not scroll.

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
