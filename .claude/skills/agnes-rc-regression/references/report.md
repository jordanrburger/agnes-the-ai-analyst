# Report and regression comment

## Inputs

| File | Required | Content |
|---|---|---|
| `$RUN/<charter>/findings.jsonl` | yes, per charter that ran | schema in `findings.md` |
| `$RUN/<charter>/checklist.md` (`baseline/baseline.md`) | no | pass/fail/blocked/n/a counts for the coverage table |
| `$RUN/triage/lead.jsonl` | no | triage overrides |
| `$RUN/triage/plain/findings_plain.json` | no, but every finding should have one | cs/en plain text, theme, regression |
| `$RUN/triage/verdict_i18n.json` | yes | the headline and reasons, cs and en |

`verdict_i18n.json`:

```json
{
  "headline": {"cs": "…", "en": "…"},
  "reasons": {"cs": ["…", "…"], "en": ["…", "…"]}
}
```

Write the verdict as facts, in this order: whether any open finding blocks the
release; the confirmed regressions with their cause and where the fix goes;
the known defects that are not regressions and since when they exist; what
could not be tested on `<rc-instance>` and why; settings an operator must check
before deploying the release elsewhere. The last reason is always "The release
owner decides whether to ship." No opinions, no feelings, no recommendation
dressed as a fact, no customer or instance names.

## Build

```bash
python .claude/skills/agnes-rc-regression/scripts/build_report.py \
  --run-dir "$RUN" --out "$RUN/triage/report.html" \
  --title "Agnes <rc> regression" --build <image-tag-or-commit>
```

The page is one self-contained HTML file: a language switch (Czech default,
English), the verdict, filter tiles (regressions, serious, minor, all, and the
share reproduced at least twice), findings grouped by theme as collapsible
cards (plain three-point summary first, technical detail one level down, repro
count and confirmation on every card), and the coverage table per charter.
The builder runs `scripts/rc/scan_secrets.py` over the rendered page and exits
2 without writing when anything matches; fix the source row, never the scanner.
It prints the findings that still lack plain-language text.

## Regression comment on the release-cut PR

Post once, as a PR comment (not a review, not a label):

```markdown
## Release regression: <rc> on the test instance

**Status:** <headline, en>

- Baseline: <baseline-instance version and build>, or "invalid: same image tag as the RC; classified in code"
- Regressions against <prev>: <n> (<ids and one-line cause each>)
- Other confirmed findings: <blocker n> blocker · <major n> major · <minor n> minor; none of these is new in <rc> unless listed above
- Not testable on the test instance: <list>
- Deterministic suite (`tests/remote`): <pass>/<total> passed, <n> new failures (<r> regressions, <u> not comparable, <p> pre-existing), <f> fixed in RC — <link to the run>
- Report: <link>

Informational: this regression never blocks the release.
```

Before posting, run the comment text through
`python scripts/rc/scan_secrets.py <file>`. The comment does not gate the
release-cut approval; the agent never labels, approves or queues the PR.
