# Findings format

## `$RUN/<charter>/findings.jsonl`

One JSON object per line:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | `<charter>-<nnn>`, e.g. `C3-004`; baseline findings `BL-<nnn>` |
| `charter` | string | `baseline`, `C1`…`C8`, `W2A`…`W2C` |
| `title` | string | one line, what is wrong (not what was tested) |
| `severity` | `blocker` \| `major` \| `minor` | see below |
| `surface` | `UI` \| `API` \| `CLI` \| `MCP` \| `WS` | where it was observed |
| `persona` | string | which persona (never its credentials) |
| `steps` | string | the minimal steps, with routes and bodies (secrets removed) |
| `expected` | string | what the scope item or docs promise |
| `actual` | string | what happened: status, error code, observed state |
| `evidence` | list of paths | files under `$RUN/<charter>/evidence/` or `shots/` |
| `repro_count` | integer | independent reproductions |
| `suspected_area` | string or null | `file:line` in `$RUN/src` if known |
| `baseline_result` | string or null | the same steps on `<baseline-instance>`: `reproduces`, `does-not-reproduce` or `cannot-run: <reason>`; null when the baseline comparison is invalid |
| `regression_of` | string or null | the scope item or PR it regresses, or the triage verdict text |
| `domain` | string, optional | the `domain:*` label of the domain that owns the defect, from `labels` in `tests/remote/domains.yaml`; leave it out when no domain clearly owns it |
| `tests` | list of node ids | required to file a finding of the deterministic suite (`baseline`) that has no `key`: its failing tests, e.g. `tests/remote/test_smoke.py::test_x` |
| `key` | string | the finding's exact `key` in the run's `result.json`, e.g. `upgrade:migrations`; give it whenever the run has a `result.json`, because the daily run identifies the failure by it; list any other failing test the same defect explains in `tests` |
| `status` | `confirmed` \| `unconfirmed` | set by the confirmation rule |

The lead may add `lead_note`, and after triage `status` may also be
`resolved`, `not-a-bug` or `duplicate` (these are counted as closed).

## Confirmation rule

A finding is `confirmed` only after **two independent reproductions**
(`repro_count >= 2`): a second run from a clean state, not a re-read of the
first response. An intermittent defect records `k of n` attempts in `actual`
and is confirmed only when `k >= 2`. Everything else stays `unconfirmed` and is
shown as such in the report.

## Severity

- **blocker** — a proven regression that loses or exposes data, opens a
  security hole, or breaks a core flow (sign-in, chat, query, sync) without a
  workaround.
- **major** — a serious defect with a workaround, a security weakness without
  proven exposure, or a regression on a secondary flow.
- **minor** — cosmetic, wording, a rare edge case, tooling.

Severity is about impact; whether it is new is a separate field.

## Regression classes (set in triage)

The class comes from the baseline instance, which runs `<prev>` with the same
configuration as the RC. Every confirmed finding is reproduced there with the
same steps and persona before it is classified:

| Class | `regression_of` starts with | Set by the baseline when | Meaning |
|---|---|---|---|
| regression | `regression` | `baseline_result: does-not-reproduce` | worked in `<prev>`, broken in the RC; name the PR |
| pre-existing | `pre-existing` | `baseline_result: reproduces` | `<prev>` behaves the same |
| new-feature-defect | `new in <version>` | `baseline_result: cannot-run`, because the feature does not exist in `<prev>` | a defect in a feature `<prev>` did not have |
| unknown | anything else / null | not reproduced on the baseline and not compared in code | not compared yet |

The code comparison against `<prev>` (`git show <prev>:<path>`, a
function-level diff, `git log <prev>..<commit> -- <path>` for the PR) is the
fallback only: when the baseline cannot run it for another reason (a flag or
topology it lacks, a persona it cannot have), or when the baseline comparison
is invalid because both instances report the same `image_tag` or `build_tag`
on `/api/version`. A finding classified that way says so in `lead_note`
(`classified in code: <reason>`).

For the deterministic suite the same classes come from
`scripts/rc/summarize_junit.py --baseline-junit`: a new failure that passes on
the baseline is a regression, one that fails there too is pre-existing, one
the baseline skipped or does not have could not be compared (usually a new
feature; a test file added or changed since `<prev>`, passed with
`--changed-tests`, that fails on both is the same case), and
a baseline failure that passes on the RC is fixed in the RC. Known issues keep
their list, labelled with the baseline outcome; `baseline passed: regression`
on a known issue makes it a regression.

## Triage overrides — `$RUN/triage/lead.jsonl`

One object per line with `id` and only the fields the lead changes
(`severity`, `status`, `baseline_result`, `regression_of`, `lead_note`, `repro_count`). The report
applies them over the charter's row.

## Plain-language text — `$RUN/triage/plain/findings_plain.json`

```json
{
  "C3-004": {
    "theme": "security",
    "regression": "no",
    "title": {"cs": "…", "en": "…"},
    "what":  {"cs": "…", "en": "…"},
    "why":   {"cs": "…", "en": "…"},
    "next":  {"cs": "…", "en": "…"}
  }
}
```

`theme` is one of `feature-flags`, `security`, `chat`, `data-access`,
`accounts-tokens`, `admin-config`, `cli-mcp`, `ui-accessibility`,
`performance`, `test-tooling` (another value becomes its own group).
`regression` is `yes`, `no`, `new-feature-defect` or `unknown` and wins over
`baseline_result` (`reproduces` → `no`, `does-not-reproduce` → `yes`), which
wins over `regression_of`. Tone: facts only, no opinions, no feelings, no blame; say what
happens, who it affects, and what would fix it.
