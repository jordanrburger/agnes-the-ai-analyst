### Changed

- **A declined agent share now waits in the owner's Needs you, one item per agent, until they act on it.** It names the group and the admin's reason (or how many groups were declined), its pane lists every declined group with its reason and a Dismiss each, and it clears when the owner asks again or dismisses them all. A second decline for the same agent updates the same item. Approvals stay in Updates. A decline made before this release stays where it was (Updates) until something changes on that agent.
- **A recipient's About page credits a group an admin added to that admin.** "Shared with you via Marketing · added by Kristina" instead of "Shared with you by Dana", when the owner never shared it. A request the owner made and an admin approved is still the owner's share.
- `GET /api/sharing/agent/{id}` returns each decline's `group_name` alongside its `group_id`.
- The review panel's new-access line for a request that adds nothing reads "No new data or connections." instead of "Nothing new.", matching the headline.

### Fixed

- **A shared agent whose owner is deactivated is paused for new runs at every door, as the product already says.** Starting one through the Agents API (`POST /api/v1/agents/{slug}/sessions`, `/responses`), sending a new turn to an existing session (`POST /api/v1/sessions/{id}/messages`), starting a web chat or a browser voice call with it, and delegating to it now answer `403 agent_owner_deactivated` (delegation: `denied`). The same holds for an agent whose owner's account no longer exists. Before, its data and tool calls were refused but the model could still answer without them. Reading the agent, its About page, past sessions and runs, acknowledging a run, and answering an approval or question already waiting are unchanged. Web chat says "This agent is paused: its owner's account is deactivated." instead of a missing-access message.
