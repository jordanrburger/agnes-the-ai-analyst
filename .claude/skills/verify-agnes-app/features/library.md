# Library

A user opens the Library to see everything their agents can draw on —
knowledge (data, documents, memory, apps) and capabilities (skills, plugins,
agent templates) — and adds a row to, or removes it from, what their agents
use.

## Sub-features

- `library-list` lists Knowledge and Capabilities with counts.
- `library-add` adds a row to the caller's stack.
- `library-remove` removes it again.
- `library-show` shows one row's owner, sharing and access state.

## How to get to it (user POV)

- `/library` in the browser (`Library` in the rail); `/apps` lands on its
  apps section.
- `agnes library list|show|add|remove`.
- `GET /api/library`, with the MCP tools `library_list`/`library_show`/
  `library_add`/`library_remove` for agents.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. A fresh instance has no Knowledge rows and five built-in
  plugins under Capabilities, three of them already in the stack
  (`Agents use it: 3`).

- **List.** `cli library list` prints `Knowledge: 0   Capabilities: 5` and a
  `Plugins (5)` section; `agnes-analyst` and `agnes-operator` read
  `Add to my agents`. `curl http://127.0.0.1:9100/api/library` returns
  `counts` with `knowledge`, `capabilities` and `in_stack`.
- **Add from the CLI.** `cli library add plugin agnes-builtin/agnes-analyst`
  prints `… — your agents use this`. `cli library show plugin agnes-builtin/agnes-analyst`
  reads `Access  : Agents can use this` and `stack_count   : 1`;
  `cli library list --in-stack` lists it.
- **Add from the page.** Navigate to `http://127.0.0.1:9100/library`, click
  `generic "Capabilities"` (the tab), then click
  `button "Add to my agents: agnes-operator"`. A toast says
  `Added to your agents` and the button becomes
  `button "agnes-operator: Agents can use this. Remove"`. `cli library show
  plugin agnes-builtin/agnes-operator` reads `Agents can use this`.
- **Remove.** `cli library remove plugin agnes-builtin/agnes-operator` prints
  `… — not in your agents' stack`; `show` reads `Access  : Add to my agents`
  and `stack_count   : 0`.

- **Find a file shared on its own.** As the owner, upload two text files to a
  private collection and share one with the member's group from the file's
  page. Sign in as the member. Find the shared file under Knowledge → Files
  and open it. Search by its filename and by a word in its body with
  `GET /api/collections/search`. Search for the other file by the same two
  methods and confirm it is absent. Confirm the parent collection stays
  absent from `GET /api/collections` for the member.

## Gotchas

- The page opens on the Knowledge tab, which is empty on a fresh instance.
  The Capabilities rows are in the DOM but hidden (`find` returns them, a
  click fails as off-viewport): click the `Capabilities` tab first.
- The Browser pane may start with a 0x0 viewport; `resize_window` to
  1280x900 before clicking.
- A required grant (`agent-wallet`, `artifact-publisher`,
  `data-app-builder` for `Everyone`) is always in the stack; only an
  `available` row can be added and removed.
