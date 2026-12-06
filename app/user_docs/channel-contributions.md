---
title: Channels where everyone brings their own things
summary: Share your data, tools, skills, files, notes and instructions into a channel; the agent uses each as the person who shared it.
section: Building with {{ brand }}
order: 15
requires: channel_shared_context
---

## What is different from a team channel

In a team channel the agent uses only data every member may read and never anything of any one person. A **contributed channel** works the other way round: each member can bring their own things, and the channel's agent uses them for everyone in the channel. You choose this when you create the channel (`context_mode: contributed`); it cannot be changed later, and team channels stay as they are.

## What you can bring

| Kind | What it is |
|---|---|
| Table, data package, collection | Data you can read, without per-person rules |
| Connection | Read-only tools of a connection you are signed in to, for example your Linear or Slack |
| Skill, plugin | A Store skill or plugin you own or that is approved; the agent reads its instructions |
| File | A file you uploaded to chat (text only) |
| Note | One of your own memory notes, never one captured from your Personal Knowledge Repository; Collaborative Sessions take no notes at all |
| Instructions | Text you write for this channel, such as "report every amount in EUR" |

Every contribution shows who brought it, and the agent says whose it is when it relies on it ("from Matyáš's Linear").

## What you agree to

**The agent uses your contribution as you.** When Ana asks the agent something and it calls your connection, the call runs with your sign-in and your permissions, and what it gets back can appear in the channel. Everyone who is in the channel, or joins it later, can read those answers. You confirm this each time you contribute something.

You can **withdraw** a contribution at any time. It stops at the agent's next use; what was already said in the channel stays, including for people who join later.

## What can never be shared

- Passwords, tokens and keys: there is no way to share a credential, and text that looks like a key is refused.
- Tools that change something (creating, sending, deleting): only read-only tools of a connection can be shared for now.
- Data that looks different to each person (row-level rules, per-document access, data read with each person's own account).
- Anything you cannot use yourself. If you lose access to it, it stops working until you get the access back.

## Who decides what

| | |
|---|---|
| Bring something | Any member, unless the channel allows only owners and managers |
| Change or withdraw your contribution | You |
| Remove someone's contribution, approve or reject one, block an item | Owners and managers |
| Choose which kinds the channel accepts, who may contribute, whether approval is needed | Owners and managers |
| Turn a kind off for the whole instance | Administrators |

When you leave a channel, or are removed, everything you brought stops at once. If you come back, you bring it again.

## From the command line or API

```bash
curl -X POST "$AGNES/api/v1/chat-channels/<channel id>/contributions" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"kind": "instructions", "title": "Currency", "body": "Report every amount in EUR.", "consent": true}'
curl "$AGNES/api/v1/chat-channels/<channel id>/context" -H "Authorization: Bearer $TOKEN"
```
