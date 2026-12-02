---
title: Your Chief of Staff
summary: Every person has one personal agent that works for them with their own context, connections and memory, and answers what they ask from the CLI, Claude Code or chat.
section: Building with Agnes
order: 14
requires: chief_of_staff
---

## What it is

Your Chief of Staff is your default agent in {{ brand }}: the same assistant every chat starts with, now also working as your personal agent. There is exactly one and it is bound to you. It works as you: with your data access, the accounts you connected and your memory. It is shown as **{{ brand }}**; "Chief of Staff" is the role it plays. You cannot delete it or share it, and it is not listed on the [Agents](/agents) page, which lists your AI colleagues.

If you had a separate **Chief of Staff** or **My artifact agent**, {{ brand }} merges it into your default agent the first time you sign in or ask for it after the update, once: its conversations move to your chat history, its notes to [My memory](/settings/memory), its schedules to {{ brand }}'s panel, and instructions you had written for it become one standing rule. Its open tasks and saved credentials keep working on your default agent. How much it may do without asking is not carried over: your default agent keeps its own approval level. Webhooks registered for the old agent are turned off, and its agent keys stop working. Artifact updates and your daily digest keep arriving. You change those settings on [your personal agent settings](/me/personal-agent). The merge is not undone if your admin later turns the Chief of Staff off.

## Your home conversation

One conversation is pinned at the top of your chat list: your home conversation. Your morning brief and other schedule results, updates from the artifacts you follow, the daily digest and questions handed over to you arrive there. If you had a conversation with a separate Chief of Staff, it becomes your home conversation.

After you sign in, {{ brand }} opens your home conversation, unless your admin chose another start page.

## Set it up in a conversation

Open your home conversation in [chat](/chat). In your first conversation it offers to set itself up; later, say "set yourself up" or "run setup again" whenever you want to change something. It takes one topic at a time, and you can skip any of them:

- **Your accounts.** It lists the accounts you have not connected yet as links. Open a link, sign in in your browser and come back; it checks which accounts work now. It never asks for a password or a token in the chat. You can also connect accounts on [Settings › Connections](/settings/connections).
- **Tone and priorities.** How it should sound and what matters most to you, in order.
- **Who you are.** Your role, your team and the people you work with, which it keeps in its memory.
- **Morning brief.** Whether it sends you a brief every morning, and at what time. While your time zone is still UTC, it asks where you live and links your [personal agent settings](/me/personal-agent), where you set your time zone.
- **Standing rules.** Anything it must always or never do.

It changes its own setup when you ask ("be shorter", "send the brief at 7:30"), and "undo that" takes the last change back. It can also plan its own follow-ups ("I check again tomorrow at 9").

## Tell it about you

At the start of every conversation it reads an **About you** section that you write: your role and team, what you are responsible for, your current projects, the people you work with and how you want answers written. Until you write one, it learns from the conversation and its memory.

Your laptop already holds a lot about how you work: your Claude Code sessions, your `CLAUDE.md` files, Claude Code's memory and your notes. Claude Code can give the useful parts to your Chief of Staff, so it does not ask you again. Ask Claude Code: "run `agnes cos import-guide` and follow it". It reads the files and the sessions of the last 30 days, drafts an About you section and short notes, and shows you the whole list. It sends nothing before you choose which items go, and it never sends passwords, tokens, keys or whole files. Ordinary notes go to its memory; rules ("never nudge my manager") become your standing instructions for it.

You can also do it by hand:

- `agnes cos about -` replaces the About you section with the text you pipe in; `agnes cos show --instructions` shows it.
- `agnes cos remember "<note>"` adds one note to its memory; `agnes cos memories` lists what it remembers.
- `agnes cos rule "<rule>"` adds a standing rule it keeps in every conversation; `agnes cos rules` lists them.
- `agnes cos show` shows its name and slug.

## Ask it from the command line

- `agnes ask "<question>"` asks your Chief of Staff one question and prints the answer. Where your admin has not turned the Chief of Staff on, it asks your default agent.
- `agnes chat` with no agent name opens your home conversation with it.
- `agnes agent ask "<question>"` without an agent name does the same as `agnes ask`. Give an agent name first to ask another agent: `agnes agent ask <agent> "<question>"`.

In Claude Code and Codex, the MCP tool `agent_ask` without an agent name asks your Chief of Staff too. In a workspace set up with `agnes init`, Claude Code is told to send your questions about your work, the people around you, your calendar, Slack or mail to it. Run `agnes update` to refresh an older workspace.

## Making agents

When your administrator has turned on creating agents from chat, your Chief of Staff makes an agent when you ask for one in your conversation with it: "create an agent that sends me a digest of open pull requests every Monday". It first looks at what you already have, asks at most one question, then names the agent, writes its job, gives it only the data, skills and connections that job needs and adds the schedules the job implies. When you said what the agent should check with you before acting, it opens with its greeting and asks nothing; otherwise it asks you that one thing in its own conversation.

To change one of your agents, say it to your Chief of Staff. In your own turn the change is made at once, and the chat shows it with **Undo**. A change that lets the agent do more waits until you choose **Apply change**. More: [Creating an agent from chat](/documentation/creating-agents-from-chat).

## What it does not do on its own

It acts as you, so anything it sends or changes in your name (a message, an invite, a comment) goes out only after you saw it and said yes, unless one of your standing rules allows it.
