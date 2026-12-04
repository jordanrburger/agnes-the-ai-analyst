---
title: Chatting with {{ brand }} in Microsoft Teams
summary: Find the {{ brand }} bot in Teams, link your Teams account once, then ask questions in a 1:1 chat or by mentioning it in a channel. Send new to start over and stop to stop an answer.
section: Using {{ brand }} in your tools
order: 22
---

When your organization has set up the Teams bot, you can chat with
{{ brand }} in Microsoft Teams, in a 1:1 chat, the same way you chat with it
on the web. Where your admin has enabled it, you can also @mention it in a
channel or a group chat.

## Find the bot in Teams

In Teams, open **Apps** and look under **Built for your org** for the name
your admin gave the bot. Add it, and Teams opens a 1:1 chat with it. If you
cannot find it, ask your admin; they may also have added it for you already.


## Link your Teams account

The bot answers only once your Teams account is linked to your {{ brand }}
account. You do this once.

1. Send the bot any message. It replies with a link.
2. Open the link and sign in to {{ brand }} if you are asked to.
3. The page **Link your Microsoft Teams account** shows two accounts: your
   Microsoft Teams account and your {{ brand }} account. Check that both are
   yours, then choose **Link my Teams account**.
4. Go back to Teams and send your question.

The link works once and for 10 minutes. If it has expired or was already
used, the page says so; send the bot another message to get a new link. If
you ask for several links in a short time, the bot asks you to use the
newest one.

Your {{ brand }} account has one linked Teams account. Linking a Teams
account again replaces the earlier link.

If the bot replies that you don't have access to chat yet, ask your admin to
give your group access to chat.

## Chat

Write to the bot as you would write in [New chat](/chat). While {{ brand }}
works, Teams shows that it is typing. In a channel, where Teams shows no
typing, a "working on it" note appears as soon as {{ brand }} takes your
question, and the answer replaces it. The first answer in a new conversation
can take several seconds; later ones come faster.

To stop an answer while {{ brand }} is still working on it, send `stop` (in a
channel or a group chat, mention the bot with `stop`). The bot replies
"(stopped)" with a link to the conversation on the web, where the part
written before the stop is kept.

All your messages to the bot belong to one conversation, so {{ brand }}
remembers what you asked before. To start over on a new topic, send `new`
(or `/new`). Your next message then starts a new conversation. The old one is
archived, not deleted. When a conversation cannot continue, for example
because your plugin access changed since it began, the bot tells you so;
send `new` in a 1:1 chat, or start a new thread in a channel.

Answers arrive as formatted text. An answer with a table or a chart arrives
as a card: the table keeps its columns (up to 30 rows, with a note for the
rest) and the chart is drawn by Teams itself, so it matches your theme and
shows each value when you point at it. Where the answer card is turned on,
an answer whose result is one number shows it the way the web chat does: the
number large, with its period and its change against the comparison, and a
**Based on** line under the answer; a bullet that names its source links to
that source in {{ brand }} on the web. When {{ brand }} suggests follow-up
questions, they show as buttons under the answer; click one to ask it. The
buttons work only for the person who asked and only in the current
conversation: after `new`, or for someone else, the bot says so instead of
asking. Each answer links to **Open in web chat**, which opens the
conversation in {{ brand }} on the web, where it is listed with your other
chats and marked **Teams DM**, and shows the full answer.

When {{ brand }} creates files during an answer, the bot sends download
links for them in your 1:1 chat. The links expire after a while; the files
stay in the conversation on the web. In a channel or a group chat, the bot
only says how many files there are and links to the conversation on the web.

## In a channel or a group chat

Mention the bot (type `@` and its name) in a channel post or a group chat
message to ask it there. It answers only where your admin has enabled it; if
a place is not enabled, the bot tells you so in your 1:1 chat with it.

- **In a channel**, the bot answers in the post's thread. The thread is your
  conversation: mention the bot again in the same thread to follow up. Others
  can read the answers but not continue your conversation; when they mention
  the bot, it asks them to start their own post.
- **In a group chat**, each person has their own conversation with the bot.
  Mention it and write `new` to start yours over.
- Everyone in the channel or chat reads the answers, so the bot does not use
  sign-ins that act as you personally there, and it uses only data that you
  can read and that everyone on your instance can read. Data limited to
  certain people is not used; the bot offers to answer in your 1:1 chat
  instead.
- Notices meant only for you (a link to connect your account, that you have
  no access, that you sent too many messages) arrive in your 1:1 chat. If the
  bot cannot reach your 1:1 chat, it posts a short generic note in the
  channel instead and never includes the private part.

In {{ brand }} on the web, these conversations are marked **Teams**.

## Approvals and questions

Sometimes {{ brand }} needs your approval before it does something, or asks
you a question. You answer these on the web: the bot sends a message that
says what needs your approval (the command, the plan or the change) or what
{{ brand }} is asking, with a **Continue on the web** link. Open it to allow,
deny or answer. Once it is decided, the bot says how. If nobody answers, the
request expires on its own.

When a long task reaches the number of tool calls one answer may use, the
bot asks you to send `continue` (in a channel or a group chat, mention the
bot with `continue`).

## Privacy

Your 1:1 chat with the bot is your own conversation, like a chat you start on
the web. A conversation in a channel or a group chat is read by everyone
there. {{ brand }} answers with the part of your access that everyone on the
instance shares: it uses only data you can read and everyone on the instance
can read. Data limited to certain people, such as a table with a row policy, a
SharePoint collection read by document permission, or a connection that signs
in with a person's own account, is not used there; ask in a 1:1 chat instead.
Files you saved in your own chats are not available in a channel either. Other people in Teams do not see your 1:1 chat. For what {{ brand }}
keeps about your conversations, see
[Privacy and your data](/documentation/privacy-and-your-data).

## Tips

- Send `new` when you change topic. A fresh conversation keeps answers
  focused and faster.
- Ask for a short summary in Teams, then open the web chat for the details.
- To set up the bot for your organization, see
  [Admin guide: setting up the Microsoft Teams bot](/documentation/admin-teams).
