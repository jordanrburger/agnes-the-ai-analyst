---
title: Notes shared with you
summary: Search and read the notes colleagues share with you from their Personal Knowledge Repositories, in your own private conversations or on your own token.
section: Help and privacy
order: 18
requires: knowledge_repository_sharing
---

## What it is

A colleague who keeps a [Personal Knowledge Repository](/documentation/personal-knowledge-repository) can open parts of it to you. Each part is a **Shared Area**, a folder or a single note. The owner chooses it in their own Scout vault and names you, or an {{ brand }} group you both belong to.

You can search and read what is shared with you, read-only. You see nothing else of their repository: no file names, no counts, no search hits from the rest. Every note is labelled with whose it is and who else it is shared with, for example *Jordan Burger's repository, shared with you and Michal Hruska*.

## Reading what is shared with you

From the command line:

```bash
agnes knowledge-repo shared
agnes knowledge-repo shared search "memory rollout"
agnes knowledge-repo shared read jordan@example.com knowledge-base/projects/agnes/plan.md
```

`shared` lists who shares notes with you and the folders and counts. `shared search` finds notes by their words (and by meaning, when your organization has turned that on); `--owner` limits it to one person. `shared read` shows one note. `--json` and `--owner` work before or after `search`. Your agent has the same three tools: `shared_with_me`, `shared_knowledge_search` and `shared_knowledge_read`. It is offered them only when something is shared with you.

A link in a note that is still a link points to a note shared with you, and `shared read` opens it as the link names it: `[[design]]` opens with `shared read jordan@example.com design`, and the answer shows the note's full path. When a name fits more than one note shared with you, such as `design` with both `projects/agnes/design.md` and `projects/scout/design.md` shared, the answer lists their full paths to choose from instead of opening one. A link to something you cannot see shows its text only, never where it points. `[[people/sam|Sam Novak]]` reads as `Sam Novak`. Asking for a note that is not shared with you answers the same way whether or not it exists.

## Where you can read them

Shared notes stay with you:

- **On your own sign-in or token, or in a conversation that is yours alone:** one you started, with no agent or an agent you own, that nobody else has joined. The first shared note your agent reads there makes that conversation private to you. Nobody else can read, join or drive it, and admins see that it exists, not its messages.
- **Not anywhere else.** In a Slack direct message, a shared conversation, a channel or a conversation on someone else's agent, your agent is told it cannot read them, and nothing changes. Ask in a conversation of your own.

## What is recorded

{{ brand }} records, for the owner, which of their notes you were shown and when: opened in full, or as a snippet in a search result. It never records what you searched for, only a scrambled form of the words. The record is in the audit log, where admins can see the note paths too, never the notes themselves.

## When a note stops being shared

- The owner stops the share in {{ brand }}, or with `scoutctl kb unshare`: it stops at once, at your next read.
- The owner removes you from a share, or marks a note private, by editing their vault on their laptop: it stops at their next sync.
- You leave a group the note is shared with, your account is deactivated, or the owner leaves it: it stops at once.

What you have already read stays with you, and the owner knows this.

## Who can read a share

Only people named on it, and members of a named group the owner also belongs to right now. Being an admin gives no access: an admin who is not named sees nothing, viewing {{ brand }} as a named person sees nothing, and a named person who is also an admin reads as that person. A group that stands for a role or for everyone admits nobody, and neither does a note marked for the whole organisation. A token of an agent or a service account reads nothing.

Your organization turns this on with the `knowledge_repository_sharing` switch. While it is off, `agnes knowledge-repo shared` answers `knowledge_repository_sharing_disabled` and your agent is not offered the tools.
