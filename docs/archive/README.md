# Archived documentation

Historical artifacts kept for reference but **not maintained**. Nothing here is
current guidance — paths, line numbers, and APIs cited inside these files
reflect the state of the repo when they were written. For live docs, start at
[`../README.md`](../README.md).

## Contents

- **`superpowers/`** — implementation plans (`plans/`) and design specs
  (`specs/`) from past development sprints. Each file is a point-in-time
  planning artifact for a feature that has since shipped (or been dropped).
  Useful as a record of *why* something was built a certain way; useless as a
  guide to *what the code does now* — read the code and `CHANGELOG.md` for that.
- **`HACKATHON.md`** — condensed deploy + dev playbook written for a hackathon
  sprint. Superseded by [`../QUICKSTART.md`](../QUICKSTART.md),
  [`../DEPLOYMENT.md`](../DEPLOYMENT.md), and [`../ONBOARDING.md`](../ONBOARDING.md).
- **`NOTIFICATIONS.md`** — early spec for Telegram notifications via scripts +
  crontab. The feature shipped as a service; see
  [`../../dev_docs/telegram_bot.md`](../../dev_docs/telegram_bot.md).
- **`pd-ps-comments.md`** — review notes on the corporate-memory v1 branch.
  Accepted decisions live in [`ADR-corporate-memory-v1.md`](ADR-corporate-memory-v1.md).
- **`ADR-corporate-memory-v1.md`** — ADR for the corporate-memory v1
  decisions (personal items as a privacy boundary, inline contradiction
  detection, confidence scoring). Archived when the legacy `knowledge_items` store was removed in M7
  part B (#3838); the rebuilt store is
  [`../corporate-memory-v2.md`](../corporate-memory-v2.md).
- **`corporate-memory-governance.md`** — governance design for the legacy
  corporate memory (votes, Required items, `distribution_mode`, the review
  queue). Archived with the legacy store in M7 part B (#3838).
- **`corporate-memory-collector-README.md`** — the README of the legacy
  corporate-memory services (the `CLAUDE.local.md` collector, confidence
  scoring, governance, delivery), archived when the collector and the
  transcript verification detector were removed (#3838).
- **`security-audit-2026-04.md`** — point-in-time security audit snapshot.
  Findings addressed in later releases; see `CHANGELOG.md`.
- **`testing/vm_test_plan.md`** — VM acceptance plan for the Flask/nginx-era
  platform (port 5000, `server/setup.sh`, JSON table registry); none of those
  surfaces exist any more. Current verification lives in `tests/e2e/` and
  `tests/e2e/acceptance/MANUAL_RUNBOOK.md`.
- **`testing/e2e_clean_analyst_bootstrap.md`** — one-off verification script
  for the clean-analyst-bootstrap rewrite (PR #173); its CLI flags and
  endpoints (`--expires-in-days`, `/cli/version`) have since been renamed.

## Policy

Don't edit archived files to "fix" stale references — rewriting historical
planning artifacts is revisionist and loses the record of what was actually
decided when. If an archived doc is genuinely worthless, delete it; otherwise
leave it as-is.
