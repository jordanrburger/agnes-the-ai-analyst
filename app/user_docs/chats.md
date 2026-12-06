---
title: Chats, files and sharing
summary: Start and manage conversations, attach files, get results out of {{ brand }}, and use it from Slack.
section: Getting started
order: 30
---

## Starting a new chat

Open [New chat](/chat) and type your question. A new chat opens on the same
screen as Home: a greeting, the message box, a few suggested questions as
cards, and **Pick up where you left off** with your three latest chats and a
link to all of them. On an instance with nothing connected yet, admins see how
to set it up in a note under the message box. Press **Enter** to send and
**Shift+Enter** for a new line. While {{ brand }} is working you can follow
each step it takes; press **Stop** to end a turn early. When a step takes a
while to start, the waiting dots carry a short word saying what {{ brand }} is
doing: **Getting the agent ready…** while the agent starts up, **Thinking…**,
or the kind of step it is preparing.

When enabled, opening a new chat starts preparing it while you write. A subtle
pulse around the message field shows preparation in progress. You can keep typing
and send your question straight away. The field stays in place while available
data and suggested questions load.

When **Update current answer** appears while your agent is working, type a
change and choose it to send the change into that answer. **Update requested**
means the agent has not confirmed delivery yet; **Update delivered** means it
received the change. Work it already started may still finish. Sending with
**Enter** keeps your message as a separate follow-up. Updating the current
answer is available only in supported conversations with your own agent;
attachments and selected context go in a follow-up.

The update’s delivery note stays with its message when you reload the chat.
**Update not delivered** means the change was refused; send it as a new
follow-up if needed. **Delivery not confirmed** means its acceptance is
unknown, so check the answer before sending it again. Requested, refused and
unconfirmed updates are not replayed as instructions when the agent restarts.

You can also ask your agent to create an agent for a lasting responsibility.
Once it has been saved, the reply links to the new agent’s conversation.
Open it to continue there; the agent also appears in your agent list.

An answer you stop keeps what {{ brand }} had written so far and ends with the
note **This answer was stopped.** The note stays in place when you reload the
page. When the same conversation is open in two browser tabs, a question you
type in one tab appears in the other tab beside its answer.

A few things on the new-chat page are worth knowing:

- **Starter questions.** Under the message box you will often see suggested
  questions based on what you have access to. Click one to use it.
- **Discussing an artifact.** **Ask {{ brand }}** and **Discuss in
  {{ brand }}** on an artifact open its one conversation here, with the
  document docked beside it (**Show beside chat** brings it back, or shows
  another artifact you can read; see [Artifacts](/documentation/artifacts)).
  Where Nearby artifacts is turned on, its **Nearby artifacts** tab lists
  other artifacts that cover a similar topic; see
  [Find nearby artifacts](/documentation/artifact-nearby).
  Every write in it asks for your approval; it closes when the artifact's
  chat is turned off or its pinned agent changes, and **New conversation**
  starts over. It says what it is about ("Discussing: …") and, while it is
  empty, opens on the message box alone, without the new-chat greeting or the
  general starter questions. If the artifact's Editor wrote suggested
  questions they appear right under the message box (in a chat with an agent,
  under the "Discussing" line). Clicking one fills the question into the
  message box for you to edit and send — nothing is sent on its own — and the chips go away once
  the conversation has its first message. See
  [Artifacts](/documentation/artifacts#suggested-questions).
- **Choosing an agent.** If your instance has agents turned on and you can
  use more than one, the name at the top of a new chat is a picker. Choose
  the agent *before* you send your first message: the conversation runs as
  that agent for its whole life. To switch agents, start a new chat. Where
  agent conversations are on there is no picker: a new chat is always with
  {{ brand }}, and you talk to another agent in its conversation on
  [Agents](/agents). See [Agents](/documentation/agents).
- **Skills and commands.** Type `/` at the start of the message box to see
  the skills and commands available to you, then keep typing to filter.
- **Jumping between conversations.** Press **Ctrl+K** (**Cmd+K** on a Mac)
  on any page, or choose **Search** in the navigation, and type part of a
  conversation's title to open it.
- **Single-key shortcuts.** With the message box empty, press **Esc** to
  leave it; the next key can then be **N** to start a new chat or **/** to
  go back to the message box. Each **Esc** allows one shortcut, and any
  other key, a click or moving to another field cancels it, so typing while
  the message box is not selected never starts a new chat or opens the
  skills list. That text is not captured either: click the message box, or
  press **Esc** and then **/**, before you type.

### When your administrator changes the chat runtime

{{ brand }} can run chats on more than one runtime, and your administrator may
switch between them. Your conversations carry over: the next message in an
existing chat simply continues on the new runtime, with the same history and
the files {{ brand }} saved for it. The first answer after a switch may take a
little longer while the new runtime starts and reads the conversation so far.

Files that a chat only kept in its working area and never saved to
`outputs/` do not come across; if the old runtime is still available,
{{ brand }} copies what it can before letting it go. Save anything you want
to keep as an output.

Some switches need your administrator to move each conversation's files over
by hand. Until they have moved a conversation, opening it and sending a
message tells you it was started before the upgrade and can't continue yet.
Its history stays readable, and your message is not lost: start a new
conversation and ask there.

### Automatic model choice

When your administrator enables automatic model choice, {{ brand }} can use
a smaller model for routine steps and a stronger one for difficult reasoning
while continuing the same answer. You do not need to switch models or start
a new conversation. A model explicitly chosen for an agent takes precedence.

Routine lookups and totals use the smaller tier. The selection policy asks
for stronger reasoning before proofs, counterexamples or an independent
correctness review, and keeps that review's conclusion before returning to
routine work. If that escalation is unavailable, the conclusion is marked
unverified.

With the Copilot engine enabled, every conversation without an explicitly
chosen model uses automatic model choice, including new private web chats,
agent conversations and topics. A conversation stays on one fixed model
instead when its agent has a chosen model, when you chose a model for the
conversation, or when your administrator set one model for all conversations
to a model from a named provider. A conversation that earlier stayed on the
smaller model switches to automatic model choice with your next message and
keeps its history. You can keep working in the same conversation past one
hour, including while an answer is in progress. Unattended work uses its
existing model selection.

With the Copilot engine enabled, the assistant can hand a piece of work to a
subagent, as it does on the default engine, including the agents the plugins
in your stack ship. The step shows as **Delegating to a subagent**, the
subagent's own steps show below it, and a step that needs your approval asks
you the same way. **Stop** ends the subagent too. A subagent runs on the
conversation's model. This works in your own private chat too, where the
subagent uses the same smaller model as the rest of the conversation; longer
work still goes to a background task.

With the Copilot engine enabled, the assistant reads your workspace's
instructions the way it does on the default engine: `CLAUDE.md` and the files
it names with `@path`, the rules in `.claude/rules/` (a rule limited to some
files with `paths:` joins when the assistant first works with such a file),
and `CLAUDE.local.md`. The servers in your workspace's `.mcp.json` are
available too, and each call to one of their tools asks for your approval
first.

### Choosing the model yourself

When your administrator allows a model choice, the message box shows the
model next to the Send button. Open it to choose a model and its provider
from the list your administrator set. A model served by multiple providers
appears once for each provider. Pick **Automatic** to let
{{ brand }} pick the model again. You can choose before your first message
and change between messages; a change applies to your next message, and you
cannot change the model while an answer is being written. A conversation
held to a model answers on it, without automatic model choice, until you
clear the choice.

An agent with an explicitly chosen model always uses that model, so its
conversations offer no choice. Slack and Telegram conversations offer none
either.

Changing the model in the middle of a conversation can cost more. For a few
minutes after an answer the provider keeps the conversation ready for the
next message at a reduced price; another model cannot use that, so the first
message after a change sends the whole conversation again at full price.
When you change the model inside that time, {{ brand }} asks first and you
can keep the current model.

From a terminal, `agnes chat sessions model <chat_id>` lists the models you
may choose. Use `agnes chat sessions model <chat_id> <model> --provider <name>`
to choose a model from a named provider. Use
`agnes chat sessions model <chat_id> --auto` to clear the choice.

Where preparation is available, a fresh conversation gets ready while you
compose. You can still choose the agent and whether to use personal memory
before sending. Nothing is sent as a question until you press Send, and
preparation makes no paid model call. Your first question uses the prepared
connection when it is still available.

Where enabled, the same agent can do
[background work](/documentation/background-runs) while you continue the
conversation. Its task, updates, result and Stop control belong to that run.

If a model or runtime setting makes the selected mode unavailable,
{{ brand }} first stops the previous executor before continuing in the same
topic. Your history stays in that topic. If it cannot confirm the previous
executor has stopped, it explains the problem and waits rather than starting
another answer alongside it.

Recorded cost follows the models actually used. If some call records are
missing, the cost is marked partial or unavailable. In a terminal,
`agnes chat cost <conversation id>` shows the cost of your own conversation.

If the agent reaches its monthly token cap or the conversation's run budget,
the chat explains which budget was reached. The agent's owner can adjust it
in the agent's boundaries or execution settings. An earlier partial answer
does not mean the remaining work finished.

### Following what {{ brand }} is doing

{{ brand }} talks the way a colleague texts. It writes short messages: a line
before it starts working, a line when it finds
something worth telling you, such as the table it picked, and a short answer
last, with a card, chart or view under it when a number says it best. In a
conversation with an agent on the Agents page each of these messages sits in a
grey bubble and your own messages in a tinted one, like a messaging app; on the
chat page and in Ask under an app the answer reads as plain text. Each
message arrives whole, not word by word. It continues working without waiting
for another message; any required approvals still appear for you to confirm,
and a line it writes after you approve something shows below that approval.

While it works, one pulsing line in its own words says what it is doing, such
as "Calculating MRR", and changes with each step; it disappears when the
answer arrives, and the steps are not listed afterwards. When the work ended
on a step that failed, or a step came back with a warning about a definition,
a line with the reason or warning stays. If a step needed a connection you
don't have yet, a line says which one and links to where you can connect it.
On the Copilot engine, a new conversation can take a few extra seconds to load
your connected tools. It uses the connections you already approved.
Sources, questions and requests for permission show as before.

In Slack, Teams and other places where a reply arrives as one message,
{{ brand }} sends only the answer.

### Commands {{ brand }} will not run

{{ brand }} runs shell commands in a sandbox with a built-in guard. Some
commands are refused outright, and {{ brand }} tells you when that happens
instead of running them: printing the sandbox's environment variables,
listing system folders outside its own working folder, contacting an
internet host that is not on the instance's short allowlist, and deleting
its saved snapshots or scripts. A command that merely contains a web address
to such a host is refused too. If a refusal stands in the way of something
you need, say what you want to achieve rather than which command to run;
there is usually another route.

### When {{ brand }} asks you a question

When {{ brand }} needs a decision from you, it can ask up to four questions in
one card. Pick an option for each, or several where the question allows it,
or type your own answer. If you skip one question and answer the others,
{{ brand }} is told which one you skipped. If you skip the questions, {{ brand }}
carries on with its best judgment. If nobody answers for a long time, it stops and waits
for your reply: the chat says you didn't answer in time. Reply with your answer, or type
"continue", and it picks up from there. Answers you already picked in a card with several questions stay picked
if you leave the chat and come back before sending.

### When {{ brand }} asks for permission

Foreground commands have an execution time limit. If a command exceeds it,
{{ brand }} stops the command and reports the timeout. Time spent waiting for
your approval does not count toward that execution limit.

Some actions pause and ask you first, such as publishing or sharing
something, deleting, or running a command. The request appears as a
question, with buttons named for what happens: **Share** /
**Don't share**, **Run** / **Don't run**, or **Approve plan** / **Keep
planning** for a proposed plan. Read what it wants to do before approving.
Saying no is always safe: {{ brand }} stops that action and tells you.

Where chat runs on the Copilot engine, a request waits until you answer
it. {{ brand }}'s reply ends at the request and the conversation shows that
it needs you; you can close the chat and answer hours or days later, and
{{ brand }} carries on from there in a new reply. Sending a new message
instead of answering counts as not answering: that action is not done,
{{ brand }} handles your message, and asks again at the end of its reply if
the action is still needed. Elsewhere a request you do not answer within a
few minutes expires and nothing is done.

Creating something only you can see, or a new version of your own private
artifact, doesn't ask: the result appears in the conversation with **Open**
and **Undo**. In a conversation about an artifact, every write asks.

When {{ brand }} uses its built-in artifact tools to write to an
[artifact](/documentation/artifacts) — posting a comment, replying to one,
or publishing a new version — the card reads as one sentence naming the
document: "{{ brand }} wants to **post a
comment** on *Q3 review* (version 2)", with the title linked to the document
and a reply naming the comment it answers. Below it you see the text it is
about to post: a comment, or a new version — Markdown rendered, an HTML page
shown as its source — with its title, the quoted passage, and for a version
a short line on what changes (a version built on an older number, or a
document pinned to an earlier version, is said too). A version that adds,
removes or changes the document's live-data queries says so by query name
(a changed row limit or description counts, and is named) and lists their
SQL, description and row limit, and the card says whether the version keeps,
replaces or removes the design system and which content system it follows; when the current version's queries cannot be checked, the card asks
you to review them before allowing. An HTML version's Markdown source, the
version's listing summary and keywords, and anything else the write sets
are shown too, so nothing is hidden in the raw call. A document you cannot
open is named as such and gets no link. The raw call
stays behind **Technical details**. If a write would be refused — a quote
context that is too long, a comment over the size limit — the card says so
at the top instead of letting it fail after you allow it. If {{ brand }}
runs the `agnes artifact` command instead of using its built-in tools, you
see and approve that command as shown, like any other command. Nothing is
posted until you allow it.
Once it is, the result carries a link to where the comment or version
landed: in a conversation opened from the artifact, {{ brand }} answers
with it; in any other chat you find it in the tool's result in the
conversation.

Every other artifact action reads the same way: sharing or unsharing,
moving to the trash or deleting permanently, changing settings or the link
password, choosing which version readers see, sending updates to another
service, decisions, access requests, watches and design systems. The card
names the action and the document in one sentence — "{{ brand }} wants to
**share** *Q3 review* with dana@example.com as Editor" — and lists each
setting the action changes in plain words, naming people, decisions and
addresses where you are allowed to see them. It warns you first when the
action cannot be undone, opens the document to more people (anyone with the
link, or everyone signed in), or sends information to an address outside
{{ brand }}, and it tells you when the action will fail even if you allow
it, so you can deny it and ask again. A link password is never shown; the
card says one is set. The raw call stays behind **Technical details**.
The same card appears in the preview conversation when you build an
[agent](/documentation/agents).

Some instances save your question while the agent is still starting. Once saved,
it stays in this conversation even if the connection drops; it is not sent again
automatically. **Stop** can cancel a question that is still waiting to start,
including after you reload the conversation.
If the page is checking whether your question was saved, wait for that check
before sending the same question again.

If your question was not saved before the connection dropped, it is marked
**Not sent** with a **Resend** button, so nothing you typed is lost. A message
{{ brand }} refuses before it is sent — an attached artifact you cannot
read, for example — is marked **Not sent** with a **Restore** button: press
it to put the message, its attachments and its artifacts back into the box,
edit it and send again, or **Discard** it. Nothing is moved into the box
until you say so, so a message you are already typing is never mixed up
with it; if the attachments would not fit beside the ones you have staged
(five artifacts or eight files per message), remove some first and press
Restore again. If {{ brand }} could not be reached before your message left
at all, its artifacts come back to the box even when you had staged others
meanwhile — nothing is dropped; the strip then says, for example, "6 of 5 —
remove one to send", and Send waits until you are back under five. When you send into a
conversation that is still reconnecting, your text stays in the message box,
dimmed, until the connection is back; if it does not come back, the text is
still there to send again, and if you open another conversation meanwhile it
waits in the conversation you wrote it for. Each conversation keeps its own
unsent text: switching conversations shows the text you left in that one, and
what you typed in a new chat you did not send is waiting in the message box the
next time you start a new chat. Only the text is kept this way, not files you
attached. Unsent text is also kept if you reload the page or reopen it in the same browser,
until the message has actually gone out; opening a link that starts the chat
with a question puts that question in the box instead.

### If you reload while an answer is being written

An answer is saved only when it is finished, so a page you reload mid-answer
shows your question with nothing after it. {{ brand }} checks whether the
answer is still running and says so: the working indicator while it is, or
"This answer may still be running" when it can only infer that from your last
question. If it cannot tell, the page says it cannot confirm. This check is a
best effort, not a guarantee: a stalled or lost answer is never reported as
finished, so the message can stay up until you send something new or the answer
appears. When the answer lands, the page loads it by itself, and the check
pauses while the tab is in the background.

### If the connection goes quiet while an answer is being written

A connection can stop delivering without closing, for example after a network
change or when your computer wakes from sleep. The page checks the connection
with {{ brand }} every twenty seconds. If the connection stops answering, or it
answers but the answer you are waiting for has already finished, the page
reconnects by itself and shows the answer as it stands; you do not need to
reload. A long step that is still running is left alone.

Network outages, server restarts and an agent that is slow to come back are
retried automatically. After a few quick tries the page keeps trying quietly in
the background, and right away when you come back to the tab or your network
returns, so you never need to reload. A message you send while the connection
is down shows only as Sending, with no Thinking line under it, and goes out by itself once the connection is back, however
long the outage, a server restart or your computer's sleep lasts; you can keep
typing meanwhile, and Stop takes the message back. Only if the server answers but
the agent cannot be started for two minutes is it marked as not sent with Retry. If you
reload the page or close the tab while a message is waiting, it goes out by itself
the next time you open the conversation in this browser, within a day and
unless you log out first. If a question
the server has accepted gets no answer for two minutes, one quiet line says the page
is still waiting and that your message is saved; it goes away when the answer starts.
A question the server has already accepted is not sent again during reconnect. A connection problem after
an answer finishes does not mark that completed answer as failed; its saved
content and answer actions remain available. Only a conversation that was
removed or is no longer shared with you says so.

If the chat engine recovers automatically between answers, the page waits
quietly until the engine is ready, and starts it again if it does not come back. Your completed answer
and its actions stay available.

### If a conversation's earlier messages don't load

When {{ brand }} is busy or your connection drops, opening a conversation can
fail to load its earlier messages. The conversation then says "Couldn't load
the earlier messages in this conversation. Nothing is lost." at the top, with
a **Retry** button. Nothing was deleted, and an answer that is being written
keeps arriving below. Press **Retry** to load the earlier messages again; if
an answer is still being written, they load once it finishes. {{ brand }} also
tries again by itself after each answer finishes.

### If the model for a chat can't be confirmed

When the model a chat uses cannot be confirmed at the moment you send a
message, {{ brand }} may check once more. If it still cannot be confirmed, that
message is not run: the chat shows that the answer could not be finished, and
you can send the message again. The chat itself keeps working, and the next
message tries the model again.

### If the server restarts while an answer is being written

On an instance with durable answers on, which is the default when {{ brand }} runs on
Postgres, an answer that is being written when {{ brand }} restarts, or when the server running it is lost, ends
as interrupted. You keep the part that had been written, and the conversation
shows it marked as interrupted. Your question is not sent again by itself, so
ask it again if you still need the answer. Work the answer had already done in
files is kept; what was only in the assistant's memory, or a step still in
progress, is lost. For a short moment after the restart the page says
"Finishing the interrupted answer…" while {{ brand }} makes sure the old
answer has really stopped, and then lets you continue. Only one server runs a
conversation at a time, so a page that reaches the wrong server waits and
retries for up to two minutes before it asks you to reload.

### If your plugins change while a conversation waits

A conversation you come back to after a while keeps working when the plugins
you have were updated or changed in the meantime: {{ brand }} starts it on a
fresh sandbox with your current plugins, and it continues where you left off.
Files the conversation wrote are kept; software it installed may have to be
installed again. The same happens when an agent moved to a new owner: the
conversation continues with the plugins of the agent's new owner. A
conversation whose agent works on a computer continues on that computer:
{{ brand }} removes the plugins it installed in the computer's home folder and
starts the conversation there again with your current plugins, keeping the
computer's files. If that cleanup cannot be confirmed, your message is not
answered and the chat says so; send it again in a minute.

Sometimes {{ brand }} can't check which plugins a conversation may use, for
example because the account it runs as was deactivated. The conversation then pauses with a
short notice; its **Details** say why and who can fix it (usually an admin). It
offers two choices:

- **Continue without plugins** starts the conversation again with no plugins.
  It stays that way until the check works again; then the plugins come back
  on their own.
- **Retry** runs the check again, for example after an admin fixed the cause.

When the agent's owner's account is deactivated, the agent itself is paused,
so the conversation offers only **Retry**: an admin can reactivate the owner's
account or move the agent to a new owner, and then you try again. Continuing
without plugins would not help, because a paused agent answers no messages.

When the conversation's agent was deleted, the conversation says so and stays
readable; start a new conversation to keep working.

Outside the web chat the refusal is `session_plugins_unverifiable`. From the
command line, `agnes chat sessions continue-without-plugins <conversation>`
makes the same choice, and an MCP client calls `chat_continue_without_plugins`.
In Slack and Teams the reply says the same and how to choose: open the
conversation in the web app, or run the command above. A conversation whose
agent was deleted can't continue, with or without plugins: the chat and
`continue-without-plugins` answer `agent_deleted`.

A conversation still stops and asks you to start a new one when its plugins
changed while it was active, or when it runs on a computer and its plugins
can't be checked.

### If the sandbox stops while an answer is being written

If the sandbox running an answer stops partway through, {{ brand }} starts a
new one and continues the answer by itself, up to two times. The conversation
keeps what the stopped sandbox had done, marked "The sandbox stopped at this
point", and the answer continues below it. Files the answer wrote are kept;
software it installed may have to be installed again. If the sandbox stops a
third time, the answer ends there and you can ask again.

With durable answers on, an answer whose sandbox stops does not continue by
itself: it ends as interrupted, the text written before the stop may not be
kept, and you ask again.

### If {{ brand }} restarts while an answer is being written

When {{ brand }} is updated or restarted while an answer is being written or a message of yours is waiting to go out, a notice says "{{ brand }} is restarting…" and that your conversation is saved. A restart while nothing is running shows nothing: the conversation reconnects on its own. The page keeps trying to reconnect for as long as {{ brand }} is away, and a list or panel that could not load during the restart loads by itself once {{ brand }} answers again. When it is back, the notice goes away; when it came back as a new version, the notice instead says so and offers Reload, so you don't get a second message about the update. The conversation keeps what had been written, marked "The server restarted at this point"; if the answer does not continue on its own, ask again. With durable answers on, the answer ends as interrupted instead, as described above. Anything you click while {{ brand }} is away says once that it didn't go through because {{ brand }} isn't answering, and that you can try again in a minute.

### Stopping an answer

Press **Stop** while an answer is being written. With durable answers on (the
default when {{ brand }} runs on Postgres), Stop also works after you reload the page
or lose the connection. {{ brand }} first says "Stop requested" and keeps checking; it says
"Stopped" only once it has proof the answer is no longer running. If the answer
had already finished by then, the page says "Stopped — the answer had already
finished" and keeps the answer. Questions you had sent that were waiting behind
the stopped answer are marked "Not answered", with **Send again** to send the
question once more. If {{ brand }} cannot
get that proof after several tries, the page says "Stop not confirmed" and the
answer may still be running; it never claims the answer stopped. Proof that
arrives later still turns it into "Stopped". In a terminal, `agnes chat stop <conversation id>` does the same.

Stopping does not undo work already done: saved files and completed changes
remain. An interrupted step may already have done some work even when it did
not return a result. Completed tool results are kept; unfinished Copilot steps
record the interruption when the executor confirms it has stopped. A stopped
Copilot answer keeps that outcome after you reload; an answer that finished
before Stop keeps its completed result.

Without durable answers, Stop goes over the page's live connection. If that
connection has dropped, or the server does not answer within a few seconds,
the page sends Stop to the server directly instead and says "Stop sent — reload
to see where the answer ended". When nothing is running on the server, it says
"Nothing is running to stop"; when it cannot reach the server at all, it says
"Stop not confirmed". Stop never ends silently.

### Sending another message while {{ brand }} is answering

You can send your next message while {{ brand }} is answering: with text in
the box, Enter sends it, and with the box empty the button still stops the
answer. A message you send mid-answer shows as
**Waiting** until {{ brand }} takes it at the next safe point, never in the
middle of a step that is running. The unfinished answer then disappears, and
{{ brand }} answers your earlier and your new message together in one reply.
Several messages sent during one answer are answered together too. When they
are separate tasks, the reply answers each in its own part. This works in the
web chat, in conversations with agents too. Stop still stops the answer. In a
chat shared with other people, only your own messages join your answer; a
message someone else sends waits for its own turn and is answered as them.
Where your administrator has turned this off, the send button is **Stop**
while an answer is being written, and you send your next message once it is
done.

### If you send messages very quickly

Sending several messages within a few seconds trips a short burst limit.
{{ brand }} asks you to wait, says how many seconds, and keeps the
conversation as it was; the message you sent was not lost, send it again after
the wait. A script reading the conversation through the API gets the same
wait as `retry_after_seconds` on the `RUN_ERROR` event (code `rate_limited`).

### If an answer is paused to prevent runaway spend

An answer that uses an unusually large amount of AI in one go — many tool
calls, several background tasks running at once — is paused partway through
as a safety measure. It is not a limit anyone set and has nothing to do with
your budget. {{ brand }} says the answer was paused, and anything it had
started in the background is stopped too. Press **Continue**, or send
"continue" from Slack, to pick up where it left off; the background tasks do
not restart on their own, so ask again for any you still need.

### If you hit your conversation limit

Each instance limits how many conversations you can have running at the same
time. Only conversations that are genuinely doing something count against
it — one that has finished, or is waiting on your answer to a question,
does not hold a slot even if you leave it open in a tab. If you reach the
limit, {{ brand }} tells you and lets you either wait for one of your running
conversations to finish or delete one to free a slot. If the limit is reached
just as you send a message, the message stays in the conversation and
{{ brand }} says it was not sent; once one of your other conversations finishes,
or you stop it, **Ask again** sends it again.

The limit is yours, not the conversation's: web chat, Slack, `agnes chat`,
`agnes agent ask` and the agent API all count against the same number, so a
script that drives several agents in parallel shares it with the chat you
have open in the browser. `agnes status` shows where you stand
(`Conversations: 2/5 running`), and so does `GET /api/me` (`conversations:
{running, limit}`). A refused start answers `429 concurrency_cap` with `open`
and `cap` and the ids of the conversations holding the slots; the CLI prints
the same numbers. There is no fixed wait to retry after — a slot opens when
one of those conversations finishes its turn or is deleted — so a script
should start conversations one at a time and retry a refused start with a
backoff, not a fixed delay.

## What an answer shows you

### An answer with one number

Unless your administrator has turned off the answer card, an answer whose result is one number shows it as a card: the answer in one sentence, the number as a tile with its period and how it changed against the comparison, the bullets that explain it, and **Based on**: the period, the comparison, each filter and when the data was last refreshed. A filter the agent chose on its own judgment, rather than one your question asked for, gets its own chip ("{{ brand }} chose: …"), so you can see what to correct. Where it came from stays in the **Sources** row, and a bullet that rests on one source ends in a link to it; select it to read that source beside the conversation. A table, a breakdown, a trend or an answer without a figure stays ordinary text. Microsoft Teams shows the same card, and so does Slack.

### An answer you can work with

Where your administrator has turned on interactive chat answers, an answer you will work with comes as a view inside the answer instead of a markdown table or a long list: several key numbers, a chart or table you can filter, sort and search, a checklist, a week planner, options side by side, a timeline of runs or progress toward a goal. A definition, a yes or no, one or two figures or a short list still comes as plain text.

- **Charts and tables** have **Expand** to open them larger, **Copy** and **Download CSV**. A filter and the chart or table switch sit in the card they change. On a phone a table becomes a list of cards with its own **Sort by**.
- **Ask about this row** puts that row into the message box as a quoted chip and leaves the box empty for your question.
- **Ticks, picks and filters** are kept in this browser for that chat. They don't change any record, and the view says so.
- **Your next message carries what you selected.** It shows above the message box as a chip you can remove before sending, and on your sent message, so "compare the second and third" works without repeating yourself. Looking at another day or tab is browsing and is never sent.
- **Buttons** in a view only send a message, open a link or copy text. **Choose** in a comparison sends your choice as your message. Anything that changes data still goes through {{ brand }}'s usual steps and approvals.

Slack and Microsoft Teams show the same answer as headings, tables and charts, with the answer's assumptions listed under it. `agnes chat` prints it as text, with a chart's numbers as a table.

### What the answer rests on

When an answer used data, a **Sources** row under it lists what it rested on: a chip for every table it queried, every metric definition it read and every document its searches found, together with the sources the answer names itself. A chip that nothing in the turn actually touched is marked unverified. Select a chip to read what it is beside the conversation.

With the new look, what opens beside the conversation takes the room it needs: a preview of an artifact, a deck or an app gets half the chat area, a source's detail or the agent panel a narrower column. Drag the divider to change the width; it is kept for each kind until you reload the page. On a screen narrower than 1280 pixels a preview folds the navigation to icons while it is open and brings it back when you close it; if you open the navigation yourself in the meantime, it stays as you left it.

**How I got this** opens the steps behind the answer: each query with its SQL (which you can copy), the filters it applied and how many rows it returned, the definitions it read and the documents it matched.

With the new look this is one quiet line, such as "6 sources · 1 not checked". Select it to see the sources grouped by whether they were used, what the answer is based on (the period and what it is compared with), and every assumption, with the ones {{ brand }} chose on its own marked. A key number's own basis lives in the same list rather than under the number.

An answer that cites nothing shows no row, unless it shows a table, a chart or a diagram. Then the row says **none declared**, so a figure with nothing behind it does not pass for a sourced one.

### What you can do with an answer

A finished answer has no row of buttons under it. What you can do with it sits where you would look for it in a messaging app:

- **Copy** is in the **⋯** menu of each message bubble (see the next section).
- **Pin to Home** is in the same menu when the answer is a single number from a query; see [Home](/documentation/home). A single number shown as a key number appears as soon as it is looked up, shows its currency when the data names one (large values are shortened, with the exact value on hover), and has its own Pin to Home in its header.
- **Run details** is in the same menu when the answer came from a scheduled run.
- To keep an answer as an artifact, or to have an agent do the same job again on a schedule, ask for it in your next message. {{ brand }} offers it as a next step where it fits.

To ask the same thing again, send the question again.

The time is shown above a stretch of messages, not on each one: a new time appears when an hour or more has passed since the message before. Hover it to see the exact time.

In a conversation where reactions are not available, such as **Ask** under an app, an answer keeps a quiet row with **Copy** and the thumbs.

### Reacting to a message and replying to it

Every message bubble of {{ brand }} or an agent can take a reaction or a reply, the way a messaging app does. Hover a bubble and three quiet buttons appear beside it: **React**, **Reply** and **⋯**. Right-click the bubble to open the same menu at once (select text first if you want your browser's own menu to copy it). On a touch screen the **⋯** stays in view.

- **React** offers ❤️ 👍 👎 😂 🎉, and more behind the last button. Your reaction sits on the bubble's bottom corner; click it to take it back, or pick another one to change it. When the agent is not busy, it considers a new reaction straight away (the chat shows **Considering your 👍…** for a moment). If the message offered or asked something, a 👍 is your yes: react 👍 to "Shall I build an artifact from this?" and the agent builds it. Any other reaction, such as a 👎, gets no reply; the agent keeps it in mind, so a 👍 tells it you agree with that message and a 👎 that you don't. A reaction you add while the agent is working reaches it at the start of its next turn. A 👍 or 👎 also rates the answer, the way the old thumbs under an answer did, and where your instance offers it, a 👎 opens the short **What was wrong?** card under the answer.
- **Reply** puts a **Replying to** chip above your message box. Your message then shows the bubble you answered as a quote above your words, and the agent reads your message as an answer to that bubble, not to its latest one. Remove the chip to send an ordinary message.
- **Copy** copies the text of that one bubble.

Your own messages take a reply too. Hover one and **Reply** and **⋯** appear to its left (no reactions there). Replying to your own message shows **Replying to yourself** and tells the agent that your new words follow up on that earlier message, which helps when you work on several things at once in one conversation.

In a conversation you can only read, the **⋯** menu stays and offers **Copy**.

### Pointing at a table, artifact or person

Type **@** in the message box to pick one of your agents (or an agent shared with you), a table or an artifact you can see (and, for admins, a person). The pick goes into your message as plain text with its id, so {{ brand }} knows exactly which one you mean. Asking a mentioned agent for something sends it a message; its answer arrives later in the same conversation. The agent you are talking to is not offered, and a conversation about an artifact offers no agents (one about a data app does). A conversation that read data as you can message only your own agents; the agent tells you when a mentioned agent cannot be reached from it.

## The chats list

[Chats](/chats) holds every conversation you have had, with the agent that
ran it and when you last touched it. It is where you find old work and tidy
up.

- **Search** by title, agent name or where the conversation happened.
- **Tabs** pick which conversations you see: **Active** (the default),
  **Pinned** once you have some, **Archived**, or **All**.
  Search looks inside the open tab and offers to show matches from All.
- **Filter** narrows by agent or by where the conversation happened, when
  there is more than one.
- **Display** orders the list: most recent first, oldest first, by name, or
  by agent. Pinned conversations stay at the top.
- **Row menu** (the "⋮" on each row): **Pin** / **Unpin**, **Rename**,
  **Archive** / **Restore** and **Delete**.
- **Several at once.** Tick the checkboxes that appear when you hover over
  rows, then use the action bar that appears to pin, unpin, archive, restore or
  delete them together.

**Archive versus delete.** Archive puts a conversation away: it leaves the
active list, and you can bring it back with **Restore** from the archived
view. Delete removes it for good: the conversation, its messages, the
transcript copy an administrator could open, and what was derived from it.
Only token and cost totals stay, with nothing linking them to you or to the
conversation. When in doubt, archive.

Labels on a row tell you more about it:

| Label | Meaning |
|---|---|
| Archived | Put away; restore it from the archived view. |
| Slack DM, Slack thread, API… | Where the conversation happened, when it was not the web chat. |

A conversation keeps its title automatically once it gets going; rename it
to something you will recognize later. A title is plain text of up to 200
characters: line breaks, control characters and invisible formatting
characters (such as right-to-left overrides or zero-width spaces) are refused.

Where your administrator has turned on [one agent per person](/documentation/your-agent),
your home conversation with {{ brand }} is pinned at the top of the list: your morning brief, schedule
results, artifact updates, the daily digest and questions handed over to you arrive there.

Your pinned and most recent conversations are also listed in the navigation
on every page. Each one is a link: Cmd-click (Ctrl-click on Windows and Linux)
or middle-click opens it in a new tab, and right-clicking shows your browser's
link options, such as opening it in a new window or copying the link. A copied
link opens that conversation for you; anyone else needs it to be shared with
them first.

## Attaching files

Click **+** next to the message box. The top group adds something to this
message; the bottom group sets something up:

| Option | What to use it for | Limits |
|---|---|---|
| Upload files | Data exports (CSV, Parquet, Excel), screenshots, PDFs, Word, PowerPoint, text and Markdown files. Pick several at once; each lands in the conversation the same way as dropping it on the message box. Rename a CSV saved as `.txt` to `.csv` first; save old `.xls` files as `.xlsx` or CSV. | 20 MB each |
| From another chat | Reuse a file you already uploaded in another conversation. | — |
| Artifact | A published document you can read — a report, a dashboard, a write-up — for {{ brand }} to read with your next message. Only where your instance has Artifacts turned on; see [Artifacts](/documentation/artifacts). | 5 per message |
| Spreadsheet to query | A CSV, Parquet or `.xlsx` file {{ brand }} should query like a table. **Query it like a table** is ticked; untick it to just attach the file, and optionally name the table. Whole numbers in a CSV too large for a 64-bit integer keep their exact value. The upload confirmation names any Excel columns loaded as text because they contain mixed types. | 20 MB |
| Skill, agent or plugin | A packaged skill, agent or plugin (ZIP or `.skill`). It goes to [Plugins](/plugins), private to you unless you choose to share it. | 50 MB |
| Connections | See which services {{ brand }} can use for you, and connect more. In an agent's conversation it reads **Connect a service** and connects one to that agent. Only where connections are turned on. | — |

You can also **paste** a file (a screenshot from your clipboard, for
example) or **drag** one onto the conversation. It appears as a chip above
the message box and is sent along with your next message.
After you send, the conversation shows the file as a chip with your question,
and the file appears in the **Files** panel (in the new look, the **Artifacts and
files** list) straight away, even if it is already open. **Show original text** under the message reveals what was sent
to {{ brand }}.

**Attaching an artifact.** Choose **Artifact** and pick from the list of
artifacts you can open (the same ones as at [Artifacts](/artifacts)); the
search box also finds by summary or keywords, and takes a pasted artifact
link. Each pick becomes a chip above the message box — remove one with its
×. When you send, {{ brand }} reads the attached documents before answering,
and the conversation shows the chips with your question. A chip you cannot
actually read (a link someone forwarded without sharing the artifact with
you, for example) is refused: the message is marked **Not sent** with a
**Restore** button, so you can put it back into the box, drop that chip and
send again.
This works in any web chat, including a conversation opened from an
artifact.

Good to know:

- An uploaded file is available in the conversation you added it to, and
  is listed under `uploads/` in that conversation's **Files** panel (on the
  Agents page, the agent panel's **Outputs** card). To use
  it in another conversation, pick it from **From another chat** instead of
  uploading it again.
- A PNG, JPEG, WebP or GIF image in the conversation's own files shows a
  small preview in the **Files** panel, in **Outputs** and in **From
  another chat**, so a screenshot can be told apart without reading its
  name. In **From another chat**, click a preview to see the image at full
  size before you pick it. An animated image, and an image the preview
  cannot be made for, shows the file icon instead.
- With the Copilot engine enabled, the assistant looks at an attached image,
  and at the chart images of an artifact region you select, the same way it
  does on the default engine. A model your administrator added from another
  provider that cannot see images says so and asks you to describe the
  picture instead of guessing.
- A file you attach before sending your first message stays on the message
  when you start a new chat from that empty conversation, and when you switch
  agent before sending. It is only left behind if you open a conversation that
  already exists.
- A file you attach to a conversation that is already running is saved in
  the conversation's workspace under `uploads/`, and the assistant opens it
  there with its own tools. Your original is never changed.
- Two conversations can each have their own file with the same name, for
  example `data.csv`. Each conversation reads its own, and adding a file in
  one never changes the other's. Adding a file with the same name to the
  same conversation again replaces that conversation's file. If you pick a
  file **From another chat** whose name a conversation already uses for a different
  file, it is not added; upload it again under another name to keep both.
- Some formats are not accepted — for example HEIC photos from a phone or
  Outlook `.msg` files. Save them as JPG or PDF first.
- A document or image you attach is also saved to your [Library](/library)
  so it outlives the conversation. Legacy Word `.doc` files and `.svg`
  images stay with the conversation only; when that happens the upload tells
  you, and saving as `.docx` or exporting a PNG gives you a copy that is
  searchable too.
- A file you attach is only for your conversation. It does not change the
  data your organization shares in the Library.

## What {{ brand }} can hand back

Ask for the form you need and {{ brand }} delivers it in one of these ways:

- **In the answer:** text, tables, charts and diagrams appear directly in
  the conversation. A diagram can be expanded, its source copied, or
  downloaded as an SVG image. Unless your administrator has turned off
  full-screen diagrams, the diagram's toolbar (it shows when you point at
  the diagram) offers **Open full screen** instead: the diagram fills the
  screen, fitted to it, and **Zoom in**, **Zoom out** and **Fit to view**
  change its size. Drag it, or scroll, to move it; hold Ctrl (⌘ on a Mac)
  while you scroll to zoom where the pointer is. On the keyboard, `+` and
  `-` zoom, `0` fits it again and the arrow keys move it. Esc goes back
  to the conversation.
- **As a file:** spreadsheets, CSV exports, Word documents, slide decks and
  PDFs appear as a file chip under the answer that made them, with
  **Download** and **Save to Library** (so you keep it after the
  conversation). When you come back to a conversation, the chips return on
  the answer that made each file. Helper scripts an agent leaves next to a
  document do not get a chip, and {{ brand }} asks the assistant to save
  deliverables directly in `outputs/`: a file in a subfolder of it is not listed
  and cannot be restored once the session has ended. Every file of the conversation, scripts
  included, is in the **Files** panel, opened with the **Files** button at the top
  of the conversation. On a phone, tap the "N files" link under the
  conversation title, or **Session files** in the ⋮ menu. Click a file's name
  to preview it. Each file has a **Download** button, and its **⋮** menu shows
  the full name with **Preview**, **Download**, **Save to Library** (**Open in
  Library** once saved) and, for HTML and Markdown files, **Publish as
  artifact**. In the new look the same files, with the same ⋮ menu, are in the
  **Files** section of the **Files** side panel; there is no separate
  **Download** button on a row.
- **As pictures:** when {{ brand }} saves PNG, JPEG, WebP or GIF images,
  they appear as a gallery of thumbnails above the file chips of that answer
  (twelve at first, then **+N more**). Click a thumbnail to open the full
  image. A thumbnail that fails to load says so and can be retried by clicking
  it; an animated GIF shows **Animated** and opens in the preview instead.
  The thumbnails are reduced copies; **Download** gives you the original.
- **As slides:** a PowerPoint deck shows as a chip in the answer. In the
  new look, click it to open the slides in a pane next to the conversation; a
  deck pane you already have open updates to the new deck. In the classic
  look the deck opens by itself in that pane. Click a slide to enlarge it, use the
  arrow keys to page, and **Present** for full screen; Esc steps back. If
  you close the pane in the classic look, that deck stays closed, but the
  next deck still opens.
  Reopen a deck any time by clicking its name in the chip. When a
  conversation has several decks, switch between them in the pane's title.
  On a phone the pane opens only when you tap the deck.
- **As a published page:** if your instance has Artifacts turned on, an
  HTML or Markdown file in the Files panel
  also has a **Publish** action that
  turns it into a page with its own link. See
  [Artifacts](/documentation/artifacts).

Each message also has a copy button, and code blocks can be copied on their
own. A chart {{ brand }} draws always appears as a picture, even when it
writes the chart out as code. To get that source, copy the message.

## Artifacts in a conversation

To open an existing report or dashboard, ask for it by title or by a few
words you remember. {{ brand }} searches the artifacts you can read and
links to the match. If several titles fit, you can choose one in the chat.

If your instance has [Artifacts](/documentation/artifacts) turned on,
{{ brand }} can read a published document in a chat, query its live data,
comment on it or publish a new version of it. The conversation shows this
in two places:

- **In the Sources row of an answer.** When an answer was built from an
  artifact, the artifact appears in the **Sources** row under the answer
  (see [Check where an answer came from](/documentation/asking-good-questions#check-where-an-answer-came-from))
  next to the tables and definitions it used. The chip shows the
  artifact's **title** — never a bare id — with the **version** that was
  read; a live-data query {{ brand }} ran gets its own chip with the
  query's name and **data as of** the time its rows were last computed
  (an answer that only queried the data, without reading the document,
  shows only the query chip). Click a chip to open the artifact. When
  {{ brand }} mentions an artifact by its id in the answer text, that id is
  shown as a link with the title too, as long as it is one of the answer's
  own sources. An artifact the answer names without having read it shows
  as an **unverified** source (the same warning any unverified source
  gets — see the page linked above); one you cannot open is not shown at
  all, not even its id. If your instance has no reader host for
  artifacts, {{ brand }} cites an artifact as plain text, `title (vN)`,
  instead of a link.
- **The "Artifacts in this conversation" strip.** At the head of the
  conversation, above the messages (below the *Discussing:* line when the
  chat was opened from an artifact), a strip lists every artifact this
  conversation has touched — one
  row per artifact, with its title as a link, the latest version involved,
  and what happened: **new version vN** (the chat published it),
  **commented** (click it to open the artifact's comments page, where the
  comment is), **discussed** (the conversation was started from it) or
  **read** (its text or its live data).
  Writes come first. Past two artifacts the strip folds into an **N
  artifacts** button; click it to see them all. The strip covers the most
  recent 500 messages of the conversation and updates as each answer
  completes, and it looks the same after you reload. It empties — and
  disappears — once those recent messages no longer touch any artifact,
  except in a conversation opened from an artifact, which always keeps
  that artifact as **discussed**.
- **In the new look**, there is no strip. The conversation's **Files**
  button counts both and opens the **Files** side panel: artifacts first, writes on top, each saying what
  happened (**Published vN**, **Commented on vN**, **Discussed** or
  **Read vN**), then the conversation's files. Click an artifact to open it
  in a new tab, or a file to preview it beside the chat. The ⋮ menu has
  **Open comments**, **Show beside chat** where available, and the file
  actions (**Preview**, **Download**, **Save to Library**, **Publish as
  artifact**). Past six entries a filter appears at the top. On the Agents
  page the same artifacts head the agent panel's **Outputs** card, above the
  conversation's files and the files from its runs.

Both only ever show an artifact you are allowed to open; otherwise nothing
about it — not even its title — is shown.

## Sharing a conversation

Other users cannot open your conversations. Admins, or on an instance that uses super admin mode only the people given
Transcript access, can read conversation transcripts — see
[Privacy and your data](/documentation/privacy-and-your-data). To share what
you found:

- **Copy transcript.** **Copy transcript** in a conversation's ⋯ menu
  copies the whole thing — your questions, the answers and the
  steps {{ brand }} took — as text you can paste into an email, a document
  or a ticket. This is also the most useful thing to send someone who is
  helping you with a wrong or confusing answer. Each step appears where it happened in the answer,
  with what it was given and what came back (or the error it hit); a very
  long result is shortened and says how long it was. `agnes chat transcript
  <id>` prints the same. Token, cookie, API-key and payment values in the
  request and response headers of a step — including header lines in
  `curl -v` output and `-H` arguments in a command — are masked in the
  copied text, as they are on screen; what is stored for the conversation is unchanged.
- **Share the result, not the chat.** Save a file to your
  [Library](/library) and share it from there (see
  [Finding and adding data](/documentation/finding-data)), or publish it as
  an artifact if your instance has Artifacts turned on.

## Using {{ brand }} from Slack

If your organization has installed the {{ brand }} app in Slack, you can ask
questions there too:

1. **Link your account.** Send the {{ brand }} app a direct message. The
   first time, it replies with a link. Open it while signed in to
   {{ brand }} and click **Link my Slack**. The link expires after 10
   minutes; message the app again for a new one.
2. **Ask in a direct message.** After that, just message the app. Your
   access in Slack is the same as on the web.
3. **Slash commands.** Where your admin enabled them, `/agnes <question>`
   asks a question, `/agnes-new` starts a fresh conversation, and
   `/agnes-status` shows your active sessions with a link to the web chat.
4. **In channels.** In channels your admin has enabled, mention the app in
   a message to get an answer in the thread. Everyone in the channel can read
   the answer, so a channel answer uses only data that you can read and that
   everyone on your instance can read. Data limited to certain people, such
   as a table with a row policy or a SharePoint collection read by document
   permission, is not used there; the app offers to answer in a direct
   message instead. When a channel is connected to an agent, the agent
   answers with the data it is allowed to use, under the same rule; each
   person who mentions it in a thread gets their own conversation with it.

### Answers as cards in Slack

In Slack, an answer arrives as a
card instead of plain text, and it fills in while {{ brand }} writes it:

- Headings, bold text and links look the way they do on the web.
- A list of values, such as "**Total:** 1.2M", shows as labelled fields.
- Each table of an answer is a Slack data table you can search, page through
  and open full size. Links in it stay clickable, a change such as "+12 %" or
  "-$40K" shows as a green or red chip, and a short repeated value such as a
  region shows as a tag. A very large answer shows its later tables as aligned
  text, and a table over 200 rows or 20 columns says how much more is in the
  web chat.
- A chart shows as a picture: bars for a ranking, a line or area for a trend,
  a ring for shares, with the chart's title above it. While the answer is
  still being written you see Slack's own chart in its place. Where the
  Slack app cannot upload images, the chart stays Slack's own chart. Open the
  conversation on the web for the interactive chart.
- Unless the answer card is turned off, an answer whose result is one number
  shows the number large, with its period and its change, and a **Based on**
  line at the end, as on the web. A bullet that names its source links to
  that source in {{ brand }} on the web.
- Only the final answer is shown in the card. What {{ brand }} wrote while it
  was still looking things up is in the web chat.
- The suggested next steps are buttons. Clicking one sends that step as your
  next message, in the same conversation. Only the person whose conversation
  it is can use them.

Slack conversations appear in [Chats](/chats), labelled **Slack DM** or
**Slack thread**. Some things — approving an action, for example — need the
web chat; {{ brand }} posts a link to continue there when that happens.

## Tips

- **One topic per conversation.** A fresh chat for a new question keeps
  answers focused and makes [Chats](/chats) easier to search.
- **Rename and pin** the conversations you will come back to.
- **Save files you want to keep** to your Library rather than relying on the
  conversation.
- **Attach the source when you have it.** A spreadsheet or PDF you already
  have is faster and more exact than describing it.
- **Archive rather than delete** when you are tidying up — you can always
  restore an archived conversation.


## Long messages

One message can contain up to 100,000 characters by default. Past the limit the message box says how long the message is and does not send it; shorten it, or attach the long text as a file instead. A message the server still refuses is not added to the conversation: the chat shows why and puts the text back in the message box. Your admin can change this limit in [Instance settings](/admin/server-config), under `chat.max_message_chars`; the next message uses the updated limit without a restart. The same limit applies when you send from Slack or use the agent API.

## When a conversation is too long

Every AI model reads a conversation up to a fixed size, its context window. When a conversation, together with the files and instructions that come with it, no longer fits, the answer stops and the chat says so instead of offering Try again, which would fail the same way. Start a new chat to keep going. If you attached or pasted a lot of text, attach less or upload it as a file.
