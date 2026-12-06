# Agent Workspace Prompt

The agent workspace prompt is the `CLAUDE.md` file written to each analyst's
workspace by `agnes init`. It gives Claude Code context about the
connected instance: available tables (RBAC-filtered), business metrics, installed
plugins, and operational rules for the analyst.

## When is CLAUDE.md written?

`agnes init` fetches `GET /api/welcome` and writes the rendered markdown
to `<workspace>/CLAUDE.md` on every run (including `--force` re-initialisation).

On **default** workspaces (no Initial Workspace Template), `agnes update` also
refreshes `CLAUDE.md` from `/api/welcome`: if the file already exists and the
server content changed, Agnes writes a `CLAUDE.md.bak.<timestamp>` backup
before overwriting (an unchanged template is a no-op). Because the SessionStart
hook runs a detached `agnes update --quiet`, an admin's prompt edit now
propagates **automatically** on the analyst's next Claude Code session — not
only on the next `agnes init`. (Initial Workspace Template workspaces get
`CLAUDE.md` from the template repo instead — see
[`initial-workspace-override.md`](initial-workspace-override.md).)

**Analysts who ran setup while CLAUDE.md generation was temporarily absent** will
have their file written on the next `agnes init` or `agnes update` run. Any
existing `CLAUDE.md` is backed up (by `agnes update`) and replaced with the
current server template.

The companion `CLAUDE.local.md` (at `.claude/CLAUDE.local.md`) is **never**
overwritten — it is the analyst's personal customisation space.

## Editing the template

Admins configure the template via:

- **Admin UI:** `/admin/workspace-prompt` (redirects to the consolidated
  `/admin/prompts` editor) — Jinja2 markdown editor with a
  placeholder cheatsheet, live preview (rendered against the calling admin's
  RBAC context), and save/reset actions.
- **REST API:**
  - `GET /api/admin/workspace-prompt-template` — returns
    `{content, default, updated_at, updated_by}`. `content` is `null` when no
    override is set; `default` is always the live rendered default.
  - `PUT /api/admin/workspace-prompt-template` with body `{"content": "..."}` —
    validates Jinja2 syntax against two stubs (authenticated user, minimal user)
    before persisting. Returns `400` on syntax errors or unknown placeholders.
  - `DELETE /api/admin/workspace-prompt-template` — clears the override; reverts
    to the rich default template from `config/claude_md_template.txt`.
  - `POST /api/admin/workspace-prompt-template/preview` with
    body `{"content": "..."}` — renders arbitrary content against the calling
    admin's live RBAC context without persisting. Used by the editor's Preview
    button.

The override lives in `system.duckdb` (table `claude_md_template`, singleton
row id=1). `DELETE` NULLs `content`; audit trail (`updated_at`, `updated_by`)
is preserved.

## Default template

The default template is `config/claude_md_template.txt` (Jinja2 markdown).
When no admin override is set, this file is rendered for every `GET /api/welcome`
request. Operators can customise it per-instance via the UI — or ship a modified
default by editing the file before deployment.

## Template language

[Jinja2](https://jinja.palletsprojects.com/) with `autoescape=False` and
`StrictUndefined`. Autoescape is off because the rendered output is markdown, not
HTML. `StrictUndefined` means any typo in a placeholder name raises an error at
PUT validation time, so the admin is notified immediately.

## Available placeholders

| Placeholder | Type | Notes |
|---|---|---|
| `instance.name` | string | `instance.name` from `instance.yaml` |
| `instance.subtitle` | string | `instance.subtitle` from `instance.yaml` |
| `instance.brand` | string | The short product name (`get_instance_brand_short()`), `Agnes` by default |
| `server.url` | string | The address the `agnes` CLI uses to reach the server. In a Docker chat sandbox it is the internal address (`AGNES_INTERNAL_URL`, e.g. `http://app:8000`), which no browser can open, so never link a person to it |
| `server.hostname` | string | Host part of `server.url` only |
| `server.public_url` | string | The instance's public URL (`PUBLIC_URL`, then `server.public_url` in `instance.yaml`, then `AGNES_BASE_URL` / `SERVER_URL`). Use it for every link shown to a person. Empty in a chat sandbox when none is set; a laptop render (`agnes init`) falls back to `server.url` |
| `sync_interval` | string | e.g. `"1h"` from `instance.yaml` |
| `data_source.type` | string | `keboola`, `bigquery`, or `local` |
| `data_source.source_types` | list[str] | Sorted distinct `source_type` values of the tables visible to the calling user. Use this (together with `data_source.type`) to gate engine-specific guidance — a multi-source instance can register e.g. BigQuery or Databricks rows while `type` stays `local` |
| `tables` | list[dict] | RBAC-filtered list of `{name, description, query_mode, source_type}` |
| `metrics.count` | int | Total metric definitions in DB |
| `metrics.categories` | list[str] | Sorted unique category names |
| `semantic_layer.has_models` | bool | `True` iff the calling user can read at least one valid semantic model |
| `semantic_layer.models` | list[dict] | RBAC-filtered `{slug, name, description, instructions}` per readable model. `instructions` is the document's top-level `ai_context.instructions` (the author's own steering, truncated to ~300 chars), empty string when the model declares none |
| `semantic_layer.cache_ttl_hours` | int | TTL `agnes pull` stamps into every rendered `semantic/<slug>/…` cache file's header |
| `graph.enabled` | bool | `True` iff the `facts` feature switch is on for this instance. Gates the "Facts — entity and relationship questions" section that steers who/what/relationship questions to `graph_search`/`graph_neighbors`/`graph_edges`/`graph_claims` before SQL or document search and says those tools list rather than total, plus one sentence in "Documents — find the folder before you search it" pointing at the graph as the fastest route to a client's folder |
| `ontology.terms` | list of strings | One `<type> (also: <names>)` entry per ontology type the calling user can read (at most 12 types, 4 other names each), empty unless the `ontology_query_map` switch is on. The shipped template renders it as the first bullet of "Rules"; an override shows it only if its author adds the bullet. Names are cut to 60 characters |
| `metric_governance.enabled` | bool | `True` iff the `metric_governance` feature switch is on for this instance. Gates the "Which definition to use first" subsection of "Metrics Workflow": an approved metric first, then a `certified` certified query, then any other registered metric with its missing or lapsed approval stated in the answer, and the agent's own SQL only when none of them covers the question |
| `cant_answer_reports.enabled` | bool | `True` iff this instance keeps app-state in Postgres, where Can't-Answer Reports can be filed. Gates the closing paragraph of "General questions — answer first, then offer to check" that tells the agent to file a Can't-Answer Report with `report_cant_answer` when the data or a definition is missing, and to tell the person it was logged |
| `how_to_talk` | str | The "How to talk" rules from `src/how_to_talk.py`, the one source the workspace prompt and every agent with its own instructions share: a "While you work" part for chats that show each message on its own, and a "Take the next step" part (do the obvious next read or check without asking unless the instructions say to check first, flag what the person would want to know, end with at most one concrete offer of a next action, never in a JSON-only or other machine-readable reply) and a "The answer" part for every reply. The shipped template renders it under `## How to talk`; a saved workspace prompt that lacks that heading and the rules' first sentence gets the section appended, like the spelling rule. Agents on a surface that delivers one message (Slack, Teams, the agent API, the Tools only runtime, team channels) get only "Take the next step" and "The answer" |
| `short_answers.enabled`, `texting_style.enabled` | bool | Retired switches, always `False`. Kept so a saved workspace prompt that still names them renders; their behavior is now `how_to_talk` |
| `mention_count.enabled` | bool | `True` iff the `collections_mention_count` feature switch is on for this instance. Gates the paragraph under "Documents" that tells the agent to count the documents mentioning a term with `collections_search` and `count_mentions` |
| `answer_card.enabled` | bool | Always `True`; kept so a saved workspace prompt that tests it still renders. The default template always has the "Answer card" section that tells the agent to declare an answer's one headline number as `kpi`, `period`, `compare` and `filter` lines in its `sources` block |
| `artifacts.enabled` | bool | `True` iff Artifacts are on for this instance (`artifacts.enabled`). With `is_sandbox`, gates the paragraph after "Offer the next step" that tells the agent to offer saving a result worth keeping as an artifact in `next_actions`, since the chat has no button for it |
| `quick_choices.enabled` | bool | Always `True`; kept so a saved workspace prompt that tests it still renders. The default template always has the "When to ask, and how to offer choices" section: ask only when the reading changes the result, at most 3 described options with the best first, at most two questions in one card, and a plan of at most 5 steps with a time estimate and what the person gets; when it can't help, one sentence why as `cant_help:` in the `sources` block and at most two next steps |
| `agent_chat_setup.enabled` | bool | `True` iff the `agent_chat_setup` feature switch is on for this instance. With `is_sandbox`, gates the "Creating agents" section: a request to create an agent, bot or assistant means a lasting agent made with `create_agent_from_conversation`, never a subagent in the session. Agents with their own instructions get the same rule appended |
| `collections.entries` | list[dict] | The document collections the calling user can reach (same filter as `GET /api/collections`: admin sees all, otherwise grants ∪ owned), as `{id, slug, name, description, source, files}`. `source` is the connected system the collection **mirrors** — `{type, type_label, connection_id, connection_name, paths, label}` for a connector-fed collection (SharePoint today), `None` for a hand-uploaded one; `label` is the one-liner every surface shows ("SharePoint · Corp · Shared Documents/00_Customers"). Sorted mirrors-first, then by file count; capped at `PROMPT_COLLECTIONS_LIMIT` (15) |
| `collections.total` | int | Uncapped count of the collections the user can reach — when it exceeds `collections.entries|length`, the shipped template says so and points at `collections_list` |
| `marketplaces` | list[dict] | RBAC-filtered `{slug, name, plugins:[{name}]}` |
| `user.id` | string | Analyst user ID |
| `user.email` | string | Analyst email |
| `user.name` | string | Analyst display name |
| `user.is_admin` | bool | Whether the user is in the Admin group |
| `user.groups` | list[str] | User's group names |
| `now` | datetime (UTC, tz-aware) | Server time at render |
| `today` | string (`YYYY-MM-DD`) | Server date |
| `is_sandbox` | bool | `True` when rendering for the ephemeral chat sandbox, `False` for a laptop workspace (`GET /api/welcome`, the default). Use this to branch wording that differs by surface — e.g. whether a saved file path is reachable by the user. |
| `data_overview.shipped` | bool | `True` only when this render is for a session whose workspace carries `.claude/rules/agnes_data.md` (switch `chat_data_overview` on, a plain solo session, at least one accessible table). A custom template should tell the agent to plan from that file only under this condition; the shipped one does. |
| `chat_icons` | list[str] | The inline icon names the web chat renders for `icon:<name>` tokens (canonical list: `src/chat_icons.py`). The shipped template's "Icons — never emoji" rule (sandbox renders only) offers the model exactly this list. |

## Example: iterating tables

```jinja2
## Available Datasets
{% for t in tables -%}
- `{{ t.name }}`{% if t.description %} — {{ t.description }}{% endif %}
{% else -%}
- _No tables registered yet._
{% endfor %}
```

## Example: conditional marketplace section

```jinja2
{% if marketplaces %}
## Plugins
{% for mp in marketplaces %}
- **{{ mp.name }}**: {{ mp.plugins | map(attribute="name") | join(", ") }}
{% endfor %}
{% endif %}
```

## Resetting to the built-in default

Click **Reset to default** in the admin UI, or call
`DELETE /api/admin/workspace-prompt-template`. The next analyst who runs
`agnes init` will receive the rich default template from
`config/claude_md_template.txt`.
