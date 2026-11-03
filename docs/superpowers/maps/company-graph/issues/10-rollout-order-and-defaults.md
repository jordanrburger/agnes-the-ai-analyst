# 10 — What is the rollout order, and how does a customer get this without configuring everything?

Type: grilling
Status: open
Blocked by: 03, 06, 07, 08

## Question

Which route ships first, on which instance, behind which rollout switch (rule 19), and what does
a customer get with no configuration?

## Recommendation for Jordan (not a decision)

Start with the record route on the internal instance, which runs in collection mode, one rollout switch
per route, default off. Document-mode instances wait for ticket 13.
Then declared claims. Then a customer. The core ontology works with no configuration; company
types and entity lists are optional additions. Do not widen until ticket 07's questions pass and
Test B has reported.
