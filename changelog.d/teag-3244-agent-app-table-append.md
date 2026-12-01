### Added
- **An agent can add rows to a hosted data app's own tables.** Writing is its own choice,
  apart from reading: under **Agents that may write to this app's tables** in the app's Agent
  access you pick the agents that may add rows (`agnes app agent-access <slug> --append-agent
  <slug>`, `append_agents` on `PUT /api/data-apps/{slug}/agent-access`, the
  `data_app_agent_access_set` tool). An agent that may only read the app stays read-only. A
  picked agent adds rows through `agnes app tables append`, the `data_app_table_append` tool or
  the REST append route, when the app is published, agent access to data apps is on, and both
  the agent's owner and the person it runs for can edit the app. Declaring and deleting tables
  stay with the app's editors. Rows are stamped `agent:<agent id>` and the audit entry names the
  agent. See [Data apps](/documentation/data-apps).
- **A schedule that adds rows to an app gets its write permission when it is saved.** The agent
  names the app's slug in `apps` when it proposes a schedule that calls `data_app_table_append`;
  the app is checked before anything is saved (published, you can edit it), and saving the
  schedule lets the agent write to that app's tables. A schedule that needs a tool approval or
  a write permission the agent does not hold yet now always waits for the button on its card,
  even at Everything except critical or Everything. The card shows it as "Can add rows to the
  tables of" the app, and Undo keeps it. See [Creating agents from
  chat](/documentation/creating-agents-from-chat).
- **A scheduled agent can publish an artifact from a file.** The `artifact_create_from_file` and
  `artifact_update_from_file` tools read an HTML or Markdown file in the agent's sandbox and publish it
  through the same routes as `agnes artifact create` and `update`, so a run nobody watches no longer stops
  on a shell approval card nothing can answer, and a large report does not have to fit in a tool argument.
  A schedule that lists them gets them approved when it is saved. See [Artifacts](/documentation/artifacts).

### Fixed
- **Saving agent access changes in the Agent access section no longer mixes up two people's
  saves.** The answer and the audit entry of `PUT /api/data-apps/{slug}/agent-access` now come
  from the request's own write, and the on/off switch and the agent list are saved together.
