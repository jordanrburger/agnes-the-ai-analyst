---
title: Chatting with {{ brand }} in Microsoft Teams
summary: Find the {{ brand }} bot in Teams, link your Teams account once, then ask questions in a 1:1 chat. Send new to start over.
section: Using Agnes in your tools
order: 22
requires: teams_bot
---

When your organization has set up the Teams bot, you can chat with
{{ brand }} in Microsoft Teams, in a 1:1 chat, the same way you chat with it
on the web.

## Find the bot in Teams

In Teams, open **Apps** and look under **Built for your org** for the name
your admin gave the bot. Add it, and Teams opens a 1:1 chat with it. If you
cannot find it, ask your admin; they may also have added it for you already.

The bot works only in a 1:1 chat. It does not answer in group chats or
channels.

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
works, Teams shows that it is typing. The first answer in a new conversation
can take several seconds; later ones come faster.

All your messages to the bot belong to one conversation, so {{ brand }}
remembers what you asked before. To start over on a new topic, send `new`
(or `/new`). Your next message then starts a new conversation. The old one is
archived, not deleted.

Answers arrive as formatted text. An answer with a table or a chart arrives
as a card: the table keeps its columns (up to 30 rows, with a note for the
rest) and the chart is a picture. When {{ brand }} suggests follow-up
questions, they show as buttons under the answer; click one to ask it. The
**Open in web chat** button opens the conversation in {{ brand }} on the web,
where it is listed with your other chats and marked **Teams DM**, and shows
the full answer.

## Approvals and questions

Sometimes {{ brand }} needs your approval before it does something, or asks
you a question. Teams does not show these. Instead, the bot sends a message
with a **Continue on the web** link. Open it to allow, deny or answer. If
nobody answers, the request expires on its own.

## Privacy

Your 1:1 chat with the bot is your own conversation, like a chat you start on
the web. {{ brand }} answers with your access: it sees only the data you can
see, and other people in Teams do not see your chat. For what {{ brand }}
keeps about your conversations, see
[Privacy and your data](/documentation/privacy-and-your-data).

## Tips

- Send `new` when you change topic. A fresh conversation keeps answers
  focused and faster.
- Ask for a short summary in Teams, then open the web chat for the details.
- To set up the bot for your organization, see
  [Admin guide: setting up the Microsoft Teams bot](/documentation/admin-teams).
