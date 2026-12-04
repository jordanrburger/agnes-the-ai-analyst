---
title: "Collaborative Sessions: one session, several people, each with their own harness"
summary: Promote a conversation of yours into a session other people join, each lending a read-only part of their harness under their own guard rails.
section: Building with {{ brand }}
order: 16
requires: collaborative_sessions
---

## What a Collaborative Session is

In a chat, open **⋯** and choose **Make collaborative** to start one, or **Collaborative Sessions** to see yours and the invitations waiting for you. A session opens in the chat page with the main session and your own member session listed beside it. Everything also works from the command line (`agnes collab`, `agnes channel`).

A **Collaborative Session** is one session that several people work in with one agent. You start it by promoting a conversation of yours and inviting people; the conversation itself stays as it is.

Everyone who accepts **lends what they pick**: connections they are signed in to, the tables and collections they can read, their Store skills. Nothing they leave unticked is lent, and memory notes, standing instructions and the Personal Knowledge Repository are never lent. Every use runs **as that person**, with their own access, and is checked against **their guard rails** first. Only tools that read are lent: nothing in a harness can create, send or delete anything. The names and columns of the tables and collections you lend are visible to the session's agent without a guard-rail check; reading what is in them is checked.

It is built on [channels where everyone brings their own things](/documentation/channel-contributions): instead of sharing items one by one, each member picks what they lend at once and sets the rules in one document.

## Promote a conversation

Pick a conversation of yours and give the session:

- a **title**, and a **goal** if the title does not say what the session is for (the goal is what every use is checked against);
- the **people to invite**, by email, at most 20 at a time;
- your **own guard rails**, because you lend your harness too;
- optionally one artifact the conversation wrote, to work on together.

You confirm the consent below. The session's main session starts with the messages of your conversation, and you become its owner. A private chat, or one that read your Personal Knowledge Repository or SharePoint files, cannot be promoted, because everyone you invite would read it.

## When you are invited

The invitation arrives in your inbox, and by Slack or Telegram where you linked one. It shows who invited you, their note, the session's goal, and **guard rails drafted for you**, such as "only for work on this session's goal". In the chat, the form starts from your Sharing Rules instead if you have set any; `agnes collab accept` without `--guard-rails` keeps the drafted text and never uses them. Nobody else sees the draft, but **once you accept, every member can read your guard rails**, so take out anything you would not show them. Change them as you like, then accept with the consent below. You can also decline.

## Guard rails

Your guard rails are **one Markdown document per person and session**: plain words such as "my Linear only for issues of the platform team" or "no salary data". You can change them at any time; the change applies from the next use of your harness. They bind every use of your harness for the other members and everything the agent does in the main session. In your own member session your own harness is yours only when you asked: a turn you started with your own message has no guard rails and no questions. A turn another session started there, by sending a message or a request, is checked against your guard rails like anyone else's use, as that sender's use. Your guard rails are read by a model, so treat them as a strong check, not a guarantee; what you must not share, don't lend.

Never put a password, token or key in your guard rails; text that looks like one is refused.

Before the guard rails are read, fixed rules refuse any call that would change something and any tool named for deleting, granting, sending or administering. Then a decision function reads your guard rails and answers allow, refuse or **ask**. When it asks, you get a question in your inbox and in `agnes collab questions`, with the use, who asked and the answer it proposes; your answer is kept, so the same use is not asked again, and the agent goes on by itself. Allowing a use covers only the person who asked; the same use for someone else comes back to you. Refusing covers everyone. When it refuses, the refusal is final for the agent, but not for you: the refused use is in your questions too, and you can **allow it anyway** — you take the responsibility, your answer goes into the main session in your name, and the agent retries. Nobody else can overturn a refusal on your harness. When the decision function cannot answer at all, including when no AI model is set up on the instance, the use is refused.

**Uses of what you lend.** In the session, **Uses of what you lend** lists every use of your things, newest first: the call, who asked, and the decision with its reason (`agnes collab uses <session id>`). **Your guard rails** changes what you lend and your rules (`agnes collab scope`, `agnes collab guard-rails`).

## The main session and member sessions

- The **main session** is where the agent does the shared work. Only agents write there: a message you post into it is refused and you are pointed to your own member session. What you agree on in your member session, your agent carries into the main session.
- Every member also gets their own **member session** beside the main session. It is private: only that member reads and writes in it. The other members and the main session's agent don't read it; only what you agree to send, through your agent, reaches the others. One exception: when the agent there uses another member's harness, that member sees the call, its arguments, and the reason for the decision, which can reflect what you asked. They don't see your message.

The agent says whose harness it relies on, so you can see which person's access an answer came from.

## Your member session

Your member session is where you work in the Collaborative Session. You talk with the session's agent there, and it keeps you up to date and carries your work to the others.

- **What changed since you last looked.** When you open your member session and ask the agent, it starts from what is new since you last read the main session, and what is asked of you. Ask it "what changed since yesterday?" or "what is required of me?".
- **Requests for you.** The main session's agent can address a request to you, such as "confirm the GCP numbers for September". It arrives in your member session as a message from the main session, you get a notice in your inbox, and the request stays open until the main session's agent receives your answer and closes it.
- **Carry your view into the main session.** Work out your view with the agent. When you agree with a text, the agent shows it to you and, on your yes, posts it into the main session as a message from your member session. The main session's agent then works with it.
- **Messages between sessions.** The agent in your member session can send a message into another member's session, for example to ask Petr's session about the finance numbers. That member gets a notice, and the agent in their session answers; when it is not sure what they would say, it asks them first and answers once they agree. An answer to such a message does not start another answer in return, so two sessions never keep answering each other.
- **Other people's member sessions.** You never see them, and they never see yours. What another member's agent sends you arrives in your own member session, and what yours sends them arrives in theirs.

## Leaving

You can leave at any time with `agnes channel member remove <session id> <your user id>`. **Your harness stops at once**: the agent can no longer use anything of yours, and an answer it is writing for you ends. What was already said in the session stays, including for people who join later, but you can no longer read the session. The main session notes that you left. Your harness is what you can use right now: sign out of a connection or lose access to a table, and it drops out of your harness until you have it again.

If the session has an artifact, the editor access joining gave you ends too. In the rare case that fails you still leave, you may keep that access, and the audit log records it.

The last owner of a session cannot leave it.

## Removing someone

The owner, and a manager, can remove a person from the session with `agnes channel member remove <session id> <their user id>`. Only an owner can remove another owner. As when someone leaves, their harness stops at once, an answer the agent is writing for them ends, and what they already said stays. The main session notes that they were removed.

## Archiving a session

When the work is done, the owner or a manager can archive the session with `agnes collab archive <session id>`. A running answer ends, and nobody can write in the session or use anyone's harness through it again. Its members can still read it (`agnes collab list` marks it archived), and the editor access to the session's artifact that joining gave them ends. You cannot undo archiving.

## What you agree to

When you promote a conversation or accept an invitation, you confirm this:

> Accepting lends what you pick to this session: the connections you tick (only their tools that read), the data you can read if you tick it, and your Store skills if you tick them. Every use runs as you, with your own access, and is checked against your guard rails first; if that check cannot run, the use is refused. Everyone who is or later becomes a member reads the main session, so what the session's agent gets through your harness can appear there, and every member can read your guard rails. You can change your guard rails at any time and leave at any time: your harness stops at once, what was already said stays.

## From the command line

```bash
agnes collab list                                   # your sessions and the invitations waiting for you
agnes collab show <session id>                      # members, harnesses, guard rails, invitations
agnes collab promote --conversation <id> --title "CEO report" \
  --invite petr@example.com --guard-rails "Only for work on this report." --consent
agnes collab invite <session id> --invite ana@example.com --message "Please check the finance part"
agnes collab accept <session id> <invitation id> --consent           # keeps the drafted guard rails
agnes collab accept <session id> <invitation id> --guard-rails-file rails.md --consent
agnes collab decline <session id> <invitation id>
agnes collab cancel-invitation <session id> <invitation id>
agnes collab guard-rails <session id>                # print yours
agnes collab guard-rails <session id> --file rails.md   # replace them
agnes collab options                                 # what you could lend
agnes collab scope <session id> --lend-connection <id> --lend-data   # what you lend now
agnes collab uses <session id>                       # every use of what you lend
agnes collab archive <session id>                    # owners and managers; asks first, --yes skips
```

Read and write in the main session or a member session with `agnes channel messages <thread id>` and `agnes channel post <thread id> "<text>"`. Leave with `agnes channel member remove <session id> <your user id>`. Every command takes `--json`.

## From your AI assistant

An AI assistant connected to {{ brand }} over MCP can only read for you: your sessions and the invitations waiting for you (`collaborative_sessions_list`), one session (`collaborative_session_get`), your guard rails in a session (`collaborative_session_guard_rails_get`) and the guard-rail questions asked of you (`collaborative_session_questions`). It reads as you, with your access. Promoting a conversation, inviting people, accepting or declining an invitation, changing your guard rails and answering a guard-rail question are yours to do, with `agnes collab …`: accepting with guard rails, and answering a question, is your approval, and an assistant never gives it for you.
