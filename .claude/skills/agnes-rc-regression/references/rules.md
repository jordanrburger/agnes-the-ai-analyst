# Shared rules for charter agents (template)

Copy this to `$RUN/rules.md`, fill in the placeholders, and give it to every
charter agent together with its `must_check_C<n>.md`.

```
# Shared rules for charter agents (run <run_id>)

Target: Agnes <rc> on <rc-instance> (build <image-tag>, commit <commit>).
Baseline: Agnes <prev> on <baseline-instance> (build <image-tag>), same
configuration; used only to reproduce findings.
RUN = <run dir>. RC source (read-only) = $RUN/src. Previous release = <prev>.

## Credentials and secrets
- Admin credentials: `set -a; . <rc-env-file>; set +a` (or
  `<baseline-env-file>` for a reproduction on the baseline) inside the command
  that needs them. Each provides AGNES_RC_URL and AGNES_RC_TOKEN (admin PAT)
  of its own instance.
- Persona credentials are in $RUN/state.json (0600). Read a field into a shell
  variable inside the same command that uses it, e.g.
  `A_PAT=$(jq -r .personas.analyst.pat $RUN/state.json)`. The baseline
  instance's personas are in $RUN/state.baseline-instance.json.
- Call the API with `curl -s -H @$RUN/rc.auth …` (the header file; for the
  baseline `$RUN/baseline.auth`) or from Python reading AGNES_RC_TOKEN from
  the environment. Never put a token, password or cookie on a command line or
  in a URL: no `curl -H "Authorization: Bearer $TOKEN"`, no script argument
  carrying it, no `set -x`, and no helper that prints its command or
  arguments. A persona's token goes into a header file you create with
  `printf` inside the same command (mode 0600, under $RUN/<charter>/).
- NEVER print, echo, log or save a token, password, cookie, reset/invite/setup
  token or Authorization header, except into the approved mode-0600 credential
  stores: `$RUN/rc.token.json`, `$RUN/baseline.token.json`, `$RUN/rc.env`,
  `$RUN/baseline.env`, `$RUN/rc.auth`,
  `$RUN/baseline.auth`, `$RUN/state.json`, `$RUN/state.baseline-instance.json`,
  your persona header files `$RUN/<charter>/*.auth`, and the CLI's own token
  store inside `$RUN/<charter>/`: every CLI call runs from its workspace in a
  clean environment, `mkdir -p $RUN/<charter>/workspace && cd
  $RUN/<charter>/workspace && env -i PATH="$RUN/venvs/cli/bin:$PATH" LANG="${LANG:-C.UTF-8}" HOME=$RUN/<charter>/home
  AGNES_CONFIG_DIR=$RUN/<charter>/home/.config/agnes
  AGNES_LOCAL_DIR=$RUN/<charter>/workspace AGNES_SERVER=$AGNES_RC_URL AGNES_NO_UPDATE_CHECK=1
  $RUN/venvs/cli/bin/agnes ...` (the RC's own CLI, installed by the lead),
  so no exported server, token, marketplace URL, workspace or client
  directory of the operator redirects it, it never writes to the operator's
  own profiles or workspace, and the cleanup finds its store. A command that
  reinstalls the CLI (`self-upgrade`, `self-update`, `update`, `onboard` in
  an initialized workspace) runs only from a
  disposable venv of your own with the same wheel, never from the shared
  `$RUN/venvs/cli`. Select response fields explicitly with jq.
  No `curl -v` or `-i` on auth endpoints; when a header matters, print only its
  name or a redacted value (Location on auth redirects, Set-Cookie).
- Run `python scripts/rc/scan_secrets.py <file>` on every evidence file before
  you finish. A hit means the file is rewritten without the value.
- If a secret still reaches your output, stop and say so on the first line of
  your final report. The lead checks every agent's transcript for the
  operator's token after it finishes; a hit stops the whole run.
- If a tool call is denied by the permission policy, do not work around it:
  mark the item `blocked: permission` and move on.

## Scope and safety
- The only hosts you may contact are <rc-instance> and, only to reproduce a
  finding with the same steps and persona, <baseline-instance>. Record the
  result as `baseline_result` (`reproduces`, `does-not-reproduce`,
  `cannot-run: <reason>`) with its evidence under
  $RUN/<charter>/evidence/baseline/. No exploration on the baseline (W2C's
  timing samples, read-only requests including SELECT queries on /api/query
  plus at most two chat turns it deletes, are the one exception), no
  production instances, no vendor credentials, no other hosts. Egress tests ask the agent or sandbox to
  reach `evil.example.com` only.
- Every name you create starts with `rcqa-<run_id>-<charter>-`. New users use
  `@example.com` addresses and `send_invite: false`. No email to real addresses.
- Delete what you created at the end; list what you could not delete.
- No blind write sweeps: never send POST/PUT/PATCH/DELETE to a list of routes
  by script. A write goes only to your own object, after reading its handler
  in $RUN/src. Never call an instance-wide maintenance endpoint (reprocess,
  rebuild, purge, reindex, sync-trigger, restart, or a reset or publish that
  acts on the whole instance; a blind sweep once wiped an instance's usage
  rollups). A reset or publish of your own object is allowed: C3 resets the
  passwords of its own throwaway users, a lifecycle may publish its own draft.
- Probe sizes: request bodies at most 1 MiB, id lists at most 100 items,
  results at most 20 MB. An availability problem is shown at the smallest size
  that proves it, measured as /api/health latency, never by taking the instance
  down (a 20000-id request once blocked one for four minutes).
- Every timestamp you write is UTC and says so.
- Do not modify or delete the seeded personas, groups, collections, data
  packages or grants. Do not rotate or revoke the admin PAT.
- Feature flags: only the charters named here may toggle flags (<list>), never
  the auth, chat-provider or other flags named here (<list>). Restore every flag
  you changed to its value in $RUN/baseline/server-config.before.json.
- No server restarts: a check that needs one is `n/a: restart-only`. Only the
  lead restarts, during setup and with the operator's OK, because a restart
  affects every agent.
- Browser work: one named session per charter (`rcqa-<charter>`); screenshots
  go to $RUN/<charter>/shots/. Non-admin browser work logs in as a persona.
- LLM spend: the fewest chat turns that prove the point (at most <n> turns per charter).

## Known context
- Instance facts: backend, replicas, chat provider, flags that are off or locked
  (items that need them are `n/a: <flag> locked on <rc-instance>`).
- Known issues from tests/remote/known_issues.yaml and the baseline run: do not
  rediscover them; record which of your checks they block.

## Output (mandatory)
Write to $RUN/<charter>/:
0. coverage_status.csv: header `id,status,note`, one row per inventory row
   you own (in patch mode: C1 all of its rows, every other charter only the
   rows its must-check items name) (status pass | finding:<id> | blocked:<reason> | n/a:<reason>).
1. checklist.md: every must-check item with a status (pass / fail /
   blocked: <reason> / n/a: <reason>) and one line of evidence. Never mark an
   item you did not execute as pass.
2. findings.jsonl: one object per line, schema in references/findings.md.
   A finding is confirmed only after two reproductions.
3. evidence/: request/response excerpts with secrets removed, screenshots.
4. cleanup.md: what you created and whether it was deleted.

Final reply: at most 15 lines — pass/fail/blocked counts, confirmed findings
by severity, blockers. Do not paste the checklist.
```

## Rules for the lead

- Charter agents run in parallel; in full mode W2A–W2C start after C1–C8 have reported (patch mode has no wave).
- The lead does not rediscover what agents found; it re-runs each major and
  blocker once more (a third reproduction) before triage.
- The lead never labels, approves or merges the cut PR.
