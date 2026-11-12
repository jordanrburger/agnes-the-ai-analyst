# 08 — What is the token budget model?

Type: grilling
Status: resolved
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

## Ruling (Jordan, 4 Nov)

**A failed question does not start extraction by itself. An admin approves it.** Agnes shows what keeps failing, which
documents would be read and the cost, and an admin starts the run. This replaces the recommendation above. How much the
free candidate filter misses is unmeasured ([ticket 04](04-adding-a-type-without-reextraction.md)), so automatic spending
would be guesswork. It can be revisited with real numbers. How Agnes detects a failed question is not designed yet. Until
it is, an admin starts extraction by hand.

Accepted with it as defaults:

1. Records, entity lists and memory are always on and never call a model.
2. Extraction stays off by default, per collection. Bulk extraction of everything is never a default.
3. An ontology edit stops re-extracting everything. Attribute and wording changes reach the next document processed. A new
   type runs only when an admin starts it, with the document count and cost shown first.
4. A daily spend cap on extraction, which an admin can change live (rule 5). When it is reached, extraction stops until
   the next day and admins can see why. It sits behind a rollout switch, so instances already extracting are not slowed
   until someone sets a number.
5. Declared claims stay optional and capped per publish, with no second model call when a person publishes. The numbers
   are set if that route is built.
6. The memory capture prompt does not change, since items already carry entities (ticket 11). The Memory Coordinator's work
   is not touched.
7. Never extracted: personal memory, chats, table rows and sensitive categories (ticket 06).
