---
title: Creating an agent from chat
summary: Ask one of your agents to create a new agent for you, in your chat on the web, in Slack or in Teams.
section: Building with Agnes
order: 11
requires: agent_chat_setup
---

You can ask one of your agents to make a new agent for you in your chat with
it, on the web, in Slack or in Teams: "create an agent called Pipeline Watch that checks last
night's loads", "make me a bot that summarises new invoices" or "I need an assistant for
my weekly report". The new agent is created at once, without asking you to approve it, and
it is yours. It can use only data, files, plugins and connections that both you and the
agent you asked can use. If you give no name, it is named after what you said it is for,
such as "Invoice Summariser"; only when you say nothing about it does it get a generated
name, such as "Report Ranger". You can rename it later. The answer names the new agent
with a link to its conversation, and the card below the answer opens the agent's page. A scheduled run, a delegated
request or a shared conversation cannot create an agent.

## Connecting a service from the chat

When a job needs a service such as Gmail or a CRM, your agent can offer it in the
chat. "Connect Gmail" signs you in with your own account and brings you back to the
conversation, and the agent uses it right away; Undo on the card takes it back. If
you are already signed in, the card offers "Use in" the agent instead. If an admin
limited the service to other groups, "Ask an admin for access" sends your request to
the admins' Inbox; you get a notice when they decide, and can connect it then. A
service nobody has added to Agnes yet can only be added by an admin, in MCP sources.

## From Claude and the command line

You can also create and change agents from Claude through your Agnes connector:
ask Claude to "create an Agnes agent called Pipeline Watch". The same works on
the command line with your own token: `agnes agent create "Pipeline Watch"`,
then `agnes agent update pipeline-watch --tone friendly`. The agent is ready at
once, yours, and gets no data, plugin or connection you cannot use yourself.
You can copy an agent the same way (`agnes agent duplicate`). The budget, model,
review, sign-in and action settings stay in the web app or need a full-surface
token. An agent cannot create or change agents this way.
