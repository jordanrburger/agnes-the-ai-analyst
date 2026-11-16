# Computers onto main

**Goal:** Agnes computers (a persistent Incus machine per agent, with Docker, a browser, saved logins, Take control, Teach a task and per-agent screens) exist only on `rnd`, which has not moved since 8 Nov 2026 (`89a57b1c05`). The agent work on `rnd` was handed to its new owner on `main`. Computers are ported onto today's `main` in slices, each tested live on `zs-test` before its PR is merged.

**Source:** `origin/rnd` at `89a57b1c05`, the computers PRs #6631 (C1), #6755, #6761, #6763, #6811, #6840, #6812, #6824, #6848 (C2a), #6850 (C2c), #6861 (C2b), #6878 (C5), #6886 (C6a), #6891, #6892, #6934 (round 2). Spec: `docs/superpowers/specs/2026-11-05-agent-computer-and-job-brief-design.md` on `rnd`, section 7.

**Test bed:** fleet instance `zs-test` (`agnes-zs-test-5d12`, keboola/agnes-fleet#690) follows the image of branch `claude/computers-on-main` with auto-upgrade; every push here reaches it within two ticks. Boot disk 60 GB, data disk wiped on 11 Nov.

## Rules for every slice

- New files come over in their final `rnd` state; a shared file gets only the computers hunks, re-applied onto `main`'s current version, never `rnd`'s whole file.
- Everything stays behind the existing switches, default off: `computers`, `computer_browser`, `computer_logins`, `computer_teach`, `computer_snapshots`, `computer_screens`. With them off nothing changes for any instance, including the host script, which does nothing while `features.computers_enabled` is off.
- Migrations are renumbered onto `main`'s head with `scripts/dev/renumber_migration.py`; `rnd`'s ids keep a repair under `migrations/renumbered/`.
- Nothing that needs `rnd`'s agent work: no import of `src.agent_review` or `app.api.agent_review`. Browser write actions go through `main`'s approval card and approval levels.
- No comments in code, one changelog fragment per PR, user docs in the same PR, `verify_syncmap.py` clean, `scripts/dev/lab/.env.lab` gitignored and never committed.

## Slices

| # | Slice | From `rnd` | Switch | Migration |
|---|---|---|---|---|
| 1 | Core: sidecar over Incus, service, chat provider, REST and CLI, `/computers` page with Screen, Files, Services, image and lab, host script with the tick refresh, docs | #6631 #6755 #6761 #6763 #6811 #6840 #6891 #6892 and the core parts of #6934 | `computers` | `0539_computers` |
| 2 | A computer for every agent, assigned as a Settings Change; the agent panel's Computer | #6812 #6824 | `computers` | none |
| 3 | The agent's browser with allowed sites | #6848 and its #6934 parts | `computer_browser` | none |
| 4 | Saved logins, Take control, Hand back and the hand request | #6861 #6850 | `computer_logins`, `computers` | `0540_computer_hand`, `0541_computer_logins` |
| 5 | Teach a task, per-agent screens with the shared login store, snapshots | #6878 #6886 | `computer_teach`, `computer_screens`, `computer_snapshots` | `0542_computer_teach` |

Left on `rnd`: the Computer's Uses tab and `0527_decision_computer` (both read the Action Review ledger), and the action-review classification of browser actions. They come back once the approval model on `main` is decided.

## Per slice

1. Port onto `claude/computers-on-main`, run the touched tests, `verify_syncmap.py`, `pnpm --dir web check` when `web/` changed.
2. Push; wait for `zs-test` to run the new image (`/api/version`), turn the slice's switch on in Admin → Instance settings.
3. Test live in the browser at 1440 px, 768 px and in dark mode, and through the CLI, following section 4 of the R&D checklist for that slice.
4. Open the slice's PR into `main` (stacked on the previous slice), with the live evidence; merge only after Zdeněk's OK.

## Live checks by slice

- **1:** the host sets itself up (Incus, pool, bridge, egress, `.env`, sidecar, the image built by the tick); New computer, Start, Screen, Files, Services; `docker run hello-world` from a chat that runs in the computer; Hibernate and Reset; an admin reads another person's computer only with elevation.
- **2:** a new agent's first chat creates a computer named after it; a second agent of the same owner gets its own; `agnes agent computer <slug>`; lowering `computers.max_per_owner` gives a new agent the owner's computer.
- **3:** "open https://www.keboola.com and tell me the title" opens Chromium on the screen without a card; a click asks; `agnes computer sites <id> example.com` refuses other sites until `--clear`.
- **4:** `agnes computer login add`, `logins --check`, the agent fills a login without the password in the transcript; Take control blocks the agent's browser calls, Hand back resumes a parked run, the hand request reaches the owner.
- **5:** Teach a task records a draft skill into the Library and `agnes computer teach test` replays it; two agents on one computer get their own displays and profiles with the shared login store.
