### Added

- Your personal artifact agent now sends one daily digest at your local time (08:00 by default, in your time zone): what it parked for you and a count of the changes it judged not worth a message. It needs no model call, entries are rechecked against what you can read each time you open them, and it is turned off instance-wide with the `personal_agent_digest` switch.
- A new page, Your artifact agent (`/me/personal-agent`, in the account menu), shows the agent's state and month spend, your rules, its latest wakes, your digests and its settings, and lets you report a change it should have told you about: `POST /api/me/personal-agent/missed`, `agnes personal-agent digests|missed` and the `personal_agent_digests` and `personal_agent_report_missed` MCP tools.
- Your agent can offer a draft request for heavier work as a prefilled chat; nothing runs until you send it.

### Fixed

- A personal agent notification left half-delivered by a crash is now completed: the inbox entry is reconciled by its stable key and each destination (Agnes, Slack, Telegram) resumes on its own.
