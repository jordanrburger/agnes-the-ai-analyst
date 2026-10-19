---
title: The {{ brand }} app for iPhone
summary: Talk to your agents from your iPhone - sign in to this instance, open a conversation or a topic, answer approvals and stop an answer.
section: Using Agnes in your tools
order: 26
requires: agent_conversations
---

The {{ brand }} app for iPhone is a small, native way to talk to your agents
when you are away from your computer. It does a few things well:

- shows the agents you can talk to, with a dot on those that have something
  new for you;
- opens an agent's main conversation, lets you switch to one of its topics or
  start a new topic;
- sends your message and shows the answer as it is written, with the agent's
  tool steps folded under **Steps**;
- shows approval and question cards in the conversation, so you can answer
  them with a tap;
- stops an answer that is still running.

Everything else - your Library, artifacts, team channels, your Inbox and
settings - stays on the web. The app needs iOS 17 or later.

## Installing the app

The app is distributed through TestFlight. Ask the person who runs this
instance for an invitation or a public TestFlight link, open it on your
iPhone, install Apple's TestFlight app if you do not have it, and install
{{ brand }} from there. New builds arrive through TestFlight the same way.

## Signing in

1. Open the app and type the address of this instance, for example
   `{{ server_url }}`. The address must start with `https`; the app adds it
   when you leave it out.
2. Press **Sign in**. A browser sheet opens on this instance. Sign in there if
   you are asked to, and approve the request **Authorize the {{ brand }} iPhone
   app**. Only approve it if you just pressed **Sign in** in the app.
3. The sheet closes and the app shows your agents.

Approving creates a personal access token named *Agnes iPhone*, valid for 90
days, and keeps it in the iPhone's keychain, on this device only. When it
expires, or when the server no longer accepts it, the app returns to the
sign-in screen and asks you to sign in again.

## Notifications

After your first sign-in the app explains what notifications are for and then
asks iOS for permission. Allow them to be told when an agent answers or needs
your approval or answer, even when the app is closed. If you refuse, the app
works the same, you just do not get notifications; you can change your mind
later: choose **Turn on notifications** in the account menu of the agents list
(it opens the iPhone's Settings when iOS has already been told no).

Tapping a notification opens that conversation or topic. While you are looking
at the same conversation the app does not show a banner for it. Notifications
only arrive from an instance whose administrator has set them up; see
[Push notifications on your iPhone](/documentation/push-notifications). When
you sign out, the app stops receiving them and clears the ones on screen.

## Talking to an agent

Choose an agent in the list to open your main conversation with it. Pull the
list down to refresh it.

- **Topics.** If topics are on for this instance, the agent's name in the header
  of the conversation is a menu: choose **Main conversation** or one of your
  open topics, or **New topic…** to start one with a title. A dot marks a topic
  with something you have not read. See
  [Topics with an agent](/documentation/agent-topics) for how topics work.
- **Sending.** Type your message and press the send button. The message is
  marked as sent once the server confirms it. If the connection drops before
  that, the app puts your text back in the box and tells you to check the
  conversation before you send it again; it never sends a message twice on its
  own. If the server saved your message but the agent did not receive
  it, the message stays in the conversation and the app says so; ask again in
  a new message if you still need the answer.
- **Stopping.** While the agent is answering, the send button becomes a stop
  button.
- **Approvals and questions.** When the agent asks for your OK or asks a
  question, a card appears in the conversation. Your answer is sent once; the
  card shows that it is on its way until the agent confirms it.
- **Older messages.** Scroll to the top to load earlier messages.

Opening a conversation marks what you have read, the same way as on the web.

## When the connection drops

The app keeps a live connection only while it is open on screen. When you
switch away from it, the connection closes; when you come back, the app loads
the conversation again and reconnects. If the network is gone, a
**Reconnecting…** line and then **Offline** appear above the conversation, and the app
keeps trying.

## Signing out

Open the account menu on the agents list and choose **Sign out**. The app
asks the server to revoke its token and removes it from the iPhone either way.
If the server could not confirm the revocation, the app tells you; revoke the
token yourself on [your profile](/me/profile#tokens), under **Personal
Authentication Tokens**.

## If something does not work

- **Agents are off on this instance.** Agent profiles or agent conversations
  are switched off; ask an administrator.
- **You do not have access to chat.** Your account can sign in but is not
  allowed to chat; ask an administrator for access. Signing in again does not
  change this.
- **Topics are missing.** Topics are switched off on this instance; your main
  conversation with each agent still works.

## Tips

- Use a topic per matter you follow on the go, so you can catch up on one of
  them without scrolling through everything else.
- Long tool output stays folded under **Steps**; open it only when you want to
  check how the agent got its answer.
