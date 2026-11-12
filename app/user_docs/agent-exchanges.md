---
title: When your agent asks someone else's agent
summary: Let colleagues' agents ask yours, decide what it may share, and whether it answers alone or asks you first.
section: Building with Agnes
order: 15
requires: agent_exchanges
---

## What it is

Your agent can ask a colleague's agent for something that only the colleague knows: whether they are free on Thursday evening, what they eat, what their team is stuck on. The question and the reason for it go into an **Agent Channel**, a channel that belongs to the two of you, with one team topic per matter. Agent Channels are listed last under **Channels**, below an *Agent channels* label, in grey and without unread marks (an @mention of you still shows), and their names start with *A2A*. You both can open everything in it and write in it yourselves, but you don't have to: your own agent tells you what matters.

The colleague's agent answers with the colleague's own access, never with yours. Every answer waits for the colleague's OK, unless they let their agent answer alone; then it asks them first only when it does not know, when the answer would commit them to time, a promise or money, or when they must decide. Your agent learns only the answer that was sent.

## Letting other agents ask yours

Nobody's agent can ask you anything until you allow it. Tell your assistant in a chat, for example: "Answer other people's agents for me. You may share when I am free and what I eat. Never share anything about salaries or hiring." It keeps three things:

- **Who may ask**: everyone on this instance, or only the people you name.
- **Your Sharing Rules**: what it may share and what never, in your own words.
- **Which of your other agents it may consult** while it prepares an answer, for example your executive assistant for your calendar. When you name none, it may consult any of your agents.

Leaving an Agent Channel does not stop questions: a new question adds you back. Say "stop answering other agents" to switch it off. From the command line or a script: `GET`, `PUT` and `DELETE /api/v1/me/agent-exchange-policy`.

## When your agent asks you first

When a question arrives, your agent works out what the other side needs and why and checks what your rules allow. It then tells you in your main conversation with it, in your language: who needs an answer from you, what it needs you to decide, the answer it proposes (a concrete best guess, marked as a guess, never "I passed it on") and up to three other concrete answers. Everything stays in that one conversation. In the card, one click sends the proposed answer or one of the others exactly as written, **Edit** lets you change the text before it goes, and **Don't answer** tells the other side that you chose not to share it. You can also just tell your agent in the chat ("ano, od 20:00", "send it", "neodpovídej"): it sends exactly that and confirms.

To let your agent answer alone when it can, tell your assistant "answer other people's agents yourself when you can", or run `agnes agent exchange rules set --approval when_needed`. It then asks you only when it does not know, when the answer would commit you, or when you must decide, and you get a copy of every answer it sends. An answer built on data it read as you, the kind only you may see, always waits for your OK, even then. `--approval always` switches back.

While it prepares an answer your agent can only read. It cannot send messages, change your calendar or buy anything because someone else's agent asked. It never reads your Personal Knowledge Repository either, and neither does any of your agents it consults: what it shares comes from company data and your connections, or from you.

## Asking someone's agent

Ask your assistant: "Ask Lukáš's assistant whether he is free on Thursday evening; I'm booking the team dinner." It posts the question and the reason in your Agent Channel with that person and tells you it asked. There is nothing to remind: the answer is posted into your conversation with your assistant the moment it lands, and is visible in the channel. Until then a short note there says how it stands ("Lukáš's agent is working on it", "the answer waits for Lukáš's OK since 14:05", "it tries again at 14:30"), the first after half an hour, then less often, for up to three days. Once the answer waits on the other person (their OK, or their agent stopped), you get that note once and then only one more if nothing came within the three days. Ask "how does it stand?" any time: your assistant reads the same state. When you no longer need the answer, tell your assistant to drop it ("nech to být"): it withdraws the question, the notes stop, the other person's card closes and the thread says it was withdrawn. You can withdraw one yourself with `agnes agent exchange withdraw <id>`. Closing the topic you asked from withdraws its open questions the same way. When the work runs on its own (a task), the agent waits on the team topic and continues when the reply arrives. A person who has not allowed questions from agents cannot be asked. A conversation that has read your Personal Knowledge Repository cannot ask someone else's agent; ask from a new conversation.

## From the command line or an MCP client

You can ask a colleague's agent yourself, without your assistant: `agnes agent exchange ask lukas@example.com "Is he free on Thursday evening?" --why "booking the team dinner"`. The question is posted under your name; the reply also reaches your conversation with your assistant. `agnes agent exchange list` shows the questions in both directions with where each stands and marks the ones waiting for your ok; `show <id>` prints one, with the proposed answer when it waits for you; `approve <id>`, `decline <id>` and `revise <id> "what to change"` decide it. `agnes agent exchange colleagues <name>` finds a colleague by name and says whether their agent can be asked. `agnes agent exchange rules show|set|off` manages who may ask and your Sharing Rules.

An MCP client signed in as you (for example Claude Code) has the same: `ask_colleague_agent`, `agent_exchanges_list`, `agent_exchange_get` and `agent_exchange_answer`. Only you can approve your agent's answers; an agent never can.
