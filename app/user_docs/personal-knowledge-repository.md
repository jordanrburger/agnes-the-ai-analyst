---
title: Your Personal Knowledge Repository
summary: Keep a private copy of your Scout vault in {{ brand }}, which only you can fetch and push, with the folders you choose never leaving your computer.
section: Help and privacy
order: 17
requires: knowledge_repository
---

## What it is

Scout keeps its notes about your work (people, projects, decisions, action items) in a git repository of Markdown files on your computer, which Scout calls the vault. Your **Personal Knowledge Repository** is a copy of that vault hosted by {{ brand }} for you alone. Your computer keeps the full vault; the hosted copy is a git remote you push to and fetch from.

It is yours:

- Only you can fetch or push it, with your own sign-in or personal access token. Nobody else can even address it: its address has no name in it and always means "the repository of whoever is asking".
- Admins cannot read it. They see how large it is and when it last changed, and they can erase it, for example when you leave. They never see a file or a file name.
- An agent's token, a token from a chat sandbox or a connector, and an admin viewing {{ brand }} as you all get "not found".
- The people who run the server machine can read its disk, as with any data on that machine.

Whether you can create one depends on your organization: an admin offers it to chosen groups.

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

## What else to know

- If you turned on session telemetry with `agnes telemetry enable`, it records what Claude Code does in every folder, including your vault, and admins can read that. See [Session telemetry](/documentation/session-telemetry).
- Erasing your account also erases your repository.
