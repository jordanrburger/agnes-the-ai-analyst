# Notes for the next regression run

What the next run does differently, and how the skill should change to match.
The lead reads this before step 1 and maintains it per SKILL.md step 11. A note
here wins over the skill text it names until it is folded in. Generic only:
nothing customer-specific, no run data, no secrets.

Format: `- <date>, <rc>: <what to do differently>. Skill change: <file and section, what to change>.`

## Open notes

- 2026-11-10, 2026.46.0: `agnes auth login --no-browser` buffers its sign-in URL when stdout is a file, so a backgrounded setup prints nothing. Run the setup with `PYTHONUNBUFFERED=1`. Skill change: SKILL.md "Setup", prefix the login command with `PYTHONUNBUFFERED=1`.
- 2026-11-10, 2026.46.0: a prompt builder that parses the add-ons in references/prompts.md with a `**C\d` header pattern gives C6 and C7 the C6b and C7b blocks, because the second-pass headers share the prefix and come later. Match the full id with a word boundary and check each built prompt's "Charter focus" line before launch. Skill change: references/prompts.md "Second-pass add-ons", add one sentence that the C6b and C7b headers share their first-pass prefix, or rename them so they do not.
- 2026-11-10, 2026.46.0: three charter agents with headless page sweeps were enough load to make every chat turn on the RC fail (the sandbox's broker call timed out), which blocked most of C4. Give C4's chat checks a slot with the RC to itself and cap the other agents' ordinary sweeps and background traffic at 2 browsers and 4 concurrent requests; C5's and W2C's concurrency probes keep their prescribed parallelism in slots of their own. Skill change: SKILL.md step 4 queue order, run C4's chat checks and the C5 and W2C probes alone; references/prompts.md shared prompt, add the load cap with that exception.
- 2026-11-10, 2026.46.0: a quiet window for a no-load reproduction is only quiet when every agent confirms its pause by process id; one agent's kill pattern missed its browsers and contaminated the first window. Skill change: SKILL.md step 5 "Other agents' load", require a pause verified by process id before a no-load reproduction and record `/api/health` latency during the observation window; latency that stays high with every agent paused is a finding to investigate, not a reason to wait.
- 2026-11-10, 2026.46.0: from 2026.46.0 the PAT that `agnes auth login` stores is stack-surface, so the operator's run PAT is refused `GET /api/artifacts` and `tests.remote._purge` cannot list the RC. The lead purged as the local `uiadmin` session, which cannot delete itself (`DELETE /api/users/{id}` answers 409 for the caller), then deleted and checked `uiadmin` with the operator PAT. Skill change: SKILL.md step 10, describe this order; or teach `_purge` to accept a full-surface admin session token, skip its own user, and leave that user to the operator PAT.
- 2026-11-10, 2026.46.0: the `sadpath` run takes about an hour per instance (28 tests) and loads the instance; running it next to the charters had to be stopped twice. Run it serially on both instances right after the suite and before seeding, or in a dedicated slot at the end. Skill change: SKILL.md precondition 7, say when to run the sadpath tests and how long they take.
- 2026-11-10, 2026.46.0: the operator does not want the child issues assigned to them; the run unassigned all 31 by hand. File children with no assignee. Skill change: scripts/linear_issues.py drops `-a @me` from the `issue create` call, and references/linear.md says children are filed unassigned.
