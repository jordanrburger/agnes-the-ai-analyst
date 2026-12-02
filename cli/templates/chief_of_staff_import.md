# Give my agent what this laptop knows about me

Goal: my own agent in Agnes (my Default agent) learns who I am, what I work on and how I work from what I already did and wrote down on this machine, so it does not ask me again. It gets only the items I approve, each one short, in my own words, with no secret in it.

Extra places to look: the ones I name when you ask.

## What to read

Read only; change nothing on this machine.

- `~/.claude/CLAUDE.md`, and the `CLAUDE.md` and `CLAUDE.local.md` of the projects I work in (start with the current directory and the repositories I touched in the last weeks).
- My Claude Code memory: `~/.claude/projects/*/memory/*.md`, and `MEMORY.md` in each of those folders. There can be hundreds of files: first list each file's `type` and `description` from its front matter, then read every `user` and `feedback` note and the `project` notes about my role, my team and the work I lead; skip the notes about one repository's code.
- My personal skills: `~/.claude/skills/*/SKILL.md` whose description says it is about me (my preferences, how I work).
- My Claude Code sessions: the transcripts in `~/.claude/projects/*/*.jsonl` changed in the last 30 days (see "Read my sessions" below). They show what I actually work on and how I direct an agent.
- Notes, documents and repositories I point you to. Ask me once whether there are more places worth reading (a notes folder, a notes vault, a README of my team); do not go looking through the rest of my home directory on your own.

Skip a file that is not text, larger than about 200 KB, or inside `.git`, `node_modules`, a virtual environment or a cache.

## Read my sessions

My sessions are large, so do not read them yourself; give them to subagents.

1. List the session files: `find ~/.claude/projects -name '*.jsonl' -mtime -30 -size +2k -not -path '*/subagents/*'`. Skip the subagent transcripts (they are not my words) and the sessions of this import itself. Group the files by their project folder: its name is the project's path with `/` replaced by `-`, and a folder ending in `--claude-worktrees-<name>` belongs to the same project as the path before it.
2. Choose at most 80 sessions so that every project shows up: first the 3 newest sessions of each project, then the newest of the rest. Split them into batches of about 10 files, at most 8 batches, and start one subagent per batch, all at once, each with the prompt below and its file paths.
3. Merge what the subagents return: a project, a person or a rule that appears in several sessions matters more than one that appears once. Mark each finding with the date of its newest session.

The subagent prompt:

> Read these Claude Code session transcripts (JSON lines) with a short script, never whole files: for each line keep `type` `user` or `assistant`, and from `message.content` (a string, or a list of blocks) keep only the `text` blocks. Many `user` entries are not typed by the person: drop the ones that start with "Base directory for this skill", "Another Claude session sent a message", "Caveat:", `<command-` or `<local-command-`, and drop `tool_result` blocks, command output and pasted logs. Remove `<system-reminder>…</system-reminder>` blocks from the text instead of dropping the message: the person's words often follow one. Read the person's messages and the assistant's text replies to them; ignore tool calls and their output. Return, for each session, at most 8 short lines: the project or repository and what the person worked on in it (one line, plain words), the systems and tools they used, the people they named and in what role, every correction or preference they gave the agent ("don't…", "always…", "I prefer…", "shorter"), and the decisions they made. Quote the person's own words for corrections. Never return a password, a token, a key, a connection string, a customer's name, an email body or code. Answer in plain text, no file contents.

## What to keep

Draft short notes, one fact each, in these groups:

1. Who I am: my role, my team, what I am responsible for.
2. How I work: how I want answers written, the tools I use, my working hours and habits, what annoys me.
3. My projects: what each one is and where it stands, one note per project, with the month the state is from ("as of October 2026"), since a project's state goes stale.
4. People: who I work with and on what (names and roles only).
5. Preferences and standing instructions: things my agent must always or never do. The corrections and preferences I repeat in my sessions belong here: they tell my agent how I want an agent to work for me.

Never draft a note that holds a password, a token, an API key, a private key, a connection string, a customer's name, a personal identification number, health or salary information, or a whole file's content. When a fact sits next to a secret, keep the fact and leave the secret out. Leave out instructions that only make sense to a coding agent in one repository (build commands, lint rules, code style).

Write each note as a plain sentence about me, at most two sentences, without a file path. Merge duplicates. Say where each note came from in the review (the file path), but not in the note.

## Review with me

Think about what my agent needs to act as me, not about what the files hold: it needs my role, my projects and their state, my people, how I write and decide, and my standing instructions. Do not copy the files.

Also draft an **About me** section: short Markdown, at most about 30 lines, under the headings Role, Projects, People and How I work, built from the same facts. My agent reads it at the start of every conversation; the memory notes hold the detail.

Show me the About me section first, then the notes as one numbered list, grouped as above. Mark each note as a **memory** note or a **standing instruction**: a standing instruction is something my agent must always or never do ("never nudge my manager", "answer in Czech"); every other item is a memory note. Then ask which items to send (the About me section, all notes, none, or numbers) and whether to change any wording. Send nothing before I answer. When I change an item, show it again before you send it.

## Send what I approved

1. Run `agnes my-agent show` to check that I have an agent of my own. When it says there is none, stop and tell me the reason it gives.
2. When I approved the About me section: pipe it into `agnes my-agent about -`.
3. For each approved memory note: `agnes memory notes add "<note>"`.
4. For each approved standing instruction: `agnes my-agent instruction "<instruction>"` (or pipe it into `agnes my-agent instruction -` when it has quotes in it).
5. Run `agnes my-agent show --instructions`, `agnes memory notes list` and `agnes my-agent instructions` and show me its About section, the notes and the standing instructions it now has. Tell me how many items you sent, which ones failed and why, and that I can remove a note with `agnes memory notes remove <id>` or ask my agent to forget it.
