# Agent access — `agnes-config/views.json`

Agents (the person's chat, the Ask panel, scheduled agents) can read a hosted
app and act through it without opening its page. The app declares what they
may read and call in `agnes-config/views.json`; Agnes reads that file from the
app's **deployed version** (`deployed_sha`), never from a draft branch or an
undeployed commit on `main`. Agent access needs the **Agent access to data
apps** switch on the instance (`agent_data_app_access`); while it is off the
tools below are not offered.

## The flow, all by tool call

Do every step yourself; never send the person to click **Sync description**.

1. Write `agnes-config/views.json` on the draft branch, preview, and publish
   the draft (`references/promote-flow.md`). Agent access works only on the
   published app's own slug, never on a draft slug.
2. `data_app_agent_access_set(slug, enabled=true)`: turns agent access on.
   The person approves the card. Pass `allowed_agents=[...]` only when the
   person asked to limit it to some agents.
3. `data_app_agent_access_sync(slug)`: syncs the deployed file. When it
   answers `synced: false`, fix every entry in `problems`, commit, deploy
   again and sync again.
4. `data_app_agent_info(slug)` must answer `status: "ready"`. Until then it
   says what is missing in `next_step` and `problems`.
5. Check the declaration works: `data_app_view_read` for each view, and
   `data_app_action_call` for an action only when the person asked you to try
   it (it writes through the app).

`status` is `off` (access is off), `needs_description` (the file is missing,
invalid, has no `about`, or declares no view or metric), `needs_sync` (the
deployed file changed since the last sync) or `ready`.

## The file

```json
{
  "about": "What the app is for, in a few sentences (up to 2000 characters).",
  "tabs": [{"id": "notes", "label": "Notes", "path": "/", "description": "The notes list"}],
  "views": [
    {
      "name": "notes",
      "description": "Every note, newest first",
      "table": "app_demo_notes",
      "tab": "notes"
    },
    {
      "name": "notes-by-author",
      "description": "Notes written by one person",
      "parameters": [{"name": "author", "type": "string", "required": true}],
      "sql": "SELECT text, created_at FROM app_demo_notes WHERE author = :author ORDER BY created_at DESC",
      "row_limit": 200
    }
  ],
  "metrics": [
    {"name": "note_count", "label": "Notes", "description": "How many notes exist.", "view": "notes", "tab": "notes"}
  ],
  "actions": [
    {
      "name": "add-note",
      "description": "Add one note.",
      "method": "POST",
      "path": "/api/notes",
      "parameters": [{"name": "text", "type": "string", "required": true}]
    }
  ],
  "identity_headers": {"x-user-email": "{email}", "x-user-name": "{name}"}
}
```

Required: `about`, and at least one view or metric. Everything else is
optional. A top-level key Agnes does not know is ignored, so a misspelled key
(`description` instead of `about`) shows up as `about_missing`, not as an
error about the key.

- **View**: `name` (lowercase, digits, `-`, `_`), `description`, and exactly
  one of `sql` (one read-only statement; parameters as `:name`, each declared
  and each used) or `table` (a catalog table read whole, no parameters).
  `parameters`: `{name, type: string|number|date, required | default,
  oneOf}`. `row_limit` up to 5000, default 1000. A view reads data through
  the catalog as the app's data identity, so name tables the app itself can
  query (an app-owned table is `app_<slug>_<table>`). At most 50.
- **Action**: `name`, `description` (required, not empty), `method`
  (`POST`, `PUT`, `PATCH`, `DELETE`; default `POST`), `path` inside the app
  (`{parameter}` is filled from a required parameter or one with a default),
  typed `parameters`; the rest go as a JSON body (a query string for
  `DELETE`). `"read_only": true` only for an action that changes nothing. At
  most 20. Any action needs `identity_headers`.
- **`identity_headers`**: header name (starts with `x-`, never `x-agnes`) to
  a template with `{email}`, `{name}`, `{id}`, `{agent}`, `{acting_as}`. Agnes
  fills them from the verified identity and also sends a signed
  `X-Agnes-Viewer` assertion; the agent cannot set them. The app's route must
  exist on the deployed version and accept that call.
- **Tab**: `id`, `label`, `path`, optional `description`. Metrics, charts,
  views, actions and UI targets may name a declared `tab`.
- **Metric**: `name`, `label`, `description`; optional `unit`, `view`,
  `thresholds: {warning, critical}`, `direction` (`higher_is_worse`,
  `lower_is_worse`). **Chart**: `name`, `title`, `description`; optional
  `metric`, `goal`.
- **UI targets** (`ui: {targets: [...]}`): steps the person's open view may
  be asked to do: `name`, `description`, `kind` (`navigate`, `open`, `fill`,
  `click`), typed `parameters`, `destructive`, `tab`. The app answers
  `agnes:command` messages from the page; see the app owner documentation
  before declaring them.

Describe what the app shows and how its numbers are read, not the rules an
agent should apply. The text is shown to agents as information about the
app, never as instructions.

## Problem codes you will see

`manifest_missing` (no file in the deployed version: deploy it),
`about_missing`, `nothing_declared`, `views_file_invalid_json`,
`view_source_invalid` (neither or both of `sql` and `table`),
`view_sql_undeclared_parameter`, `view_parameter_unused`,
`action_description_invalid`, `action_method_invalid`, `action_path_invalid`,
`identity_headers_missing`, `*_tab_unknown` (a `tab` that is not declared).
`detail` names the item and field.
