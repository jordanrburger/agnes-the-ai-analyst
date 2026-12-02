# Store / Flea-Market Upload Guardrails

Every `POST` / `PUT` to `/api/store/entities` (and the matching webapp
upload form) goes through a four-stage check pipeline before the entity
becomes visible in the public flea browse or the served Claude Code
marketplace. The goal: keep the open submission surface from leaking
secrets, shipping prompt-injection payloads, or dropping low-effort spam
into every analyst's `/plugin install` list.

This page is for two audiences:

- **Operators** wiring up an instance — what config knobs control the
  pipeline, how to read the admin triage page, and how cost scales with
  the model tier.
- **Uploaders** — what gets checked, what blocks publication, and how to
  iterate on a rejected upload.

---

## Architecture (one diagram)

```
POST /api/store/entities
  │
  ├── ZIP safety + size cap                          ─┐
  ├── (1) Manifest & metadata                          │ inline,
  ├── (2) Static security scan (regex + AST)           │ deterministic
  ├── (3) Quality + templating recommendation          │ (~50 ms)
  │                                                    │
  │   any inline check fails ─►  422 + structured detail
  │                              + store_submissions row (status='blocked_inline')
  │                              + audit_log entry
  │                              ▲ entity NOT created — bundle deleted from disk
  │
  ├── inline checks pass:
  │     create store_entities row (visibility_status='pending')
  │     create store_submissions row (status='pending_llm')
  │     BackgroundTasks.add_task(run_llm_review, …)
  │     return 202 with submission_id
  │
  └── BackgroundTasks worker (single-shot, ~5–30 s):
        (4) LLM security review (Anthropic, configurable tier)
          • on safe / low risk with no high|critical findings:
              status='approved'  + visibility flips to 'approved'
              → entity now appears in flea browse + served marketplace
          • on risky verdict:
              status='blocked_llm' + entity stays hidden
              → admin can override (audit-logged) or uploader can edit + resubmit
          • on LLM error / timeout:
              status='review_error' + retry_count++
              → admin can retry from /admin/store/submissions
```

The flea-market browse query (`GET /api/store/entities`) filters to
`visibility_status='approved'` for non-admin, non-self-owner callers.
Owners always see their own submissions regardless of state so they can
fix and resubmit; admins see everything. The same filter applies to
`UserStoreInstallsRepository.list_for_user`, so an installed entity that
gets blocked or hidden by review stops being served to Claude Code via
`marketplace.zip` / `marketplace.git` until an admin override.

---

## Configuration

`instance.yaml`:

```yaml
guardrails:
  # Master kill-switch. When false, inline checks still run (they're
  # free) but the LLM step is skipped and uploads auto-approve. Useful
  # for local dev without an LLM key.
  enabled: true

  # Anthropic model tier for the LLM security review.
  #   haiku  — ~$0.001/review, default, good enough for routine uploads
  #   sonnet — ~$0.015/review, deeper reasoning, fewer false negatives
  #   opus   — ~$0.075/review, only for high-stakes deployments
  # Or pin a concrete model ID like "claude-haiku-5-5".
  review_model: "haiku"

  review_max_bytes: 262144

  # v30: per-submitter daily cap on inline-blocked uploads. Rejects
  # the upload at the API boundary (HTTP 429) when a single submitter
  # accumulates ≥ N blocked_inline rows in the trailing 24h. Bounds
  # disk + admin-queue spam from a bot looping on malformed ZIPs.
  # Set to 0 to disable.
  blocked_quota_per_day: 50

  # Per-user cap on new LLM reviews started by the pre-submit dry-run
  # in any hour; half is available at once, the rest refills evenly.
  # A dry-run that reuses a recent verdict does not count. Set to 0 to
  # disable.
  dryrun_reviews_per_hour: 30

  # v30: how many days to keep blocked-bundle bytes on disk before
  # the daily TTL job purges them. Submission row + bundle_sha256 +
  # file_size always survive — only the bundle bytes get removed.
  # The detail UI then renders "Bundle purged on YYYY-MM-DD" instead
  # of the Download button. Set to 0 to retain forever (admin Delete
  # only).
  blocked_bundle_ttl_days: 30
```

Required environment variable (when guardrails enabled):

```
ANTHROPIC_API_KEY=sk-ant-…   # or LLM_API_KEY for the proxy case
```

### Three-state publish-gate matrix (fail-CLOSED)

The pipeline distinguishes **operator intent** (the YAML toggle) from
**provider readiness** (whether `ANTHROPIC_API_KEY` / `LLM_API_KEY` is
in the environment). The two are deliberately separate so a missing
env var can't silently flip an intended-on pipeline into auto-approve.

| `guardrails.enabled` | Provider key in env | Behavior |
|---|---|---|
| `false` | (any) | Pipeline OFF. Inline checks still run. Uploads auto-approve. Operator's explicit opt-out — local dev / no-LLM deployments. |
| `true` | yes | Normal hold-for-review. Inline + LLM both run. |
| `true` | **no** | **Hold-for-review, but no async worker fires.** Submissions land at `status='pending_llm'` and stay there until an admin either provides the key and clicks **Retry review** on `/admin/store/submissions/<id>`, or overrides + publishes the row manually. The entity stays at `visibility_status='pending'` (initial v1) or at the prior approved version (v2+ edits/restores). No silent auto-approval. A loud boot-time warning surfaces the misconfig in the logs. |

This is the **fail-CLOSED** policy. Before v45 the third row silently
auto-approved every upload as a "first-boot sanity" affordance — which
also meant a deployment whose operator forgot to set the key published
every upload without security review. The split was introduced after a
prod incident where an admin uploaded a skill containing a `curl … | sh`
exfiltration script and the system happily marked it `approved`.

---

## Accepted upload formats

Uploads accept either a `.zip` bundle or a single `.skill` file. A `.skill`
is just a lone `SKILL.md` document — YAML frontmatter with `name` and
`description` followed by a markdown body — and is materialized server-side
as `scratch/SKILL.md`, so it is exactly equivalent to a one-file skill ZIP.
Because a single file cannot carry `scripts/` / `references/` / `assets/`
subdirs, `.skill` uploads are only valid for `type=skill`; uploading one as
`type=plugin` or `type=agent` is rejected with HTTP 422
(`skill_file_wrong_type`). The upload path is detected purely by filename
suffix; everything downstream (validation, bake, guardrails) is
format-agnostic.

## What gets checked

### 1. Manifest & metadata (inline, deterministic)

| Rule | Skill | Plugin | Agent |
|------|:-----:|:------:|:-----:|
| Required file present (`SKILL.md` / `.claude-plugin/plugin.json` / `*.md`) | ✓ | ✓ | ✓ |
| `plugin.json` parses as valid JSON | — | ✓ | — |
| `plugin.json.name` matches `[a-zA-Z0-9_-]{1,64}` | — | ✓ | — |
| `plugin.json.version` (if present) matches loose semver | — | ✓ | — |
| Bundle within `MAX_ZIP_SIZE` (50 MB) and `MAX_ZIP_UNCOMPRESSED` (200 MB) | ✓ | ✓ | ✓ |

Failure here is a **hard block**: HTTP 422 with the failing rule names.

### 2. Static security scan (inline, deterministic)

> **Static scan is signal, not gate.** Regex matches flag candidates
> for the LLM reviewer; treat them as suggestive, not authoritative. Any
> attacker willing to obfuscate (`getattr(__builtins__, "ev"+"al")`,
> dynamic imports, base64-decoded eval) trivially bypasses substring
> matching. The pipeline still inline-blocks on a finding because
> shipping known-bad patterns to the LLM is wasteful — but operators
> reading `inline_checks.static_security` should NOT assume "no
> findings" means "safe". The LLM verdict carries that determination.

Regex patterns aimed at high-confidence danger signals. False positives
exist; admin override is the recovery path. Documentation files (`.md`,
`.txt`, `.rst`, `.html`, `.json`, `.yaml`, `.yml`, `.toml`) are skipped
to avoid flagging prose that legitimately discusses `eval`/`exec`. Code
files (`.py`, `.js`, `.sh`, …) remain in scope.

- **Code execution** — `eval(`, `exec(`, `os.system(`, bash `eval $X`,
  `subprocess.run(... shell=True ...)`, `pickle.loads(`, base64-decoded
  payloads passed to eval/exec.
- **Hardcoded secrets** — Anthropic / OpenAI keys (`sk-…`), AWS access
  keys (`AKIA…`), GitHub PATs (`ghp_…`), Slack tokens (`xox[bapres]-…`),
  embedded RSA / EC / OpenSSH private-key blocks.
- **Destructive filesystem ops** — `rm -rf $HOME` / `~` / `/`,
  `shutil.rmtree($HOME)`.
- **Path traversal** — sequences of three or more `../` segments.
- **Reverse shells / suspicious networking** — bash reverse-shell idiom
  (`bash -i >& /dev/tcp/…`), netcat with listen flags, raw IP URLs,
  `.onion` URLs in scripts.

**Template-aware.** Lines whose only "exec-like" tokens come from inside
a `{{...}}` Jinja-style placeholder are stripped before pattern matching
— first-use customization is a feature, not an exfil vector.

Any finding here blocks publication. The 422 response cites every match
with file + line + reason so the uploader can fix and resubmit.

### 3. LLM security review (async, configurable tier — Haiku default)

A single-shot agentic review over the baked plugin tree. Reads the
manifest, primary doc, and every text file in the bundle (capped at
256 KB total prompt payload and 64 KB per file, with the most
signal-dense files prioritised). The model returns strict JSON:

```json
{
  "risk_level": "safe|low|medium|high|critical",
  "summary": "...",
  "findings": [
    {"severity": "high", "category": "exfiltration",
     "file": "run.sh", "explanation": "...", "fix_hint": "..."}
  ],
  "template_placeholders_found": 3
}
```

Pass condition: `risk_level IN (safe, low)` **and** no individual finding
has severity `high|critical` **and** `content_quality.verdict == pass`.
Medium findings under a safe verdict pass through (the "noise but no
exploit" band you opt into when picking Haiku). Operators who want a
stricter floor pin Sonnet or Opus.

#### Review gates

The review is gated as follows.

- **Budget.** The review reads whole files, manifests, docs and scripts
  first, up to `guardrails.review_max_bytes` UTF-8 bytes (256 KiB by
  default, 65536 to 2952000, live). The budget never exceeds what the first
  review model and its second opinion can take: (context window − 16000
  tokens) × 3 bytes, counting 200000 tokens for a model of unknown window.
  The verdict records what it read in `llm_findings.coverage`
  (`total_bytes`, `reviewed_bytes`, `omitted_files`; a file over the budget,
  and any archive or compiled file (`.zip`, `.tar`, `.gz`, `.7z`, `.pyc`,
  `.pyo`, `.so`, `.dylib`, `.dll`), is never read and counts as omitted).
- **Unseen content.** The prompt no longer tells the model to answer
  `medium` when files were omitted; it says content it was not shown never
  raises the risk, and each finding carries `unseen_content`.
- **Gates.** The verdict names what blocks it in `llm_findings.blocked_by`,
  worked out from the verdict and the coverage, not from the model's
  wording:

  | Gate | When | What the submitter does |
  |---|---|---|
  | `security` | a `high`/`critical` finding about content the model read, a `high`/`critical` overall risk, or a `medium` risk that is not only about unseen content | fixes the findings, or asks an admin to override |
  | `size` | the review did not read the whole bundle and nothing above holds | nothing to fix for the size: the submission waits in the admin queue like any `blocked_llm`, and an admin reviews it |
  | `content_quality` | the model judged a component description weak | rewrites it (the suggested rewrite works) and submits an update |

  A bundle the review could not read in full is never approved without an
  admin, whatever the model says, because the model was told to ignore what
  it did not see. A real `high` finding still blocks on `security`.
  `GET /api/store/entities/{id}/status`, `agnes store status`, the MCP
  `store_status` tool and the item page show the gates with a hint for
  each; the upload wizard and the skill builder let a bundle blocked only
  on `size` through to the admin queue.
- **Second opinion.** When the first review would block on `security`, the
  same prompt goes to the next model tier (Haiku → Sonnet → Opus; Opus,
  or a model pinned by its `claude-*` ID, reviews again itself), and the bundle blocks on `security` only if that
  review does too. The final verdict is the second review's, with the first
  kept under `first_opinion` (or the second review's error under
  `second_opinion`, in which case the first verdict stands and is never
  reused for an unchanged resubmission). One run's false
  positive no longer blocks an item; a finding both reviews raise does.
- **Unchanged resubmission.** A resubmission whose baked bundle is
  byte-identical to an earlier review of the same item (same
  `bundle_sha256`, among its last 20 reviews, reviewed with the same
  configured model) reuses
  that verdict (`reused_earlier_review`) instead of asking the model again,
  so the same files get the same answer. A verdict that could not read the
  whole bundle is not reused, so a raised budget applies. An admin's rescan or Retry LLM
  always asks the model again.
- **Hints converge.** A content-quality issue whose description already
  follows a rewrite an earlier review of the same item suggested for that
  file (the hint, its text after a colon, or a quoted sentence in it, after
  case, spacing and quotes are ignored, at a similarity of 0.9 or more) is
  passed and moved to `content_quality.accepted`, so each flagged
  description needs at most one round of pasting the rewrite. This applies
  to updates of an existing item; the pre-check before a first upload has no
  earlier review to compare against.

Cost: scales with the chosen tier and the bundle (estimated at 4
characters per token, ~2k output tokens per call). A 200 KB bundle is about
55k input tokens: roughly $0.0065 per review on Haiku 5.5,
$0.13 on Sonnet 5.5, $0.26 on Opus 5.5. A second opinion
runs only when the first review would block on security and adds one call
on the next tier: about $0.13 for that 200 KB bundle on Sonnet after Haiku,
about $0.03 for a 20 KB one. A reused verdict costs nothing.
Re-uploads (PUT with a
new bundle) re-run the review; description-only edits do not.

The system prompt explicitly tells the model to ignore Jinja-style
`{{var}}` placeholders as benign and not to invent findings to look
thorough. The full prompt lives in `src/store_guardrails/prompts.py`.

### 4. Quality + templating (inline, deterministic, never blocks)

- Description ≥ 20 chars.
- Primary doc (`SKILL.md` / `agent.md`) ≥ 200 chars.
- AI-slop heuristics — flags `lorem ipsum`, `<INSERT_X_HERE>`, lone
  `TODO:` lines.
- **Templating recommendation** — counts `{{var}}` tokens across `.md`,
  `.json`, `.yaml`, `.sh`, `.py`, `.txt` files. If zero, the response
  carries a non-blocking hint: *"Consider adding `{{...}}` placeholders
  for user-specific values (project IDs, channel names, key contacts).
  Agnes will prompt the user to fill them in on first install — your
  skill becomes much more effective with parameterization."*

Quality is a `warn` status — these issues surface in the 422 response or
admin UI but never block on their own.

---

### 5. Content systems (inline, deterministic, blocks)

A skill that carries a `content-system.json` (see
[`artifacts.md`](artifacts.md#content-systems)) is checked by
`src/store_guardrails/content_system_check.py` on every upload, update,
restore and admin bundle import:

- the baked tree is exactly one skill with `SKILL.md` and
  `content-system.json` (plus the synthesised `.claude-plugin/plugin.json`) —
  any other file is `content_system_extra_file`, another layout
  `content_system_layout`, and a non-skill type `content_system_wrong_type`;
- the payload validates against the schema (`content_system_invalid`) and
  the payload is at most 16 KB and `SKILL.md` at most 20 KB (`content_system_too_large`); the security review reads up to 20 KB of each file of a content-system bundle, so it never sees a clipped recipe, and keeps 8 KB per file for every other bundle;
- `SKILL.md` is byte for byte the text Agnes renders from the payload, with
  only the frontmatter `name:` line normalised for the `-by-<owner>` suffix
  (`content_system_skill_md_mismatch`).

Its issues join the content check, so `_reject_inline_or_continue` rejects
the upload with the usual 422. The same layout and byte-equality are checked
on the extracted upload before it is baked (422 `content_system_invalid`
with the issues), and on every tree of a bundle import.

Two rules beside the checks: publishing, editing or restoring a Store Item
that carries a content system in any version is refused from an agent
session (`deny_non_human` — `403 not_available_to_agent_session`, or the
plain-string principal/view-as refusal), and a content system keeps its name
(`409 content_system_rename_refused`). Because the generated `SKILL.md`
renders every payload field, the LLM review reads the whole instruction text.

## Verdict vs. lifecycle — two axes

The pipeline writes to two columns and they mean different things:

| Axis        | Column                              | Values                                                                                                | Mutability |
|-------------|-------------------------------------|-------------------------------------------------------------------------------------------------------|------------|
| **Verdict** | `store_submissions.status`          | `pending_inline`, `blocked_inline`, `pending_llm`, `unpublished`, `approved`, `blocked_llm`, `review_error`, `overridden`, `deleted` | Immutable forensic record of what was decided at review time. Set once, never re-flipped to track later lifecycle changes. |
| **Lifecycle** | `store_entities.visibility_status` | `pending`, `approved`, `hidden`, `archived`                                                           | Live state. Flipped by Archive (owner soft-delete), admin override (un-archive), rescan, future bulk ops. |

`'deleted'` is the one verdict value that does double duty —
hard-delete drops the entity row, so the JOIN can't reach it; the
submission keeps an explicit `'deleted'` marker so the *Deleted*
chip can surface the row.

The admin queue at `/admin/store/submissions` filters lifecycle via
LEFT JOIN on `store_entities` rather than reading a denormalized
column. The *Archived* chip translates to
`entity.visibility_status = 'archived'`; the default queue excludes
that and `status='deleted'`. Any code path that flips entity
visibility (admin override, manual SQL fix, future workflows) shows
up in the queue immediately — no backfill required, no drift surface.

The submission detail page renders **Status (verdict)** and
**Entity lifecycle** side by side, so admins triaging a row see
"this was approved at review time, but it's now archived" at a
glance.

---

## Admin triage — `/admin/store/submissions`

Every submission row is visible here, newest first, filterable by
status. For each row admins see who, what type, name + version,
status badge, the inline-check verdicts, the LLM findings (when the
review has run), and which model produced the verdict.

Action buttons:

- **Override** (on `blocked_inline`/`blocked_llm`/`review_error`) —
  Force-publishes the entity. Requires a reason ≥ 4 chars; reason +
  prior verdict are both written to `audit_log` so the trail of "who
  force-published what, and why" is permanent.
- **Rescan** (any submission with a live bundle) — Re-runs all checks
  (inline + LLM) against the current bundle. Use after check rules
  change to re-evaluate prior verdicts.
- **Retry LLM** (on `review_error` / `blocked_llm`, and on a
  `pending_llm` row that is *held*) — Re-queues the LLM review only.
  Useful when the model timed out or the verdict looks like a false
  negative under a different model tier (bump `guardrails.review_model`
  and retry). A `pending_llm` row is either **held** (no review was
  scheduled because no LLM provider was ready) or **in flight** (a
  review is running); the detail page and
  `GET /api/admin/store/submissions/{id}/detail` report which as
  `review_state`. Retry and Override are offered only for a held row,
  and `POST …/retry` (or `…/rescan`) on an in-flight one answers `409`
  `review_in_flight`. The in-flight marker lives on the coordination
  backend and expires after `guardrails.stuck_review_grace_seconds`
  (1800 when that is 0), the same moment the reaper gives the row up.
  Every attempt holds the marker under its own token: a late attempt can
  release only its own marker, and it writes a verdict only while the row
  is still `pending_llm` and no newer attempt holds the marker, so a
  review that finishes late cannot overwrite a newer one. The row itself
  carries the same guarantee: every attempt reads the row's `updated_at`
  when it starts and writes its verdict only while that value is
  unchanged, and a newer claim rewrites it, so a late verdict is refused
  even when the coordination backend is unreachable at the moment it
  lands. While that backend is unreachable no new attempt can be claimed,
  and a finishing review writes its verdict on the row's own
  compare-and-set rather than being dropped.
- **Download bundle** (any submission with a live, un-purged bundle) —
  Streams the on-disk bundle as a fresh ZIP for forensic inspection.
  Audit-logged.
- **Delete** — Hard-deletes the submission row + the bundle on disk +
  any installs. Audit row preserves what was deleted.

### Retention model (v30)

Blocked bundles persist on disk so admins can Rescan / Override /
Download for as long as they're useful. The daily TTL job
(`store-blocked-purge`, runs at 04:00 UTC against
`POST /api/admin/run-blocked-purge`) removes the bundle bytes once
the submission's `created_at` is older than
`guardrails.blocked_bundle_ttl_days` (default 30) AND the status is
still in `{blocked_inline, blocked_llm}`. Approved and overridden
submissions are never purged. `review_error` is deliberately excluded
too: it isn't a verdict — it means the LLM call crashed or timed out
before the submission was ever judged — and purging its bundle would
make the documented Retry LLM path permanently unusable. An admin who
wants those bytes gone can still use **Delete** by hand.

What survives the purge:
- The submission row (audit trail)
- `bundle_sha256` — for cross-submission correlation
- `file_size` — so the size column stays sortable

What goes away:
- The bundle directory under `${DATA_DIR}/store/<entity_id>/`
- The `store_entities` row (it's hidden; nothing references it)
- `entity_id` is nulled on the submission row

The detail page renders *"Bundle purged on YYYY-MM-DD"* in place of
the Download button so admins know why action is unavailable.

For privacy-sensitive accidental uploads (a submitter pasted a
secret), admins can use **Delete** on the detail page to remove the
bundle (and the row) immediately rather than waiting for the TTL.

To bound spam, `guardrails.blocked_quota_per_day` (default 50)
returns HTTP 429 `quota_exceeded` when a single submitter has ≥ N
inline-blocked rows in the last 24h. Set to 0 to disable.

The `/admin/scheduler-runs` page already shows scheduler-driven audit
events; submission events live alongside them in `audit_log` under the
actions:

```
store.submission.accepted
store.submission.blocked_inline
store.submission.approved
store.submission.blocked_llm
store.submission.review_error
store.submission.overridden
store.submission.bundle_downloaded
store.submission.rescan
store.submission.retry
store.submission.deleted
run_blocked_purge
store.submission.retry
store.submission.deleted
```

---

## Uploader-facing 422 contract

A blocked submission returns a structured detail the upload UI can
render directly:

```json
{
  "detail": {
    "code": "submission_blocked",
    "submission_id": "abcd…",
    "checks": {
      "manifest":        {"status": "pass"},
      "static_security": {"status": "fail",
                          "findings": [{"file": "run.sh", "line": 12,
                                        "category": "code_exec",
                                        "severity": "high",
                                        "reason": "shell eval expanding a variable",
                                        "snippet": "eval $1"}]},
      "quality":         {"status": "warn",
                          "template_placeholders": 0,
                          "template_recommendation": "Consider adding {{...}} placeholders ..."}
    }
  }
}
```

The submission row stays in the admin queue under
`status='blocked_inline'` so admin triage can see what people tried to
upload (useful for telemetry on what to harden checks against).

---

## Pre-submit dry-run

`POST /api/store/entities/dryrun` runs the **full pipeline** (inline
checks + LLM review) against a candidate bundle and returns the findings
**without persisting anything** — no `store_entities` row, no
`store_submissions` row, no `audit_log` entry, no bundle left on disk.

It exists so a submitter can iterate on a draft before the real upload:
see what would block publication, fix it, and only `POST
/api/store/entities` once the bundle is clean. Without it, every
iteration burns LLM tokens, counts against the blocked-upload quota, and
files an admin queue entry the admin then has to triage.

- **Payload** — same multipart form as the real upload: `file` (the ZIP),
  `type` (`skill` | `agent` | `plugin`), `description` (optional).
- **Auth** — `Depends(get_current_user)`, the same gate as
  `POST /api/store/entities`. Never anonymous: an open dry-run would be a
  free LLM proxy.
- **Response**

  ```json
  {
    "inline_checks": { "manifest": …, "static_security": …, "content": …, "quality": … },
    "llm_findings":  { "risk_level": …, "summary": …, "findings": […], … },
    "would_publish": true
  }
  ```

  `would_publish` is the AND of the inline verdict (`InlineResult.passed`)
  and the LLM `is_safe(verdict)` decision — exactly the condition the real
  create path uses to flip an entity to `approved`. `inline_checks` is the
  same shape returned in the [422 contract](#uploader-facing-422-contract);
  `llm_findings` is the raw verdict dict (`null` when guardrails are
  disabled or the LLM provider has no credentials — in which case
  `would_publish` rests on the inline tier alone).

The bundle bytes are extracted to a scratch dir, baked into a throwaway
plugin tree, checked, and wiped in `finally` — identical lifecycle to the
`/entities/preview` wizard step.

**What a dry-run review costs.** A dry-run that asks the reviewer the same
question as one in the last 15 minutes reuses that verdict instead of
calling the model again; `llm_findings.reused_earlier_review` is then
`true`. "The same question" is a hash of everything the model would be
sent: the review prompt and schema, the routed review models, and the
bundle payload with its submission metadata (type, name, description).
Any change to the bundle, its name or description, or the review model
gets a new review. A verdict whose call failed is never reused. The
skill linter's craft review (SL010), which the dry-run also runs for a
skill, including with `lint_only`, is reused the same way, keyed by its
own prompt, model and duplicate candidates. Both are kept in the
coordination key/value store (`src/store_guardrails/dryrun_review.py`),
so they live in the app process by default and in Redis where the
instance runs one.

Each user may start at most `guardrails.dryrun_reviews_per_hour` new
security reviews in any hour (default 30, `0` disables the cap), and as
many new craft reviews. Half of the allowance is available at once and
the rest refills evenly, so the default is 15 in a row and then one
every four minutes. A reused verdict does not count, a review whose call
failed does. Over the cap the security review answers `429` with
`detail.code = "dryrun_review_rate_limited"` and a `Retry-After` header;
the upload wizard and the skill builder then skip the pre-check and
upload, which runs the regular review. Over the cap the craft review is
skipped and the linter falls back to its rule-based checks (SL011,
SL012), as it does when the model is unavailable. Both rules also cover
the `dry_run` pre-check of `POST /api/store/entities/from-markdown`.

An upload through `POST /api/store/entities` never reads these verdicts:
it is reviewed by the pipeline above. The skill builder is the one
exception, and it was before: its save passes the token of its own
pre-check, bound to the exact content, so that review is not paid twice.
The endpoint is REST-only: it's a
web-form helper with no analyst CLI/MCP analogue (the real create
endpoint carries the triple-surface contract).

---

## Disabling the pipeline

Two ways:

1. `guardrails.enabled: false` in `instance.yaml` — explicit operator
   choice. Inline checks still run; LLM step + pending hold are skipped.
2. Per-submission admin override — for known-good uploads that trip a
   false positive.

Not a way to disable it: leaving `ANTHROPIC_API_KEY` / `LLM_API_KEY` unset.
With `guardrails.enabled: true` and no provider key, submissions are held at
`pending_llm` for an admin retry (fail-CLOSED, see the matrix above) and a
boot-time warning is logged. Use option 1.

There is no per-uploader bypass and no bypass for admins on their own
uploads. Admins do see their own pending submissions in the flea browse
(filter shortcut), but the visibility flip still requires either review
approval or override.

---

## Extending the check set

Adding a new inline rule:

1. Add the rule to `src/store_guardrails/static_scan.py:_RULES` (or a
   new `*_check.py` for a different category).
2. Add a test fixture to
   `tests/test_store_guardrails_inline.py:TestStaticScan` covering the
   true-positive case.
3. Confirm the template-aware path doesn't strip your rule's trigger
   tokens — the `_TEMPLATE_RE` substitution happens BEFORE pattern
   matching, so a rule that fires on text that's only ever inside
   `{{...}}` will never trip.

Tightening the LLM verdict floor:

- Bump `guardrails.review_model` to `sonnet` or `opus` — same prompt,
  more reasoning budget.
- Or change the pass condition in
  `src/store_guardrails/llm_review.py:is_safe` (e.g. reject `medium`
  findings outright). Update tests in
  `tests/test_store_guardrails_llm.py` to match.
