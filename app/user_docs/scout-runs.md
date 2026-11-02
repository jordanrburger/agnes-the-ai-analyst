---
title: Scout Runs in {{ brand }}
summary: How an agent you own works on your Personal Knowledge Repository from its sandbox, with no password in the sandbox and one writer at a time.
section: Help and privacy
order: 18
requires: scout_runtime
---

Where your organization has turned on Scout Runs, a conversation or run of an agent you own, such as your Chief of Staff, can clone and push your repository from its sandbox. The sandbox holds no password or token: {{ brand }} serves the repository to it directly, and only to an agent you own.

- **Not in a Slack direct message.** A Slack DM reads only your notes that are not private, and a copy of the repository cannot leave notes out, so it cannot clone.
- **Only your own agent.** A conversation on someone else's agent, even one shared with you, cannot reach your repository, and neither can your agent in a conversation someone else started.
- **The conversation becomes private.** Its first use of the repository makes the conversation yours alone, exactly as a search does.
- **{{ brand }} takes the writer lease for the run.** It shows as held by `agnes` with the run's name, it is renewed while the run is going, and it is given back when the run ends, however it ends. A conversation with your agent that is not a run holds it until the conversation's sandbox stops, and for up to 20 minutes after. While it is held, your laptop's Scout skips its own run and tries later. Names starting with `agnes:` are reserved for these leases.
- **A run that crashes is not restarted** while it holds the lease. It ends, gives the lease back, and the next run carries on from what was already pushed.
- **How long a run may take** is set on the agent (`agnes agent profile set <agent> --max-run-minutes 45`), up to the limit your organization allows.

See [Your Personal Knowledge Repository](/documentation/personal-knowledge-repository) for the repository itself and its writer lease.
