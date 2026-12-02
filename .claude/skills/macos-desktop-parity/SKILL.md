---
name: macos-desktop-parity
description: Periodic pass that keeps the native macOS app (clients/macos) at parity with the end-user Agnes web app — pin a target commit, list every web change since the parity ledger's checkpoint, triage it read-only, ship the needed desktop changes, prove them live in the native app, and advance the checkpoint. Use only when a person explicitly asks to review or maintain desktop parity.
disable-model-invocation: true
---

# Keep the macOS desktop app at parity with the web

The web app changes many times a day; the desktop app
([`clients/macos/`](../../../clients/macos/README.md)) follows it through the
`agnes` CLI. This pass finds what changed on `main` since the desktop was last
reconciled, decides what the desktop needs, ships it, and moves the checkpoint.

Three things are kept apart, and the report shows all three:

- **what was reviewed** — `reviewed_through_sha` in
  [`clients/macos/parity.json`](../../../clients/macos/parity.json), the exact
  `main` commit whose changes were fully triaged;
- **what the desktop has** — each feature's `current` (`native`, `browser`,
  `missing`) against its `intent` (`native`, `browser`, `out_of_scope`);
- **what still lacks parity** — the ledger's `gaps`, listed in every report
  whether or not their sources changed.

## Outcomes

Pick one and say which:

- **clean** — every candidate since the checkpoint was reviewed and none needs
  a desktop change. A small checkpoint-only PR still lands, so the next pass
  does not repeat the same range.
- **changed** — one or more PRs ship desktop changes, then one ledger PR
  advances the checkpoint and records the new `current` values and gaps.
- **blocked** — the check could not complete (history, ledger, a collector),
  or a needed change cannot ship (for example the CLI lacks the command).
  Say exactly what blocked it; a gap blocked on the CLI is recorded as
  `blocked` with the missing command named.

## Pass

0. **Pin the target.** `git fetch origin` and take `T = git rev-parse
   origin/main`. Everything below refers to `T`, never to whatever `main` is
   later. Write `T` into the run notes.

1. **Check.** `python3 scripts/dev/desktop_parity.py check --target T` (add
   `--json` for a machine-readable copy). It walks `main`'s first-parent line
   from the checkpoint to `T`, compares each landing commit with its first
   parent, and lists candidates from changelog fragments (recovered from
   history, so fragments the release cut deleted still count), user-guide
   pages, route records (semantic fields only), rail anchors, CLI commands and
   options, the OpenAPI snapshot, switches, the shared vocabulary and the
   implementation paths of mapped features. Exit codes: `0` complete (gaps are
   informational), `2` the ledger is invalid, `3` history is missing (a shallow
   clone or a checkpoint that is not an ancestor of `T`), `4` a collector
   failed. A nonzero exit is **blocked**; fix the cause and rerun, never
   triage a partial report.

   The report has: *Review by feature* (a mapped `native` feature whose
   sources changed, a `browser` feature whose destination changed, or a gap
   whose CLI or API surface moved), *Unmapped* (a new end-user surface no
   feature names), *Open gaps*, *Broken ledger references at the target* and a
   collapsed *Ignored* list (admin, internal, out-of-scope — still listed).

2. **Triage, read-only.** One read-only subagent per feature in *Review by
   feature* and per *Unmapped* commit (`Explore`, or `general-purpose` told
   not to edit), launched in one message. Each answers from source at `T`,
   citing `file:line`: what the web does now for this feature; what the
   desktop does (`clients/macos/Sources/AgnesDesktop/`); which CLI command and
   JSON fields the desktop would need; whether the CLI at `T` already has them
   (`agnes <command> --help`, `cli/commands/`). Children never launch the app
   and never edit. Return shape: verdict (`no change` / `desktop change` /
   `blocked: <reason>`) / evidence / the change in one paragraph.

3. **Reconcile.** Spot-check every `desktop change` and `blocked` verdict.
   An unmapped surface becomes a ledger feature (stable id, finer than a page)
   with its `current`, `intent` and `sources`; an out-of-scope one gets
   `intent: out_of_scope`. A broken reference is replaced or moved to the
   feature's `retired_sources`, never deleted silently.

4. **Ship.** For the desktop changes, write one brief (the verdicts, the CLI
   contracts, the vocabulary keys, what the web does) and hand it to the
   ship-with-astra loop (design → GPT Astra consult → build → PR → Astra
   review → auto-merge), or to `/agnes-build` when the work splits into
   independent tasks. Ship a missing CLI command and its desktop consumer in
   the same PR. Split only if the desktop work requires a deployed CLI release
   to be verified first. Name the dependency in the brief.

5. **Prove it live.** A gap is resolved only with evidence from the native
   app driving the real CLI from the branch: the feature switched on, an
   ordinary non-admin user, and the browser fallback where the feature has
   one. Passing Swift tests alone do not establish parity. To capture the
   screens without a person at the keyboard, add a temporary XCTest that hosts
   `ContentView` in an `NSHostingView` inside an offscreen `NSWindow`, renders
   it with `cacheDisplayInRect:toBitmapImageRep:` and writes PNGs, with `PATH`
   pointing at a wrapper that runs the branch's CLI (`python -m cli.main`)
   against a local instance (`verify-agnes-app` launches one). Never commit
   that test or the wrapper. Keep the PNGs as the PR's evidence.

6. **Advance the checkpoint.** In the final PR set `reviewed_through_sha` to
   `T` (never to `main` at merge time), update `current` for what shipped,
   close resolved gaps and add new ones with their origin (the PR or commit
   that introduced them) and disposition (`open`, `deferred`, `blocked`). When
   several desktop PRs ship, land them first and serialize this ledger update
   after them. Run `python3 scripts/dev/desktop_parity.py validate` and
   `python3 scripts/verify_syncmap.py` before pushing.

A desktop change counts as released once it is merged and an official image
whose macOS packaging build succeeded carries it — not when the PR merges.

Keep concise run notes (`T`, features triaged, verdicts, evidence paths,
outcome) in the scratchpad; never commit them.
