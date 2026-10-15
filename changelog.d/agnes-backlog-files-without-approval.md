### Internal

- The `agnes-backlog` dev skill files issues without waiting for the person to
  approve a proposal: once the drafts pass the lint and the race guard finds no
  new match it files them and reports what it filed, with the rationale for
  Priority, Effort, area and readiness. Scoping questions, duplicates and an
  unfixable lint error still stop it before anything is written, a comment on
  an existing issue is posted only when the request asked for it, and a dry run
  still writes nothing.
- Every issue the skill drafts now opens with a plain-language `## Summary`, and
  a bug with a known cause carries a `## Suggested fix` with a `Do not:` list
  of tempting wrong fixes. The templates end with the bare footer line, so a
  draft that follows them passes lint rule C13, and the write script reads its
  arguments in a form the Skill tool's argument substitution leaves intact.
