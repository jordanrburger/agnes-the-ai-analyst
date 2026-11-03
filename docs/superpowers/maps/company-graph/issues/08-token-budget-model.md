# 08 — What is the token budget model?

Type: grilling
Status: open
Blocked by: 04

## Question

Per-source switch, daily cap, what triggers extraction, what is never extracted. Include the
real cost of "no extra LLM call": a publishing agent spends output tokens on declarations, and
changing the memory capture prompt touches work the Memory Coordinator owns.

## Recommendation for Jordan (not a decision)

Records are always on and cost nothing. Declarations are optional per publish, with no second
call when the publisher is a person. Extraction is off by default, per collection, under a daily
cap, and triggered by a question the graph failed to answer rather than by ingestion. Bulk
extraction of everything is never the default.
