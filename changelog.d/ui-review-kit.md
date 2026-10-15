### Internal

- `/agnes-review` gains a UI reviewer, `agnes-reviewer-ui`, that runs when a change touches `web/src/`, `app/web/templates/` or `app/web/static/` and reports where a page is built from something other than the shared patterns, citing the catalogue row, decision or UX principle to use instead. The builder agent follows a new UI work playbook (`agnes-conventions/references/ui.md`) for any web change, and three UX principles are accepted: one meaning, one word, one mark; exceptions carry marks; a clickable row is a row.
