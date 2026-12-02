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

Ask for everything in the same message: "create an agent that reports churn every
week, with the Sales data". The agent is created and, in the same answer, its
schedule and the other settings you asked for are set on it, made at once or
shown as a card for your OK, following how much you let it do without asking.
A schedule without a time gets one: weekly runs on Monday at 09:00, daily at
09:00 and monthly on the 1st at 09:00, in the same time zone as any schedule you ask
for in chat (see below), and the card says so.
A monthly schedule kept in a time zone of its own (the browser's zone or a place
you named, where your admin turned that on, see below) runs on the 1st. Otherwise
the schedule is stored in UTC, and where 09:00 on the 1st is then still the previous
month in UTC (time zones more than nine hours ahead of UTC), the monthly run is on
the 2nd at 09:00 instead, and the answer names that day.
A schedule waits until the agent's connections work. When the job needs a
service you have not signed in to, or one you have no access to yet, the answer
shows a card to sign in or ask for access, and the agent gets its schedule once
you have: ask again, or pick the suggested next step. A schedule that could not
reach its services would only spend tokens every day, so {{ brand }} does not add one,
and applying its card later is refused the same way while a connection still
does not work.
When something you asked for cannot be given to it, such as data you cannot
use yourself, the agent is still created and the answer says in one line what
was left out.

Changed your mind? **Undo** on the card, or asking the agent to take it back in
the same chat, deletes the new agent. That works for 24 hours, and only while
nobody has written to the new agent, it is in no channel, it has no computer and it has not run;
after that, delete it on the agent's page.

## The new agent sets itself up

A new agent's conversation opens with its own questions: what it should do,
unless you already said, and what it should check with you before acting.
Answer the second with a click or the keys 1 to 4; S skips it and keeps the
default, "before any write, send or delete". The agent saves your answers to its
settings and asks about data or a schedule only when the job needs them.

The questions never hold up work. Ask a question or give the agent something to
do instead, and it does it right away, checking with you before any write, send
or delete until you answer; it does not save the request as its job and does not
ask the questions again. Asking it to create a new agent creates a separate one.
You can answer the questions in the opening message whenever you want.

When you already said what the agent is for and what it should check with you
before acting, it asks nothing: its conversation opens with its greeting, one
sentence on what its job is and what it works with.

Where your admin turned it on, a new agent asks no setup questions at all, whether
you made it in chat, by name on the Agents page, from Claude or with the CLI. Its conversation opens with its greeting and it is ready to use. To have it
check with you first, say so when you ask for it ("check with me before sending
anything"), or tell it later in its chat or set it on the agent's page. An agent
that was still waiting for your answers stops asking them.

## Changing an agent in chat

Ask in chat to change an agent you own: "call yourself Deal Desk", "be more
formal", "also use the Sales data", "send me the brief at 7:30". In your own
turn the change is made at once, and the chat shows what changed with an
**Undo** button. For long text such as instructions the card shows only the
lines that changed. When a scheduled run or another agent asks for a change, when
you ask from a chat with an agent someone else shared with you, or when a
change would let the agent do more (a connection signed in with your account,
a new allowed action, resuming a paused agent), nothing changes until you press
**Apply change** on the card; **Decline** drops it.

When a card adds or removes connections, knowledge or plugins and the list changed
since it was shown (say you connected another service on a card above it),
**Apply change** still works: it adds or removes only what the card shows and
keeps the rest. **Undo** likewise takes back only what that card changed, except
when the card was the one that limited the agent to chosen items (before it the
agent used everything): then Undo after a later edit of the list says the
settings changed since, and you change the list on the agent's page instead.

The agent also learns what happened to the cards it proposed in a chat: on your
next message there it knows which you applied, declined or let expire, wherever
you decided them, so it no longer calls an applied change waiting. When you
press **Apply change** or **Decline** on a card in the chat, the chat tells the
agent right away (once it has finished answering), so it carries on without
you writing again. While a card waits it says only that it waits for your
OK, never that the change is saved. When it proposed a card by mistake, it
withdraws the card itself instead of asking you to decline it: the card turns
grey and says **Withdrawn**, and nothing changes. It can withdraw only a card it
proposed in the same chat, while you are chatting with it; a change you already
applied is taken back with **Undo** instead.

When the agent adds or changes one of its schedules, the time zone it names
applies only to that schedule: every schedule it does not change keeps its own
time and time zone.

A schedule runs when nobody is watching, so the agent checks the tools its runs will use before
the schedule is saved. A tool that would otherwise ask you, such as reading your email or
calendar, is approved for the agent's runs nobody watches when the schedule is saved, and the
card lists those tools under **Will run without asking you**, with the ones that can change data
listed apart. A run may need a read the agent did not name, so when a schedule uses a connection,
every tool of that connection that only reads is approved with it (the card says "everything it
can read"); tools that change data are approved only by name. When a tool can never run without you (sending an email, sending a Slack message,
a service you are not signed in to, a tool your groups may not use), the agent tells you why and
saves nothing until you sort it out or leave that step out. **Undo** on the card reverses
the schedule change but keeps those approvals; a schedule that needs an approval the agent
does not hold yet always waits for the button on its card, at any level, and one whose
approvals the agent already holds is saved as the level says; remove them in the agent's **Unattended approvals**
section if you no longer want them. A run nobody watches is offered only the connected tools it
may use without asking, so it never stops on a tool you were not there to approve.

A schedule that adds rows to a hosted data app's tables names that app, and the same
rule holds: it is checked before the schedule is saved. The app has to be published, agent access to
data apps has to be on, and you have to be able to edit the app (owner, collaborator or admin),
otherwise the agent tells you why and saves nothing. Saving the schedule also lets the agent write to that
app's tables, a permission that is separate from reading the app. A schedule that would add that
permission always waits for the button on its card. The card lists it as **Can add rows
to the tables of** the app. **Undo** keeps that permission too; remove it under **Agents that may write
to this app's tables** in the app's Agent access.

Where your admin turned it on, a schedule you ask for in the web chat with only a
clock time ("every Monday at 9:00") uses your own time zone from your settings. If you
never chose one, it uses the time zone of the browser you are chatting from, for that
schedule only; your settings stay as they are. Name a place ("9:00 New York time") to
use another zone. The card names the zone, for example *Mondays at 09:00 Europe/Prague*,
and the schedule keeps that local time when the clocks change.

Where your admin turned it on, a change you ask for in chat follows how much you let that agent
do without asking (see [How much agents may do without asking](/documentation/agent-approvals)):

- **Always ask:** every change waits for **Apply change** on its card.
- **Everything except critical:** a change is made at once with **Undo**; a change that lets the
  agent do more waits for the card. Adding or changing a routine and changing what the agent
  checks with you before acting count as that.
- **Everything:** every change is made at once with **Undo**, routines too, except a schedule
  that needs tools approved or a data app write permission the agent does not have yet: that
  one always waits for the button on its card.

Whatever you choose, deleting the agent, letting it do more without asking you (a looser approval
level or more tools in unattended runs), sharing it with everyone and removing every limit on its
allowed actions always wait for the card. A card that changes routines is applied in your browser,
not from a terminal. Sharing an artifact from a chat with an agent someone else shared with you
also shows a card first.

Everything you can set in the agent builder you can also ask for in chat: its
status (draft or ready), instructions from an artifact, team channels, run
limits and internet access, the runtime and answer review, triggers, the connection
tools it may call (allowed actions), the tools it may use in unattended runs, who it is shared with, its spending budget,
its monthly token cap, voice calls, how much it may do without asking you, pausing or resuming it,
and making a copy, saving it as a template (not where your admin retired the agent builder) or deleting it. Sharing with more
people, a spending budget, a trigger, internet access, a higher limit or token cap, a change
to allowed actions or unattended tools and deleting always wait for **Apply change**. A new trigger's
address and secret appear once on the card after you apply it.

The agent never asks you to type a password or token in the chat. To give it
its own token for a connection, a Git token, a new agent token or a change
trigger secret, it shows a card with **Open secure form**: what you type there
goes straight to Agnes, never into the chat.

## Connecting a service from the chat

When a job needs a service such as Gmail or a CRM, your agent can offer it in the
chat. "Connect Gmail" signs you in with your own account and brings you back to the
conversation. The chat then sends "I signed in to Gmail. Please continue." for you,
so the agent carries on with the job; Undo on the card takes it back. If
you are already signed in, the card offers "Use in" the agent instead. If an admin
limited the service to other groups, "Ask an admin for access" sends your request to
the admins' Inbox; you get a notice when they decide, and can connect it then. A
service nobody has added to Agnes yet can only be added by an admin, in MCP sources.

A chat works without your admin rights, so an admin needs a service shared with
them like everyone else. For an admin the card says so and offers "Give me access",
which shares the service with you at once; if you paused Admin mode, it offers the
ordinary request instead. When the service's Member Access or tools are not set up,
no card can share it: the card links to the service in MCP sources, where you set
them up, and the agent tells you the same. If you paused Admin mode, that card
offers to resume it first.

You don't have to wait for the agent to offer it. On an agent you own, choose
**+ → Connection** in the chat box, or **Add** on the **Works with** card in the
agent's panel, and pick the service. Type a name to find one, or to ask for one
that isn't listed. The same card then shows in the chat.

## From Claude and the command line

You can also create and change agents from Claude through your Agnes connector:
ask Claude to "create an Agnes agent called Pipeline Watch". The same works on
the command line with your own token: `agnes agent create "Pipeline Watch"`,
then `agnes agent update pipeline-watch --tone friendly`. The agent is ready at
once, yours, and gets no data, plugin or connection you cannot use yourself.
You can copy an agent the same way (`agnes agent duplicate`). The budget, model,
review, sign-in and action settings stay in the web app or need a full-surface
token. An agent cannot create or change agents this way.

Where your admin turned it on, the rest of what the chat cards do works from the
command line too:

- `agnes agent settings-change list --status pending` lists the changes your
  agents proposed, `show <id>` shows one, and `confirm <id>`, `decline <id>` or
  `undo <id>` decide it. Confirming and undoing need your own full-surface
  personal token, and only for a change that does not widen what an agent may
  do; a critical change, or an undo that would widen it, is confirmed in
  {{ brand }}. Declining works with the token `agnes auth login` stores and
  from Claude.
- `agnes agent connection list <agent>` shows every service with whether you can
  use it and whether the agent does, `attach <agent> <service id>` and
  `detach <agent> <service id>` change that, and `request-access <service id>`
  asks the admins. Claude cannot attach a service to an agent.
- Admins decide access requests with `agnes admin connection-access decide <id>
  approve` (or `decline`).
