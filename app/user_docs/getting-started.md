---
title: Getting started with {{ brand }}
summary: What {{ brand }} is, what to do in your first ten minutes, and where everything lives.
section: Getting started
order: 10
---

## What {{ brand }} is

{{ brand }} is an AI analyst that works over your organization's own data,
documents and knowledge. You ask a question in plain language; {{ brand }}
looks up the tables, metric definitions and documents you have access to,
runs the queries, and answers with the figures, tables or charts you asked
for. It also tells you where each answer came from.

A few things make it different from a general-purpose chatbot:

- **Governed data.** {{ brand }} reads the data your organization has
  connected and shared with you, not the open internet. What you can see is
  decided per person by your admins, so two colleagues may get different
  answers to the same question if they have access to different data.
- **Shared definitions.** Your organization can record the official
  definition of a metric ("active customer", "monthly revenue") once, and
  {{ brand }} uses that definition instead of inventing its own.
- **Knowledge, not just tables.** Documents, shared files and your
  organization's collected knowledge are available too, alongside skills
  and tools your team has added.
- **Everywhere you work.** Besides the web chat, you can use the same
  knowledge from AI tools such as Claude Code, Cursor or VS Code.

## Your first ten minutes

### 1. Sign in

Open your organization's {{ brand }} address and sign in with the method
your organization set up — for example your work Google, Microsoft or Okta
account, or a link sent to your email. The sign-in page shows the main ways
in first and the others under **or**; when your organization signs people in
only with email and password, or only with an email link, it opens that page
straight away. If you are not sure which to use,
ask whoever invited you, or the administrator the page names under **Need
access?**. An emailed link opens a page that shows your address; choose
**Sign In** there to finish.

Depending on how your instance is configured, your first sign-in lands you
either in the chat or on [Home](/home), which walks you through the setup. You
can always go straight to [a new chat](/chat).

### 2. Follow the Getting started checklist

While you have steps left, the navigation shows a **Getting started** row
with the number of steps to go. Open it to see them. Each
step links to the place where you do it, and it ticks itself off when you
actually do the thing — you do not need to tick boxes by hand:

| Step | What it means |
|---|---|
| Ask your first question | Start a conversation in [chat](/chat). |
| Add knowledge to your agents | Add something from the [Library](/library) so {{ brand }} can use it. |
| Take {{ brand }} to your tools | Connect an AI tool you already use — see [Use {{ brand }} in your AI tool](/connect). |

The row disappears once every step is done, so many people never see it after
their first days. **Hide getting started** inside the checklist puts it away
for this browser without marking anything done. To see it again either way,
choose **Restart getting started** from the **Help** menu. Your admin can turn
the checklist off for the whole instance, in which case you will not see it
at all.

If you are an admin and your instance is not fully set up yet, the row reads
**Finish setup** instead, with the number of setup steps left. Open it to see
the steps — connect a source, choose tables, invite people and so on — each
leading to the admin page where you do it; the panel's **Open setup on
Admin** link takes you to the full setup checklist. Getting started takes its place
once setup is complete. **Hide setup steps** in the panel puts the row away
for this browser without changing anything about the instance; **Show setup
steps** in the **Help** menu brings it back.

### 3. Ask a first question

Open [a new chat](/chat). Under the message box you will usually see a few
suggested starter questions based on what you have access to — click one to
try it, or type your own. Good first questions are ones you already know the
answer to, so you can check {{ brand }} against it:

- "What data do I have access to?"
- "How many new customers did we sign last month?"
- "What is our official definition of churn?"

Press **Enter** to send and **Shift+Enter** for a new line. When the answer
arrives, look under it for the **Sources** row: it lists the tables, metric
definitions and documents the answer used. See
[Asking good questions](/documentation/asking-good-questions) for how to get
the most out of this.

## The main places

Navigation looks a little different from one instance to another, but the
destinations are the same. Every page below can also be opened directly by
its address.

| Place | What it is for |
|---|---|
| [Home](/dashboard) | Ask a question, pick up recent work and see what needs you today. Available when your instance has Home turned on. |
| [New chat](/chat) | Start a conversation with {{ brand }}. When Home is on, choose **Ask or search** to start a new chat from the navigation. |
| [Inbox](/inbox) | Everything waiting for you: requests for your approval, finished agent runs and other notifications. |
| [Agents](/agents) | Build named, focused assistants over the data and knowledge you have. Only shown when your instance has agents turned on. |
| [Artifacts](/artifacts) | Pages, dashboards and documents published from {{ brand }} at a stable link you can share. Only shown when your instance has artifacts turned on. |
| [Library](/library) | Everything you can use or already use — data packages, documents and files, knowledge, skills and plugins, and what others have shared with you — and the place to add more. **Definitions**, your organization's official metric definitions and glossary, opens from here. |
| [Chats](/chats) | Every conversation you have had, listed under **Chats** in the navigation: search, pin, rename, archive or delete them. |

**How {{ brand }} works** (this page) and [What's new](/whats-new) are in the
**Help** menu.

You can shrink the navigation to a column of icons with the **Collapse
navigation** button, or `Ctrl+\` (`Cmd+\` on a Mac), and bring it back the same
way. Collapsed, it stays narrow, and pointing at an icon shows its name and its
keyboard shortcut. On a phone or tablet the navigation is a bar with New chat,
Search and a menu button; the menu opens over the page and
holds everything else, Help and your account included. When your instance has
Home turned on, New chat and Search are one **Ask or search** button there.

Your conversations are listed in the navigation too, pinned ones first, with a
thin line between them and the most recent ones. Up to twenty are listed;
**View all**, beside the **Chats** heading, opens every conversation. Choose
the heading to fold the list away, and again to bring it back; the navigation
remembers which you chose.

Press `Ctrl+Shift+O` (`Shift+Cmd+O` on a Mac) on any page to start a new chat,
even while you are typing. When your instance has Home turned on, the shortcut
opens **Ask or search** instead, with **New chat** at the top. **Keyboard shortcuts** in the Help menu lists every
shortcut.

When two side panels are open over the page, **Escape** closes the top panel
even while its button tooltip is visible.

### Search

Choose **Search** in the navigation, or press **Ctrl+K** (**Cmd+K** on a
Mac) anywhere, to find a page, a conversation, an artifact, an agent,
something in your Library, or a table, metric or document. Use the arrow keys
to pick a result and **Enter** to open it. The top row always offers to ask
{{ brand }} what you typed in a new chat; **Enter** picks it when what you type
reads like a question and nothing matches it by name. Before you
type anything, it suggests a few questions to ask {{ brand }} about the page you
are on, such as how agents work when you are on Agents. Choosing one starts a
new chat with the question filled in, ready to send.

When your instance has Home turned on, **Ask or search** replaces both
**New chat** and **Search**, and opens the same box
with **Ctrl+K** or **Ctrl+Shift+O** (**Cmd+K** or **Shift+Cmd+O** on a Mac). It
looks like the chat composer: type a question and press **Enter**, or choose
the send button, and {{ brand }} starts a new chat and sends it straight away.
**Shift+Enter** adds a new line. The **+** button attaches data, a file, an
artifact, a skill or an earlier upload, the same as on Home. Choosing a
suggested question sends it right away too, and **New chat** at the top of the
list opens an empty chat. Admin pages keep the plain search.

When your instance has quick search turned on, **Ctrl+K** (**Cmd+K** on a
Mac) and **Search** in the navigation open quick search instead, on every page,
admin pages too. It finds the agents you can use by name or role, your
conversations with them by the agent (and by their last message where the
agents list shows it), and, from two characters, words from your earlier plain
chats with {{ brand }}; conversations with other agents are found by the agent,
not by their words. Results come in three groups, **Agents**, **Conversations** and
**Messages**, followed by **Ask {{ brand }}: …** with what you typed; use the
arrow keys to move through all of them and **Enter** to open one, or on the
last row to start a new chat that asks your question. The dialog is called
**Ask or search** when you can chat. An agent opens on the Agents page, and a conversation or a message
opens the conversation it belongs to. Messages are not searched when you chose
**Don't remember** in your memory settings or personal memory is off on your
instance; quick search then says so under **Messages**.

Admins also find every admin page here, so you can jump straight to, say,
**Tokens** without opening the admin menu first.

### Admin

If you are an admin, the **Admin** row in the navigation, or **Admin** at the
top of your account menu, switches the
navigation to the admin pages: an overview of what needs your attention, then
people, data, access and the rest of the instance settings. **API docs**
opens the API guide and reference in a new tab. **Exit admin** at the top
returns you to the page you came from. On a computer the admin navigation
always stays at full width so every section and page keeps its name; if you
collapsed the navigation, it is collapsed again when you exit admin. A number
beside an admin page, such as **Submissions** or
**Issue reports**, counts the items
waiting for an admin's decision there, and a closed section shows the total of
its pages.

### The Help menu

The **Help** button (**?**) beside your account opens a menu with everything for getting
unstuck. Press `?` anywhere to open it (except while you
are typing):

- **Report a problem** and [My reports](/me/issues), if your instance has issue
  reporting turned on — see
  [Reporting a problem](/documentation/reporting-a-problem).
- **How {{ brand }} works** and [Documentation](/documentation) — this
  getting-started guide and the rest of the user guide. Type in its search box
  to find a page; results appear as you type.
- **Take {{ brand }} to your tools** — the steps for connecting an AI tool
  you already use, on [Use {{ brand }} in your AI tool](/connect).
- **What's new** — what changed in the version your instance runs — and
  **News** if your instance has news turned on. When your instance has
  [{{ brand }} features](/features) turned on, Help also
  explains what {{ brand }} can do and what is new in plain language.
- **Keyboard shortcuts** — the shortcuts for Search, a new chat, collapsing
  the navigation and opening Help.
- **Restart getting started** — or, for an admin whose instance is not set up
  yet, **Show setup steps**.

### The account menu

Your account menu (your name or picture) holds your personal pages:

- [Settings](/settings/profile) — one place for everything personal: your
  profile (details and your display name, the name other people see next to
  your work, also editable from the terminal with `agnes auth set-name "Your
  Name"`; use plain text with at least one visible character and at most 120
  characters. Your email address stays the same, and signing in again does not
  undo the change), notifications, connections (see
  [Connecting your accounts](/documentation/connect-your-accounts)), what
  {{ brand }} remembers,
  the groups you belong to and your effective access, and the access tokens
  for connecting other tools.
- [Your activity](/me/activity) — your recent sessions, usage and data
  access. A model {{ brand }} has no price for (for example a Codex model) shows
  its cost as "unknown (no price table)", and a total that includes one reads
  "$X + unknown" — never as $0. A model with a higher rate for very long
  prompts is charged that rate only for the single requests that went over
  the limit, never for a whole day or session added up.
- **Sign out**.

Your password is changed from **Change password** on Settings › Profile,
shown only for an account that signs in with a password. A password needs
at least 8 characters, not counting spaces at its start or end. Your artifact
watches are on Settings › Notifications (**Manage watches**).
[My reports](/me/issues), your issue reports and the ones shared with you, is
in the Help menu.

The menu also has a **Theme** switch: light, dark, or the system setting.
Until you pick one, {{ brand }} follows your operating system, so a computer
set to dark mode gets the dark theme. The exception is an instance your
admin has set to dark: it starts dark whatever your operating system says.
Your choice is remembered in this browser.

## Tips for your first week

- **Start with a question you can check.** Trust grows fastest when you have
  seen {{ brand }} get something right that you already knew.
- **Look at the sources.** Every answer with a number should say which table
  or definition it came from. If it does not, ask.
- **Can't find something?** Access is per person. If a table or document you
  expect is missing, it may not have been shared with you yet — check the
  [Library](/library) first, then ask your admin.
- **Come back to old work.** Every conversation is saved in [Chats](/chats).
  Pin the ones you return to.
- **Save what matters.** Files {{ brand }} produces for you can be
  downloaded or saved to your Library so they outlive the conversation.

## Where to go next

- [Asking good questions](/documentation/asking-good-questions) — how to
  phrase questions and check the answers.
- [Chats, files and sharing](/documentation/chats) — managing conversations,
  attaching files, and getting results out.
- [Finding and adding data](/documentation/finding-data) — using the Library.
- [Metrics, definitions and the glossary](/documentation/metrics-and-definitions)
  — how official definitions keep answers consistent.
- [Knowledge and memory](/documentation/corporate-memory) — the knowledge
  {{ brand }} draws on beyond tables.
- [Connecting your AI tools](/documentation/connect-your-tools) and
  [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code) —
  using {{ brand }} outside the browser.
- [Agents](/documentation/agents) and
  [Skills and plugins](/documentation/skills-and-plugins) — building on top
  of {{ brand }}.
- [Privacy and your data](/documentation/privacy-and-your-data) and
  [Troubleshooting and getting help](/documentation/troubleshooting).
