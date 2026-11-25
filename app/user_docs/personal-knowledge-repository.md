---
title: Your Personal Knowledge Repository
summary: Keep a private copy of your Scout vault in {{ brand }}, which only you can fetch, push and search, with the folders you choose never leaving your computer.
section: Help and privacy
order: 17
requires: knowledge_repository
---

## What it is

Scout keeps its notes about your work (people, projects, decisions, action items) in a git repository of Markdown files on your computer, which Scout calls the vault. Your **Personal Knowledge Repository** is a copy of that vault hosted by {{ brand }} for you alone. Your computer keeps the full vault; the hosted copy is a git remote you push to and fetch from.

It is yours:

- Only you can fetch or push it, with your own sign-in or personal access token. Nobody else can even address it: its address has no name in it and always means "the repository of whoever is asking".
- Admins cannot read it. They see how large it is and when it last changed, and they can erase it, for example when you leave. They never see a file or a file name.
- While the feature is on, an agent's token, a token from a chat sandbox or a connector, and an admin viewing {{ brand }} as you all get "not found".
- The people who run the server machine can read its disk, as with any data on that machine.

Whether you can create one depends on your organization: an admin turns the feature on and offers it to chosen groups. While it is off, `agnes knowledge-repo` answers `knowledge_repository_disabled` ("Personal Knowledge Repositories are not turned on on this instance (knowledge_repository switch)"), git answers "not found" and your agent is not offered the tools that search and read it.

## Creating it and pushing to it

Create it from the command line:

```bash
agnes knowledge-repo create
```

`agnes knowledge-repo status` shows its clone address, its size, the last push and your Local-Only Paths. Add it to your vault as a git remote and push your notes:

```bash
git remote add agnes https://<your-agnes-host>/knowledge-repository.git
git push agnes main
```

When git asks for a password, give it your personal access token (any user name works). A push must move `main` forward: other branches, tags, deleting `main` and rewriting its history are refused.

`agnes knowledge-repo delete --yes` deletes the hosted copy for good. The vault on your computer is not touched.

## What reaches {{ brand }} and what stays on your computer

Your whole vault syncs, your personal notes and inbox included. Scout marks notes in `knowledge-base/personal/` and `.scout-inbox/` private by default. The mark travels with the note, and like everything else in the repository, the note is readable by you alone.

Only machine plumbing never reaches {{ brand }}, and you cannot change that: Scout's logs, cache and state (except its schedule, id map and privacy policy), `.claude/`, `.venv/`, `.obsidian/`, `.pytest_cache/`, `.mcp.json` and `.env` files. These, and any folder or file you add yourself, are your **Local-Only Paths**. Scout adds a vault's trading folders when you link it. A push that adds or changes a file under a Local-Only Path is refused with `local_only_path_pushed`, and nothing from it is kept. The check ignores upper and lower case.

```bash
agnes knowledge-repo local-only list
agnes knowledge-repo local-only add trading/
agnes knowledge-repo local-only remove trading/
```

A folder ends with `/`; anything else is one file. You can remove only the paths you added. If you add a path that is already in the hosted copy, {{ brand }} removes those files from `main` in a commit of its own. Older commits still hold them; deleting and re-creating the repository is the only way to remove them from its history.

A push carrying a file that usually holds secrets (`.env` files, `.mcp.json`, `*.pem`, `id_rsa` keys, anything under `.scout-secrets/`) is refused with `secret_file_pushed`. A file or a repository larger than your organization allows is refused with `repository_too_large`.

## Searching your notes from {{ brand }}

After every push, {{ brand }} indexes your repository so you can search it. From the command line:

```bash
agnes knowledge-repo search "vendor discount"
agnes knowledge-repo read knowledge-base/people/sam.md
agnes knowledge-repo links sam
```

`search` finds notes by their words (and by meaning, when your organization has turned that on), `read` shows one file, and `links` shows the notes a note links to and the notes that link to it. Every result is marked as coming from your repository. Private notes are included, because they are yours. The general knowledge search never looks in your repository. The note text is printed between fence lines that mark it as data rather than instructions, so an assistant reading the output treats it that way; `read --raw` prints only the text, for example to save it to a file.

Your own agent can search and read your repository too, but only in a conversation that is yours alone: a conversation you started, with no agent or with an agent you own, that nobody else has joined. The first time your agent reads your repository in a conversation, that conversation becomes private to you:

- Nobody else can read, join or drive it.
- Admins can see that it exists, but not its messages.
- Its text is not sent to your organization's tracing system, even if that system normally records conversations.

The same holds for what that conversation passes on: a conversation it hands work to, and a thread your agent posts in from it. Nothing from it is suggested as knowledge for everyone.

In a Slack direct message with your own agent, it can read your repository too, but it leaves out every note that is private, because its answer is posted in Slack. That includes your personal notes and inbox, which are private unless you marked them otherwise.

Anywhere else, for example in a conversation on someone else's agent, in a shared conversation or in a channel, your agent is told it cannot read your repository there, and nothing changes. Ask in a conversation of your own.

## Notes from your repository

When your organization turns this on, {{ brand }} also reads your repository into your own notes, the same notes your agent keeps about you in chat. After each push it reads the pages you changed among your people, personal, topic, project and source pages, and writes down what an assistant working for you should know about you and your own work, for example "The user owns the Q3 pricing review". It never reads your daily action items.

- **At most five notes per push** (your organization may set another number), so one push never floods your notes. Each note says which page it came from.
- **Only about you.** A statement about someone else, such as "Jana is on leave in November", is left out; "The user covers Jana's accounts in November" is about you and is kept.
- **Your setting decides.** A check keeps only a fact about you that is not sensitive; an instruction, such as "Always answer in French", or a sensitive statement is left out. Under **Save automatically** a kept note is saved and you see "Remembered" with Undo; under **Ask before saving** it waits for you on your notes page. With memory about you turned off, nothing is read.
- **They follow your pages.** When you delete a page, move it into a Local-Only Path, or change it so it no longer says what a note says, that note is retired. A page you mark private keeps its notes, which stay yours alone.
- **They stay with you.** These notes reach only your own conversations that are yours alone, on your default agent or an agent you own, which makes such a conversation private the way a repository read does. A Slack direct message, a shared conversation and someone else's agent never receive them, they cannot be shared with an agent, and nothing suggests them as knowledge for everyone. You can suggest a saved one yourself only when its page is labelled normal and its effective sharing scope is the whole organisation: its front matter says `federation_scope: org`, sharing is turned on in your vault, and its folder may be shared that widely (people notes and meeting notes may not); if the page turns private later, a suggestion still waiting for review is taken back.

To read the pages you have not changed since, start the first import yourself:

```bash
agnes knowledge-repo capture backfill
agnes knowledge-repo capture status
```

`backfill` reads ten pages at a time until none is left; `status` shows how many pages are read and how many notes are saved or waiting. If you write many notes at once, the usual hourly limit on new notes pauses it for an hour.

## One writer at a time

Scout may run on your laptop, and later in {{ brand }} too. Only one of them may write your repository at a time. Whichever writes takes the **writer lease** first, holds it while it works, and gives it back when it is done. Scout does this for you once it supports the lease; you can also do it by hand:

```bash
agnes knowledge-repo lease status
agnes knowledge-repo lease acquire
agnes knowledge-repo lease release --token <token>
```

`acquire` prints a token and a generation number. Send both with every push:

```bash
git -c http.extraHeader="X-Agnes-Lease-Token: <token>" -c http.extraHeader="X-Agnes-Lease-Generation: <generation>" push agnes main
```

- **The first lease turns the rule on.** Until anyone takes a lease on your repository, pushes work without one, so an older Scout keeps syncing. From the first lease on, a push without the lease is refused with `repository_lease_not_held`, and this never switches off.
- **When someone else holds it,** taking it answers `repository_lease_held` and names the holder, for example your laptop, and until when.
- **A lease runs out** after 20 minutes unless its holder renews it (`agnes knowledge-repo lease renew --token <token>`; your organization may set another length). Once it has run out, another place may take it over. A push with a lease that ran out, was given back or was taken over is refused with `repository_lease_lost`: take the lease again and fetch before you write.
- **A stuck lease,** for example after a laptop died mid-run, is freed with `agnes knowledge-repo lease release --force`. The old holder can then never push again. Admins cannot free or take your lease.

## Sharing part of it

When your organization turns this on, you can open a folder or a note to named colleagues, from Scout on your laptop. They then [read it as notes shared with them](/documentation/shared-with-me), and {{ brand }} records which notes they were shown. Admins reading the audit log can see those note paths, never the notes themselves. Private notes, your Local-Only Paths, your people notes, your daily action items and your session logs are never shared, whatever folder they sit in. Neither is a note built from a note someone shared with you (its front matter `source:` names `shared:…`), nor an agent's text you accepted but have not promoted (a `source: delegate:…` note, or a note under `knowledge-base/from-agents/` without `promoted_from`).

### What you share, who read it, and stopping a share

Your repository page in {{ brand }} (**Your repository**, at `/me/knowledge-repository`) has a **Shared Areas** section with what you share, who was shown what, and a **Stop sharing** action. The same is on the command line:

```bash
agnes knowledge-repo shares
agnes knowledge-repo share-reads --since 2026-11-01
agnes knowledge-repo shares stop "knowledge-base/projects/agnes/**" --person michal@example.com
```

- **`shares`** lists each folder or note you share, the people and groups it names (with each group's current members), how many notes it shares, and how many notes under it are left out because they are private. It also lists your stops: the ones in force, including stops on a folder your vault no longer lists, and the ones cleared in the last 30 days, so a clear you did not expect shows.
- **`share-reads`** lists who was shown which note, when, and from where: opened in full (`read`) or as a snippet in a search result (`shown in search`). It never shows what they searched for. A read by someone who joined a group after you shared with that group is marked. It shows the newest reads first; the `--cursor` it prints at the end pages back to older ones.
- **`shares stop`** stops a share for everyone, or with `--person` for one person (named on it, or a member of a group it names) or one group (`group:<id>`). It is in force from their next read, before your laptop syncs, and it also covers notes you later add to that folder.

{{ brand }} can only stop a share. Sharing a folder, or adding a person, stays `scoutctl kb share` in your vault, with its preview and its warning. A stop stays in force even though your vault still lists the share, and no sync undoes it. Running `scoutctl kb share` again at your keyboard ends it.

If your vault syncs `scout-config.yaml`, {{ brand }} also writes the narrower share into its privacy settings in a commit of its own, under the writer lease. `agnes knowledge-repo status` then shows the commits waiting on top of your last push, and Scout pulls them before it next writes. If your vault keeps `scout-config.yaml` on your laptop, the stop lives in {{ brand }} only and Scout shows it as stopped in {{ brand }}.

What someone already read stays with them.

## What else to know

- If you turned on session telemetry with `agnes telemetry enable`, it records what Claude Code does in every folder, including your vault, and admins can read that. See [Session telemetry](/documentation/session-telemetry).
- Erasing your account also erases your repository.
