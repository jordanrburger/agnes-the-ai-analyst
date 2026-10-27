---
title: When your agent hands work to another of your agents
summary: Your agent can give a job to another of your agents and carry on; the result comes back into the same conversation.
section: Building with Agnes
order: 16
requires: agent_handoffs
---

## What it is

You can ask one of your agents to have another of your agents do something, for example "ask my data agent to prepare the weekly numbers". Your agent hands the job over and carries on with you. The other agent works on it in the background, with your access, as if you had asked it yourself. When it is done, its result appears in the conversation where you asked, introduced as "Data agent finished what I handed it". You do not need to remind anyone or check back.

This works only between your own agents. Agents of other people are asked through an Agent Channel instead; see [When your agent asks someone else's agent](/documentation/agent-exchanges).

## Where you see it

- **In your conversation:** right after the handoff your agent says which agent got the job. When it is done, the result is posted there. If it could not be done, you see that too.
- **When your agent works on its own** (a routine or a task): the result is posted into your conversation with that agent; the routine itself does not wait for it.
- **From a team channel:** only you can ask your agent to hand work to your other agents. If someone else in the channel asks, your agent says it cannot, and the result of a handoff you started there goes to your private conversation with your agent, not to the channel.

Ask your agent "how is the work you handed off going?" at any time; it reads the same state.

## Limits

An agent can have a few handoffs open at once and a limited number per day, and work that was handed to an agent cannot be handed on again. Each agent's monthly token budget still applies. Your admin sets the limits.
