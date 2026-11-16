---
title: When your agent hands work to another of your agents
summary: Your agent can give a job to another of your agents and carry on; the result comes back into the conversation, or from an ordinary chat into your conversation with that agent.
section: Building with Agnes
order: 16
requires: agent_handoffs
---

## What it is

You can ask one of your agents to have another of your agents do something, for example "ask my data agent to prepare the weekly numbers". Your agent hands the job over and carries on with you. The other agent works on it in the background, with your access, as if you had asked it yourself. When it is done, its result appears in the conversation where you asked, introduced as "Data agent finished what I handed it". If you asked in an ordinary chat, it appears in your conversation with the agent that handed it on, and your agent links you there. You do not need to remind anyone or check back.

Without agent chains this works only between your own agents; with them, also with agents someone shared with you (see below). A question to another person's agent goes through an Agent Channel instead; see [When your agent asks someone else's agent](/documentation/agent-exchanges).

## Where you see it

- **In your conversation:** right after the handoff your agent says which agent got the job. When it is done, the result is posted there. If it could not be done, you see that too.
- **With @:** where agent chains are on, type `@` in a chat and pick an agent under **Agents**, then write the request. Your agent hands the rest of the message to that agent and says so in one line; the result comes back as for any handoff. The first handoff to a new agent asks you to allow it, as above. The agent you are talking to is not on that list. A handoff that would loop back to an agent already working on it, or a mention of the agent itself, gets a warning instead.
- **From an ordinary chat:** the result, and the card that asks you to allow a new pair of agents, go to your conversation with the agent that handed the work on. Your agent tells you so in the chat, with a link to that conversation.
- **When your agent works on its own** (a routine or a task): the task waits for the other agent and continues by itself once the result is in. Meanwhile its run shows **Waiting** on the Agents page.
- **From a team channel:** only you can ask your agent to hand work to your other agents. If someone else in the channel asks, your agent says it cannot, and the result of a handoff you started there goes to your private conversation with your agent, not to the channel.

Ask your agent "how is the work you handed off going?" at any time; it reads the same state. From a terminal, `agnes agent exchange handoffs` lists the work your agents handed to one another and where each stands.

## When work passes through several agents

Where your admin turned on agent chains, your agent can also hand work to an agent someone shared with you, and an agent that got work can hand part of it on. For example, Pipeline Watch hands a deal to Deal Desk, and Deal Desk asks Finance Desk to check the pricing.

- **You allow each pair once.** The first time one agent wants to hand work to another, the conversation shows "Allow Pipeline Watch to message Deal Desk?". Choose **Allow** and the work starts; after that, Pipeline Watch hands work to Deal Desk without asking. An agent runs at most a few handed-off pieces of work at once (three unless your admin changed it): when it is at that limit, **Allow** says so and works once some of it finishes. A request you leave unanswered stops holding a place after its wait time (12 hours unless your admin changed it). Choose **Don't allow** and nothing is handed over.
- **You see the whole chain on one line**, such as "Pipeline Watch → Deal Desk → Finance Desk", with where it stands. Each agent you can open is a link; an agent you can't open shows its name only.
- **Stop stops everything.** **Stop** on that line stops every agent still working in the chain, and the conversation says what was stopped.
- **No loops.** An agent cannot hand work back to an agent already in the chain, and a chain has a limited number of agents.
- **Details are in the agent panel.** Open the agent panel and choose **Handoffs** to see each step: who handed what to whom, when, and how it ended.
- **From a terminal or Claude.** Where your admin turned this on, `agnes agent handoff chains` lists your chains with every step, `agnes agent handoff stop <chain>` stops one, and `agnes agent handoff allow <step>` or `deny <step>` answers a pair that waits for you. Allowing from the terminal needs your own full-surface personal token. In Claude, ask to see or stop your chains, or to refuse a waiting handoff; allowing is done on the card or in the terminal, never by Claude.

Asking a question of one of your own agents works the same way: the answer is the result of the handoff. A question to someone else's agent goes through an Agent Channel instead; see [When your agent asks someone else's agent](/documentation/agent-exchanges).

## Limits

An agent can have a few handoffs open at once and a limited number per day. Without agent chains, work that was handed to an agent cannot be handed on again. Each agent's monthly token budget still applies. Your admin sets the limits.
