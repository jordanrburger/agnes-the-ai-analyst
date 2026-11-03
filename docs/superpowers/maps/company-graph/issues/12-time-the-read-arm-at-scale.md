# 12 — Does the anchored read arm stay within budget at about 3.7M claims?

Type: task
Status: open
Blocked by: 01

## Question

Ticket 01's read-cost column is reasoned, not measured. On a local synthetic database at that size,
with no customer data and no LLM calls, time the search, edges, neighbors and type-map queries before
and after adding the arm, for a caller with a few thousand readable anchors.

Check: plans with the arm off are unchanged; reader queries run before the read transaction; pool use
under concurrent reads; whether array or subselect form is better; lock contention from one anchor
collection per kind. If the numbers break the budget, reopen ticket 01.
