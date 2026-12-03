# Route inventory of the demo world

Every main page, the data it reads and where `seed-demo.sh` puts that data.
States that need certain data, and those not covered yet: [`states.md`](states.md).
"API" means the record is created through the product's own REST endpoint as
the admin; "repository" means no endpoint creates it, so the seed writes it
through the Postgres repository the product itself uses (named). Names in
`code` are the stable keys in [`world.json`](world.json).

| Route | Data it needs | Where the demo world provides it |
|---|---|---|
| `/home` | `/api/home`, `/api/me/home-stats`, `/api/me/onboarding-status` | Derived from everything below; nothing of its own |
| `/dashboard` | `/api/me/home/*`, `/api/v1/agent-runs/recent`, `/api/v1/agent-schedules`, `/api/notifications`, `/api/artifacts` | Runs, schedules, inbox and artifacts below; switch `features.home_dashboard_enabled` |
| `/chat`, `/chat?session=<id>` | `/api/chat/sessions`, `/api/chat/sessions/{id}/messages` | Repository (`chat_session_repo`, `chat_message_repo`): `demo-chat-revenue-table` (Markdown table), `demo-chat-web-chart` (`flint` chart, drawn in the new look: add `?look=next`), `demo-chat-returns`; backdated to their `ago` |
| `/chats` | `/api/chat/overview` | The three stored chats above; `demo-chat-revenue-table` pinned through the API (`PUT /api/chat/sessions/{id}/pin`) |
| `/artifacts` | `/api/artifacts`, `/api/artifacts/facets` | API (`POST /api/artifacts`, `PUT …/tags`): 10 artifacts, Markdown, HTML and a Space, tags `finance`, `marketing`, `operations`, …; the admin's unpublished work below |
| "N unpublished" on `/artifacts` (a popover under `?look=next`, a section above the list in today's look) | `/api/artifacts/working-copies` | API: a never-published draft (`POST /api/artifacts/working-copies`, `PUT …/{id}`), unpublished changes to the Markdown artifact with the 98-character title (the same two calls with `artifact_id`), unpublished changes to the HTML artifact `Regional stock levels` (`POST /api/artifacts/{id}/edits` with `to: working_copy`); switches `features.artifact_web_editor`, `artifact_agnes_panel`, `artifact_viewer`, `artifact_content_and_design_separation` |
| `/artifacts/<id>` | `/api/artifacts/{id}`, `…/versions`, `…/comments`, `…/space-members` | API: versions through `POST …/versions` (1 to 3 each); comment threads by the admin through `POST …/comments`, `…/replies`, `PATCH …` (open, addressed, dismissed); threads and replies by invented people through `ArtifactsService.create_comment` / `reply`, because in dev mode the API can only act as the admin |
| Space `Lindenbrook planning hub` | `/api/artifacts/{id}/space-members` | API (`PUT …/space`, `PUT …/space-members/{id}`); switch `features.artifact_knowledge_spaces` |
| `/agents`, `/agents?open=<slug>` | `/api/v1/agents/index`, `/api/v1/agents/{slug}/runs`, `…/runs/{run}`, `…/transcript` | Agents and schedules through the API (`POST /api/v1/agents`, `POST …/schedules`); runs through the repository (`agent_runs_repo().open_run/mark_running/close_run`): succeeded with report cards, failed, needs you (`needs_input`, `needs_attention`), running too long (`demo-run-stock-2`, schedule-triggered, started 3 h ago, still `running`); transcripts as a chat session per run |
| `/agents?view=scheduled` (`/agents/schedules` redirects here) | `/api/v1/agent-schedules` | The four schedules above. Seeded schedules never fire: the scheduler is not started |
| `/inbox` | `/api/notifications`, `/api/notifications/unread-count` | Needs you: repository (`notifications_inbox_repo().add`) for `agent_task_failed`, `agent_question`, `knowledge_report`, plus the app's own attention items for the runs; Updates: a real `artifact_mention` from Ines's comment; `seed-demo.sh --many inbox` adds 120 updates (repository, `artifact_watch`) for "99+" and **Load more**, `--remove-many inbox` deletes them through `DELETE /api/notifications/{id}` |
| `/library`, `/catalog` (→ `/library?scope=available`) | `/api/library/page`, `/api/catalog/*` | API: data packages `lb-sales`, `lb-marketing`, `lb-finance` (`POST /api/admin/data-packages`, group grants), six tables (`POST /api/admin/register-table`, `POST …/data-packages/{id}/tables`). The tables have no data behind them: a query on them fails |
| `/knowledge/memory` | `/api/knowledge/memory-items` | Repository (`memory_items_repo().create_item`, no create endpoint exists) in two domains made through the API (`POST /api/admin/memory-domains`); switches `features.knowledge_enabled`, `corporate_memory_v2.enabled` |
| `/knowledge/definitions` | `/api/glossary` | Repository (`glossary_repo().create`, no create endpoint exists): three terms |
| `/people` | `/api/directory/*` | Users through the API (`POST /api/users`); switches `features.people`, `features.directory`. No reporting lines or units: the directory import is out of scope, so the chart shows the people without managers |
| `/admin/users` | `/api/users` | Seven invented people plus the admin; Rosa Feld is deactivated through the API (`POST /api/users/{id}/deactivate`) |
| `/admin/access` (`/admin/groups` redirects here) | `/api/admin/groups` | API: six groups with members (`POST /api/admin/groups`, `…/members`) |
| `/admin/data-packages` | `/api/admin/data-packages` | The three packages above |

Not seeded, and why:

- `/workflows`: needs the `agent_workflows` switch and a workflow definition; out of this package's scope.
- `/apps`: the `data_apps` switch is read from the environment only
  (`AGNES_DATA_APPS_ENABLED`), and an app needs the apps runner.
- A live chat turn: needs the Docker provider and an LLM key; the scripted
  engine was removed in PR #8454. The stored chats are what the demo world
  offers.

Switches the seed turns on, through the admin overlay
(`POST /api/admin/server-config`, kept in the run's state until reset):
`features.knowledge_enabled`, `features.people`, `features.directory`,
`features.home_dashboard_enabled`, `features.artifact_knowledge_spaces`,
`corporate_memory_v2.enabled`, `features.artifact_web_editor`,
`features.artifact_agnes_panel`, `features.artifact_viewer`,
`features.artifact_content_and_design_separation` (the working copies behind
"N unpublished"), and `features.new_look=preview` (today's look
stays the default; `?look=next` switches one browser).
