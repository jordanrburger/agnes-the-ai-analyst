# Agent profiles

A user creates a named agent with its own scope, then finds it in their agent
list, on the CLI and on the `/agents` page.

## Sub-features

- `agent-create` creates an agent from a person session.
- `agent-list` lists it with slug and model.
- `agent-page` shows it on `/agents`.

## How to get to it (user POV)

- `/agents` in the browser.
- `agnes agent list`, `agnes agent show <slug>` in a terminal.
- `POST /api/v1/agents` from a signed-in session.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. The dev user already owns one agent, slug `default`.

- **Create.** `curl -X POST http://127.0.0.1:9100/api/v1/agents -H
  'Content-Type: application/json' -d '{"name":"verify-probe","slug":"verify-probe","description":"probe"}'`.
  The response has `"slug":"verify-probe"` and the four scope modes
  `"selected"`.
- **List.** `cli agent list`. Two rows: `default` and `verify-probe`.
- **Page.** Navigate to `http://127.0.0.1:9100/agents`; `find
  "verify-probe"` returns `heading "verify-probe"`, `button "More actions for
  verify-probe"` and `link "Chat"` to `/chat?agent=verify-probe`.
- **Audit.** `cli query "SELECT action FROM agnes_audit WHERE action =
  'agent.create'"` returns one row.

## Gotchas

- `cli agent create` is refused with `HTTP 403 ... interactive_session_required`:
  creating an agent needs a person session, and the CLI holds a PAT. Use the
  page or the dev-session REST call.
- The agent cannot answer: there is no LLM. `agnes agent ask` and `agnes chat
  <slug>` need a model and are out of reach of this launch.
