---
title: The agent panel
summary: A side panel that shows one agent, what it can reach and who owns it, opened from the agent's name in a conversation or from its card in Agents.
section: Building with {{ brand }}
order: 13
requires: agent_panel
---

## Opening the agent panel

Choose the **Agent panel** icon next to the agent's name in the conversation header (the name itself works too), or the conversation menu item **Agent panel**, to open the agent panel beside the conversation. You can also open it without a conversation, from the menu of an agent's card in [Agents](/agents). Its **About** tab shows what the agent does, who owns it and what it can reach. What you see depends on your relation to the agent:

- If it is your agent, the panel is where you set it up. **About** edits its name, what it's for, what it is responsible for and its instructions. **Works with** adds data or files, a skill or plugin, or a connection (adding one narrows only that kind: an agent that uses all your data keeps its connections, memory and plugins, and an agent that already uses all your data or plugins offers no Add for them), lists its Git access and has the **Admin tools** switch. To take a connection away from the agent, open **⋯** next to it and pick **Remove…**. A connection an admin has deleted shows as **Deleted connection**; the agent can't use it, and **Remove…** takes it off the list. The agent's open conversation loses a removed connection's tools at your next message. An agent that uses all your connections has no **Remove…**: it gets every connection you may use. A connection marked **not connected** or **sign-in expired** opens its sign-in card in the conversation when you click it, the same card the agent shows when you ask it about that connection; once you sign in, the agent tells you what it can do with it. Changed your mind? The × in the card's corner folds it into one line, and clicking that line opens the card again. Your browser remembers this for that one card, so the agent may still ask again later and another browser shows the card open. **When it runs** adds, edits, pauses, runs and deletes a schedule and lists its triggers, each with its address and **Copy**. **Where you reach it** turns team channels and voice calls on or off, and **Where it belongs** says who the agent answers to. The rest you change by asking the agent in its chat (see [Creating and setting up an agent](/documentation/agents#creating-and-setting-up-an-agent)). **About** also names the team channels you belong to with it; any other channels are only counted. For Artifact updates the panel header has an **Agent settings** button that opens its settings page. Nobody an agent is shared with can edit it.
- If it is your agent, a **Schedules** tab lists the agent's schedules with their cadence and next run. Each schedule shows its last run with its outcome and a **View result** link to the conversation the run produced. Switch a schedule on or off and choose **Run now** there: the row then shows the run as queued, running and finished, and its result is in the run's own conversation, not in your main chat; adding or editing a schedule is in **When it runs** and in `agnes agent schedule`. Nobody an agent is shared with sees its schedules.
- Where standing instructions are turned on, an **Instructions** tab holds your own instructions for this agent: add, edit and remove them, undo a change, and, for the agent's owner, share one with everyone who uses the agent or stop sharing it. A shared instruction shows when its shared wording is older than yours. They are not used in team channels.
- If the agent was shared with you, you see its details and what it can reach, and nothing of the owner's schedules, notes or other people's activity.
- If you only know the agent from a team channel, there is no panel: being in the channel does not give you the agent itself.
- An admin sees what admins can already inspect, and nothing more.

## Workflows that use the agent

When an active workflow has a step that uses this agent, the About card says so before you edit: it names the workflows and says an edit stops them until they are activated again. After an edit it lists the workflows that stopped, each with a link to open it and activate it again. Workflows you cannot open are counted, not named.
