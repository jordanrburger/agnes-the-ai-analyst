---
title: Your agent
summary: Every person has one agent of their own, their Default agent, that works for them with their own context, connections and memory, and answers what they ask from the CLI, Claude Code or chat.
section: Building with Agnes
order: 14
requires: chief_of_staff
---

## What it is

Your Default agent is the agent every chat starts with, and it works for you. There is exactly one and it is bound to you. It works as you: with your data access, the accounts you connected and your memory. It is shown as **{{ brand }}**. You cannot delete it or share it, and it is not listed on the [Agents](/agents) page, which lists your AI colleagues.

If you had a separate personal agent, or a separate agent for artifact updates, {{ brand }} merges it into your default agent the first time you sign in or ask for it after the update, once: its conversations move to your chat history, its notes to [My memory](/settings/memory), its schedules to {{ brand }}'s panel, and instructions you had written for it become one Standing Instruction. Its open tasks and saved credentials keep working on your default agent. How much it may do without asking is not carried over: your default agent keeps its own approval level. Webhooks registered for the old agent are turned off, and its agent keys stop working. Artifact updates and your daily digest keep arriving. You change those settings on [your personal agent settings](/me/artifact-updates). The merge is not undone if your admin later turns this off.

## Your home conversation

One conversation is pinned at the top of your chat list: your home conversation. Your morning brief and other schedule results, updates from the artifacts you follow, the daily digest and questions handed over to you arrive there. If you had a conversation with a separate personal agent, it becomes your home conversation.

After you sign in, {{ brand }} opens your home conversation, unless your admin chose another start page.

## Set it up in a conversation

Open your home conversation in [chat](/chat). In your first conversation it offers to set itself up; later, say "set yourself up" or "run setup again" whenever you want to change something. It takes one topic at a time, and you can skip any of them:

- **Your accounts.** It lists the accounts you have not connected yet as links. Open a link, sign in in your browser and come back; it checks which accounts work now. It never asks for a password or a token in the chat. You can also connect accounts on [Settings › Connections](/settings/connections).
- **Tone and priorities.** How it should sound and what matters most to you, in order.
- **Who you are.** Your role, your team and the people you work with, which it keeps in its memory.
- **Morning brief.** Whether it sends you a brief every morning, and at what time. While your time zone is still UTC, it asks where you live and links your [personal agent settings](/me/artifact-updates), where you set your time zone.
- **Standing Instructions.** Anything it must always or never do.

It changes its own setup when you ask ("be shorter", "send the brief at 7:30"), and "undo that" takes the last change back. It can also plan its own follow-ups ("I check again tomorrow at 9").

## Tell it about you

At the start of every conversation it reads an **About you** section that you write: your role and team, what you are responsible for, your current projects, the people you work with and how you want answers written. Until you write one, it learns from the conversation and its memory.

Your laptop already holds a lot about how you work: your Claude Code sessions, your `CLAUDE.md` files, Claude Code's memory and your notes. Claude Code can give the useful parts to your agent, so it does not ask you again. Ask Claude Code: "run `agnes my-agent import-guide` and follow it". It reads the files and the sessions of the last 30 days, drafts an About you section and short notes, and shows you the whole list. It sends nothing before you choose which items go, and it never sends passwords, tokens, keys or whole files. Ordinary notes go to your [Memory Notes](/settings/memory); what it must always or never do ("never nudge my manager") becomes your Standing Instructions for it.

You can also do it by hand:

- `agnes my-agent about -` replaces the About you section with the text you pipe in; `agnes my-agent show --instructions` shows it.
- `agnes memory notes add "<note>"` adds one note to your memory; `agnes memory notes list` lists what it remembers.
- `agnes my-agent instruction "<instruction>"` adds a Standing Instruction it keeps in every conversation; `agnes my-agent instructions` lists them.
- `agnes my-agent show` shows its name and slug.

## Ask it from the command line

- `agnes ask "<question>"` asks your agent one question and prints the answer.
- `agnes chat` with no agent name opens your home conversation with it.
- `agnes agent ask "<question>"` without an agent name does the same as `agnes ask`. Give an agent name first to ask another agent: `agnes agent ask <agent> "<question>"`.

In Claude Code and Codex, the MCP tool `agent_ask` without an agent name asks your agent too. In a workspace set up with `agnes init`, Claude Code is told to send your questions about your work, the people around you, your calendar, Slack or mail to it. Run `agnes update` to refresh an older workspace.

## Making agents

When your administrator has turned on creating agents from chat, your agent makes another agent when you ask for one in your conversation with it: "create an agent that sends me a digest of open pull requests every Monday". It first looks at what you already have, asks at most one question, then names the agent, writes its job, gives it only the data, skills and connections that job needs and adds the schedules the job implies. When you said what the agent should check with you before acting, it opens with its greeting and asks nothing; otherwise it asks you that one thing in its own conversation.

To change one of your agents, say it to {{ brand }}. In your own turn the change is made at once, and the chat shows it with **Undo**. A change that lets the agent do more waits until you choose **Apply change**. More: [Creating an agent from chat](/documentation/creating-agents-from-chat).

## What it does not do on its own

It acts as you, so anything it sends or changes in your name (a message, an invite, a comment) goes out only after you saw it and said yes, unless one of your Standing Instructions allows it.
