---
title: Creating an agent from chat
summary: Ask one of your agents to create a new agent for you, in your chat on the web, in Slack or in Teams.
section: Building with Agnes
order: 11
requires: agent_chat_setup
---

You can ask one of your agents to make a new agent for you in your chat with
it, on the web, in Slack or in Teams: "create an agent called Pipeline Watch that checks last
night's loads". The new agent is ready at once and yours. It can use only data,
files, plugins and connections that both you and the agent you asked can use.
If you give no name, it gets a generated one, such as "Report Ranger", which you
can change later. The answer links to the new agent's conversation. A scheduled
run, a delegated request or a shared conversation cannot create an agent.

## From Claude and the command line

You can also create and change agents from Claude through your Agnes connector:
ask Claude to "create an Agnes agent called Pipeline Watch". The same works on
the command line with your own token: `agnes agent create "Pipeline Watch"`,
then `agnes agent update pipeline-watch --tone friendly`. The agent is ready at
once, yours, and gets no data, plugin or connection you cannot use yourself.
You can copy an agent the same way (`agnes agent duplicate`). The budget, model,
review, sign-in and action settings stay in the web app or need a full-surface
token. An agent cannot create or change agents this way.
