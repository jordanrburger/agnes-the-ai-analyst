### Fixed
- **`/how-it-works#connect` can now finish an install on its own.** It is the
  one install surface in the navigation, but it had no way to put a login token
  on the machine: its `Set up a new Claude Code` button minted a 90-day PAT and
  then rendered the setup script through a one-argument renderer with the token
  as a second argument, which JavaScript silently discards. Every click burned a
  live credential the user never received, handed over a script with no login in
  it, and the script's own pre-check then stopped for a missing
  `~/.agnes/token` — pointing the reader at `/home`, a page no template links to
  (#2328). The CLI tab now leads with the credential step ported from `/home`:
  one click mints the token and copies an OS-appropriate line that writes it to
  `~/.agnes/token` (and launches Claude in auto mode where the operator has not
  hidden it), masked on screen and never written into the DOM. The page consumes
  the shared `_claude_setup_cta.jinja` flow instead of its local fork, so the two
  surfaces can no longer drift, and the copy that promised a token in the
  clipboard now says what each button actually does.
- **A missing login token no longer sends the reader to a page nothing links
  to.** The install prompt's own pre-check pointed at `{server_url}/home step
  4` when `~/.agnes/token` was absent — `/home` has no inbound link from any
  template, so the recovery path dead-ended exactly where the install did
  (#2328). The pre-check itself is gone (`agnes onboard` resolves sign-in
  itself, falling back to an interactive browser login when nothing is saved
  yet — see the "drop the bash token pre-check" entry below), so there is no
  longer a dead-end pointer to fix.
- **Setting up a second machine no longer means marking yourself
  offboarded.** `/home` hides its whole install hero once `onboarded` flips,
  which used to take the login-token step with it — the documented recovery
  was `/setup`'s advice to press "Mark me as offboarded" and bring the setup
  screen back. The guide's copy of the step does not branch on `onboarded`, so
  `/home`'s post-onboarding strip and `/setup` both point there instead, and
  offboarding goes back to meaning what it says (a wiped workspace on this
  machine).
- **`/setup` stops teaching a credential the install script does not read.**
  Its token step offered `export AGNES_TOKEN=<token>`, shell-scoped, while the
  script it hands out three lines earlier reads `~/.agnes/token` — two valid
  mechanisms for one job, with the page in the navigation teaching the wrong
  one. The export is now labelled as the one-off/CI path it is, and the Claude
  Code path points at the guide's one-click step.

### Changed
- **The install steps say what to do before they explain how they work.** The
  two-step copy on `/how-it-works#connect` ran to 379 words of mechanism —
  90-day PATs, `~/.agnes/token`, session transcripts, what the CLI is for —
  in front of a reader whose next action is "paste this in a terminal". Steps
  are now named for their outcome ("Sign this machine in", "Let Claude finish
  the setup"), the mechanism moved into a collapsed *What this command does*,
  and the visible copy is down to ~90 words per step. No behaviour change.

- **`/mcp-connect` looks like the section that links to it.** The token
  fallback the connect section points at rendered its CTA in the app's sky
  blue while every other connect surface (`.cbn-cta`, `.aic-flow`) carries the
  Agnes green, so a reader who followed the link landed on what looked like
  another product's page. It joins that scoped brand override in
  `paper-skin.css`, its buttons go through `ds.button` instead of hand-written
  `btn btn-primary` / `btn-secondary btn-sm`, and the four inline `style=`
  attributes in its body moved into `head_extra` classes per the page-shell
  contract. The snippets section hides via `hidden` rather than an inline
  `display:none`.
- **`/mcp-connect` uses the plain page head, not the hero card.** Its body is
  two panels, so the hero put a card above the cards — the case
  `_page_hero.html` reserves for a destination that has to introduce itself,
  not a page you came to in order to do one thing. It now renders the 22px /
  13px head `/library`, `/agents` and `/chats` share.
- **`/mcp-connect` says it once instead of four times.** "Click below to
  create a Personal Access Token" sat above a button labelled *Generate
  connector token* under a panel titled *Generate connector token*, and the
  copy-it-now caution appeared in the lede, a warning banner and the status
  line. The panel is now *Get your token*, the caution is stated once where it
  applies, and the Claude Code tab drops its Authorization-header aside. The
  button keeps its label — a shipped workspace skill
  (`connect-this-tool/SKILL.md`) tells analysts to click it by name.
- **The OS switch's promise now holds for every command on the tab.** With
  Windows selected, the "run it manually" fold still handed out
  `curl -fsSL …/cli/install.sh | bash` under a label reading PowerShell —
  there is no `/cli/install.ps1` to offer, so the honest fix was to say what
  is true on Windows (install `uv`, then let step 2 do it) rather than invent
  an untested one-liner. Per-platform content now rides the same switch via
  `[data-os-only]`. The lede also stopped claiming there is "nothing to type
  by hand" when step 3 has you type `/exit`.
- **The setup steps are written for the analyst who has never opened a
  terminal.** They said "sign this machine in" (machines don't sign in, and
  the reader is already signed in to the page they're reading), "paste it into
  your terminal from the folder you want Agnes to live in" (you paste INTO a
  window, not FROM a folder, and nothing said why a website needs a folder on
  your laptop), "contains your login", "installs the agnes CLI", and never
  once said *press Enter*. The worst gap was unstated: after step 1, Claude is
  running INSIDE the terminal window, so step 2's "paste it into Claude" and
  step 1's "paste it into your terminal" mean the same window and two
  different listeners — now spelled out in both steps. Step 3 said "back in
  your terminal" for a command that cannot run while Claude has the prompt;
  it now tells you to leave Claude with `/exit` first.
- **The setup tab has a visual hierarchy: intro, side door, sequence.** Every
  boundary on it measured the same 38px — a 24px flex gap plus a 14px
  adjacent-card margin — so the intro, the beginner aside and the three steps
  were all equally far apart, which is no hierarchy at all. The steps now read
  as one sequence (hairline, equal air either side), the intro sits tight to
  the OS control it owns, and the aside's collapsed card went from 121px of
  padding and prose to a 56px row: title, "3 steps · ~5 min", chevron, with
  the description revealed on open and its title dropped to 15px so it stops
  competing with the steps it precedes. Under 640px the cost hint hides rather
  than squeeze the title onto three lines.
- **The CLI setup is three steps in the order people actually do them, and
  the OS is asked once.** The prerequisite ("you need Claude Code") pointed
  DOWN at a walkthrough below both steps, so a beginner walked the page
  backwards; it is now a collapsed card above step 1. The OS was asked twice
  — once per step, each with its own default of macOS — so a Windows reader
  could answer in one place and still copy a bash line from the other; there
  is now one labelled switch above the first command, pre-set from the
  browser and remembered, driving every command on the tab. "Check it worked"
  was a sub-block inside step 2, burying the only signal that setup is
  finished; it is step 3. And the masked login line — the largest, scariest,
  literally unreadable element in step 1 — moved into "See the command, and
  what it does", which is safe because `activeOsPanel()` picks the shape by
  the `hidden` attribute rather than visibility.
- **The install steps sit on one left edge, in the order you act in.** Step 1
  put twenty masked bullet characters above the control that makes them real,
  and every control below the heading was indented 34px into an icon gutter
  whose mark had no label to sit beside (a person glyph next to a button
  carrying the same glyph). The steps now read heading → button → caveat →
  the command, all flush; the OS switch is bound to the code block it
  switches instead of floating between the caveat and the terminal; the
  terminal's "terminal / PowerShell" bar is gone, since the tab above it says
  which shell; and the beginner walkthrough's summary no longer indents its
  title 47px right of its own body. `.aic-sub`'s icon gutter stays where it
  earns its keep — the MCP tab, where three sibling sub-steps each have a
  title beside the mark.

### Internal
- `home_page`'s comment claimed the post-onboarding `/home` keeps the install
  steps visible; `{% if not onboarded %}` hides them, and #2328 flagged the
  contradiction. Corrected, with the second-machine answer named. Two other
  stale pointers at "/home step 4" (the install-prompt placeholder guard's
  docstring, `docs/CONFIGURATION.md`) now name the step rather than the page.
  Verified while auditing #2328's parked items: `/setup`'s "Mark me as
  offboarded" wording matches `/home`'s actual button label — the suspected
  copy drift does not exist.

