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
| `regression_of` | string or null | the scope item or PR it regresses, or the triage verdict text |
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

Decided in code against `<prev>` (`git show <prev>:<path>`, function-level diff):

| Class | `regression_of` starts with | Meaning |
|---|---|---|
| regression | `regression` | worked in `<prev>`, broken in the RC; name the PR |
| pre-existing | `pre-existing` | the same code and behaviour exist in `<prev>` |
| new-feature-defect | `new in <version>` | a defect in a feature `<prev>` did not have |
| unknown | anything else / null | not compared yet |

## Triage overrides — `$RUN/triage/lead.jsonl`

One object per line with `id` and only the fields the lead changes
(`severity`, `status`, `regression_of`, `lead_note`, `repro_count`). The report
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
`regression_of`. Tone: facts only, no opinions, no feelings, no blame; say what
happens, who it affects, and what would fix it.
