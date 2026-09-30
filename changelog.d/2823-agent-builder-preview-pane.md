### Fixed
- **The agent builder's Preview pane now behaves like a conversation you can
  iterate in.** It opens with the agent's greeting; the first turn says what
  it is doing ("Saving configuration…", "Opening a session…", "Starting the
  agent…", "Thinking…", "Running *tool*…") instead of a silent wait, with a
  hint after eight seconds that the first start on an instance is the slow
  one; answers render as markdown; the text box keeps your text and cursor
  while the agent works; Stop actually stops the preview (it was wired to
  nothing); a Restart control starts a fresh session; and once you edit the
  configuration (a rename included) the pane says so and offers that restart, instead of quietly
  answering as the agent you had before the edit. Restart — and leaving or
  reloading the builder page, or pressing Stop while the session is still
  starting — archives the preview conversation left behind, so repeated restarts and reloads no longer fill the per-user
  session cap and the preview no longer refuses to start after a few of
  them. The skills builder's
  preview and the builder conversation get the same phases, markdown and
  focus behaviour. Design and decision record:
  `docs/superpowers/specs/2026-09-25-agent-builder-preview-pane-design.md`.
- **An agent now knows what it greeted with, and speaks in its configured
  tone.** A greeting that asks a question ("What's the customer's company
  name?") used to be answered into a void — the model never saw the greeting,
  so a reply like "Nike" had no context. In web chat and the builder preview
  the persona now carries the greeting the user just read; on surfaces that
  never show it (Slack, Telegram, the agent API, MCP) nothing is added. The
  builder's tone selector, which was stored and never used, now reaches the
  model on every surface. The `role` field stays what it always was — a
  one-line description for people choosing the agent — and the form, the
  builder assistant and the MCP `agent_builder_propose` tool now say so.
- **Builder replies keep their markdown.** Lists, bold and headings in an
  assistant reply on every builder page now render as written; the server
  used to flatten them to plain text before the page rendered them, so a
  streamed reply shown as a list turned into run-together lines when it
  finished.
- **The agent builder's Preview and conversation no longer lose your work
  or mislead you.** A message too long to send stays in the box when it
  cannot be attached; a failed save no longer opens a preview running the
  previous configuration; renaming a draft keeps the preview on one
  session instead of silently starting a second; and an edit made while a
  save is in flight still counts as unsaved and as a configuration change.
  A preview that is already running keeps taking messages when a save
  fails, and says the configuration changed.
- **Streamed replies stay on screen, and the text box keeps focus.** On
  the agent and skills builders the streamed answer no longer blinks back
  to "Thinking…" before the final reply appears, a click on Send or Stop
  leaves the cursor in the text box so you can keep typing, and stopping a
  turn is no longer logged as an error.
- **The `/skills` builder page renders again.** Since the named-browse-
  destinations change its "back" target was set in one template block and
  read in another, where Jinja no longer sees it, so the page's script
  received `null` and stopped before drawing anything. The value is now set
  once at template level, and a test renders the page both with and without
  `?type=` to keep it that way.

### Internal
- One markdown→HTML sanitizer for the web app:
  `app/web/static/js/components/markdown_safe.js` (`AgnesMarkdown.render`),
  moved verbatim out of `chat.js` and loaded by every builder page; the
  `.msg-body` markdown typography moved to `css/markdown.css`. The builder
  shell's composer takes one `state` (`idle` / `busy` / `locked` /
  `readonly`) instead of three overlapping flags, and the preview service's
  `phase` replaces its `busy` / `processing` pair.
