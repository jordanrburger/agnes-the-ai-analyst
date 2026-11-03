# 13 — How do `edges` reads on anchor-only types fit the budget in document mode?

Type: task
Status: open
Blocked by: 12

## Question

[Ticket 12](12-time-the-read-arm-at-scale.md) measured about 100 s against a 20 s budget for `edges` on
a relationship type used only by anchored claims, in SharePoint document mode, for a caller with few
readable collections, on synthetic data. Second-hop edges for the same caller went from 1.5 s to 11 s.

Document-mode instances cannot get source evidence until this fits. Options to try, none tested yet:
read anchored and document evidence as two separate queries and merge them; or start from the type's
edges rather than from all edge memberships.

Re-time on the ticket 12 shape. Check first that the generator's anchor-only type is realistic: relationship
types from the core ontology (ticket 03) may be anchor-only in practice, which would make this the common
case rather than an edge case.
