---
name: maintain-verify-agnes-app
description: Periodic pass that keeps the verify-agnes-app skill and its feature map honest — one read-only source reader per feature file, one live instance driving every feature, at most one PR of proven corrections. Use only when a person explicitly asks to audit or maintain the verify-agnes-app skill or its feature map.
disable-model-invocation: true
---

# Maintain the verify-agnes-app skill

A feature map rots the moment the app changes. This is the upkeep loop for
[`../verify-agnes-app/`](../verify-agnes-app/SKILL.md): every feature file is
read against the source and every feature is driven live once. The unit of
rigor is the feature, not every sentence.

Ported from the MIT-licensed `maintain-verification-skill` in `cursor/plugins`
(`pstack`, commit `850d7f2e9f5e55dff7eb00a0a479337fe79eb22f`, Copyright (c)
2026 Lauren Tan), adapted to this repository's helpers and rules.

## Outcomes

Pick one and say which:

- **clean** — every feature got source and live coverage; nothing worth
  shipping. No branch, no PR.
- **changed** — one PR ships proven corrections to the map or the helpers.
- **blocked** — coverage could not finish, or a proven fix could not ship
  safely. Say exactly what blocked it.

## Edit scope

Edit only `.claude/skills/verify-agnes-app/` (its `SKILL.md`, `features/` and
`scripts/`) and its `agnes-verify*` entries in `.claude/launch.json`. Never
edit product code during a pass: a behavior the map describes that the app no
longer does is either drift (fix the map) or a product regression (report it,
never paper over it in the map). The helpers follow the repository rules: no
comments in scripts, nothing that ships in the image, no CHANGELOG fragment.

## Pass

0. **Target.** The target is `.claude/skills/verify-agnes-app/`. Read its
   `SKILL.md` (Launch, Doctor, Drive, Evidence, Cleanup) and
   `features/README.md` (the entry contract) before anything else.

1. **Index hygiene.** List `features/*.md` and compare it with the index in
   `features/README.md`. Fix missing, extra, duplicate or dead entries, and
   any file that breaks the entry contract (H1 and one paragraph, then exactly
   `Sub-features`, `How to get to it (user POV)`, `Driving it with the browser
   pane and cli` starting with `Preconditions:`, `Gotchas`).

2. **Source wave.** One read-only subagent per feature file (`Explore`, or
   `general-purpose` told not to edit), launched in one message. Each answers
   "how does this user-facing feature work?" from source — routes in `app/api/`
   and `app/web/`, the route record in `web/pages/`, the CLI command in
   `cli/commands/`, the page under `app/user_docs/` — flags likely drift with
   `file:line` citations, and returns one live recipe. Children never launch
   the app, never drive it, never edit files. Return shape: feature summary /
   source entry points / likely drift or none / one recipe.

3. **Reconcile.** Every feature file has a returned summary. Merge the recipes
   into as few launches as practical (most features share the plain
   `agnes-verify` launch; chat turns need `agnes-verify-chat`,
   which starts its own stub engine; data apps need the background launch with
   `AGNES_DATA_APPS_ENABLED=true`). Spot-check cited drift; do not re-prove
   clean claims. Sweep recent churn (`git log --since=<last pass> --
   app/web web/pages app/api cli/commands app/user_docs`) for user-facing
   surfaces the map lacks, and name a concrete source path before calling
   one missing.

4. **Live pass.** Required even when the source looks clean. You drive
   everything yourself, serially, on one instance per launch shape:
   `preview_start` `agnes-verify` (or the background launch the feature file
   names), `scripts/doctor.sh`, then the feature's steps through the Browser
   pane, `scripts/cli.sh` and `curl`, with evidence under
   `<run dir>/evidence/<feature-id>/`. Exercise every feature at least once
   and hold three invariants the whole pass, whatever fails:
   1. Never drive an instance that has not passed Doctor since it last did
      something surprising — Doctor before the first drive, after every
      relaunch and after every failed drive. Where Doctor cannot see the
      failure (a wedged page on a healthy process), reload or relaunch rather
      than hope.
   2. Evidence survives every cleanup: check it is listed by
      `scripts/cleanup.sh`, do not assume.
   3. Nothing a drive started outlives it: `preview_stop` every preview you
      started (`agnes-verify`, `agnes-verify-chat`), `scripts/cleanup.sh`
      (it also stops the chat stub on `9101`), then `lsof -nP -iTCP:9100
      -iTCP:9101 -iTCP:55100 -sTCP:LISTEN` prints nothing. Never kill by
      process name.

   A Doctor failure caused by a stale helper is drift: fix it within edit
   scope and retry once, restarting only what the fix invalidated, before
   calling the pass blocked. A feature that cannot be reached is reported as
   unreachable only with the concrete prerequisite (a runner, a provider key,
   a second identity, an external host) and the command attempted; if its
   file does not name that prerequisite in `Gotchas`, that is drift. Any
   helper fix is re-driven live before it ships. Final cleanup comes after the
   last drive, re-proofs included.

5. **Triage.** A wrong or missing user-POV description is drift: fix the
   feature file. Working behavior the helpers cannot drive is a helper gap:
   fix the script (executable, invoked as documented in `SKILL.md`). App
   behavior that is actually broken is a product gap: record it for the person
   who asked, with the evidence path, and keep it out of this PR.

6. **Ship or stop.** For **changed**: re-read every changed file, run
   `python3 scripts/dev/sync_codex_kit.py`, `python3 scripts/verify_syncmap.py`
   and `.venv/bin/pytest tests/test_changelog_integrity.py
   tests/test_document_links.py tests/test_ci_docs_only_change.py
   tests/test_codex_kit.py -q` (no other local lane), then open one ready PR
   with the outcome, the features covered and the unreachable prerequisites in
   its description. For **clean** or **blocked**: no PR; report the outcome
   and the coverage honestly.

Keep concise run notes (features covered, unreachable prerequisites,
confirmed drift, outcome) in the scratchpad; never commit them.
