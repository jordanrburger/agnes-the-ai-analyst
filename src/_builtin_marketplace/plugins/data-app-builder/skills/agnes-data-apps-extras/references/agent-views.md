# Agent description — `agnes-config/views.json`

Every hosted app that agents should read needs this file. Without it the
**Allow agents to read this app** switch stays at `needs_description`. Always
start from the template below; do not invent the shape.

## Template

Copy it to `agnes-config/views.json`, replace every placeholder, delete what
the app does not need, commit and deploy, then press **Sync description** in the
app page's **Agents** section.

```json
{
  "about": "What the app is for, in two or three sentences.",
  "tabs": [
    {"id": "overview", "label": "Overview", "path": "/", "description": "What this tab shows."}
  ],
  "views": [
    {
      "name": "open-items",
      "description": "Items still open for one region.",
      "parameters": [{"name": "region", "type": "string", "required": true}],
      "sql": "SELECT id, amount FROM items WHERE status = 'open' AND region = :region",
      "row_limit": 500,
      "tab": "overview"
    }
  ],
  "metrics": [
    {
      "name": "open-amount",
      "label": "Open amount",
      "description": "Sum of the open items.",
      "unit": "USD",
      "view": "open-items",
      "direction": "higher_is_worse",
      "tab": "overview"
    }
  ],
  "charts": [
    {
      "name": "open-amount-trend",
      "title": "Open amount over time",
      "description": "Open amount per day.",
      "metric": "open-amount",
      "goal": "The line should stay flat or fall.",
      "tab": "overview"
    }
  ]
}
```

## Rules

- `about` (up to 2000 characters) and at least one view or metric are required;
  everything else is optional.
- Names (`name`, tab `id`): `[a-z][a-z0-9_-]{0,63}`; parameter names
  `[a-z][a-z0-9_]{0,63}`.
- A view has either one read-only `sql` statement naming its parameters as
  `:name`, or a `table` to show whole (for example an app-owned table
  `app_<slug>_<table>`). Parameter types: `string`, `number`, `date`; each is
  `required` or has a `default`; `oneOf` lists allowed values.
- `row_limit`: at most 5000, default 1000.
- A metric's `view`, a chart's `metric` and any `tab` must name something the
  file declares, or the sync is refused.
- Limits: 50 views, 20 parameters per view, 20 tabs, 50 metrics, 50 charts,
  20 actions, 30 UI targets; the file is at most 256 KiB.
- Unknown keys are refused.

## Optional: actions and UI targets

Add only when an agent must write through the app or drive its screen:

```json
{
  "actions": [
    {
      "name": "add-note",
      "description": "Add one note.",
      "method": "POST",
      "path": "/api/notes",
      "parameters": [{"name": "text", "type": "string", "required": true}]
    }
  ],
  "identity_headers": {"x-user-name": "{name}", "x-user-email": "{email}", "x-user-role": "AGENT"},
  "ui": {
    "targets": [
      {"name": "show-overview", "description": "Show the overview tab.", "kind": "navigate", "tab": "overview"}
    ]
  }
}
```

- An action needs `name`, `description`, `method` (`POST`, `PUT`, `PATCH`,
  `DELETE`), a `path` inside the app and typed `parameters`; `"read_only": true`
  only for an action that truly changes nothing. At least one
  `identity_headers` entry is required when actions exist; header names start
  with `x-`, never `x-agnes`.
- A UI target needs `name`, `description` and `kind` (`navigate`, `open`,
  `fill`, `click`); `destructive` defaults to false.

## Without the web page: chat, MCP, CLI

The web page's **Sync description** button is not the only way. In order:

1. **Write the file** into the app's repository at `agnes-config/views.json`:
   in a git checkout, commit and push; in chat or over MCP, use
   `data_app_file_put` on the draft, then `data_app_publish_draft` (or
   `data_app_deploy`). The sync reads the *deployed* file, so deploy first.
2. **Turn access on and sync** (owner or Admin only), from a terminal or a chat
   sandbox that has the CLI:

   ```bash
   agnes app agent-access <slug> --on --sync
   ```

   `--on` is needed once; `--sync` after every deploy that changes the file.
   The REST calls behind it are `PUT /api/data-apps/<slug>/agent-access`
   with `{"enabled": true}` and `POST /api/data-apps/<slug>/agent-access/sync`.
3. **Verify** with `agnes app agent-info <slug>` or the `data_app_agent_info`
   tool: `status` must be `ready`. `needs_description` means the file is
   missing, invalid or lacks `about` and a view or metric; `needs_sync` means
   a deploy changed it, so run the sync again.

MCP has tools to read the description (`data_app_agent_info`) but none to turn
access on or sync it. An agent with only MCP writes and deploys the file, then
asks the owner to press **Sync description** or run the command above; it
says so instead of reporting the app as ready.

## Check it

`agnes app agent-info <slug>` shows what agents learn from the file;
`agnes app agent-access <slug> --sync` re-reads it after a deploy. Status
`ready` means the file is valid and synced. An error names the rule that failed;
fix the file, never work around it. Full reference: the *Letting an agent read
what your app shows* section of the data apps user guide.
