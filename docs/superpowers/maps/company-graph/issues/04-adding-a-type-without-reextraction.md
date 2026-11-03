# 04 — How does adding a type avoid re-extracting everything?

Type: research
Status: open
Blocked by: —

## Question

Spec §11: a new type after the first full run means re-extraction at LLM prices, and any
prompt change makes every file stale. Which routes are unaffected, and can extraction be
limited to the documents a new type could plausibly touch?

Check: what actually marks a file stale, whether staleness can be per type rather than per
prompt, and whether records and declared claims can be re-read for free. Expected answer for
the record route is yes; prove it.
