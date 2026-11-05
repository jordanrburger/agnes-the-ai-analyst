# 19 — What is a topic, and how does a metric relate to one?

Type: grilling
Status: open
Blocked by: —

**For Jordan, Zena and Michal when they talk next. Don't pick this up from the frontier unasked.** Zena is also checking Improvement
for what can link and where names collide, so start from that.

## Question

Jordan's view from the 5 Nov call: ARR is a metric in the semantic layer, related to a topic such as finance, and not a topic itself. #6411
is the reverse, where a Topic page for ARR gathers the metric with its decisions and memory. Which is it, and what does the graph need
to know?

## The words today

From `GLOSSARY.md` on #6411's branch. Nothing was run.

| Word | What it means | Who sees it | Where it comes from |
|---|---|---|---|
| Topic (Brain, #6411) | One business concept such as ARR, with its definitions, decisions, memory items and ready answers | Each viewer gets only the items they may see | Grouped from names in text by `src/knowledge_topics.py`, with no LLM and no graph link |
| Subject (Brain, #6411) | How Brain names a Memory Domain when it groups Topics, such as Finance | Viewers | Admin-made Memory Domains |
| Conversation Topic | A recurring kind of request, found by grouping conversations | Admins, in session analysis | Conversations |
| Category | A broader group in session analysis, above Conversation Topics | Admins, in session analysis | Session analysis |
| Tag | A public word on an Artifact, from its keywords. Its earlier name was topic, and the code still says so (`src/artifacts/topics.py`) | Anyone who can read the artifact | The author or agent |
| Agent Topic, Team topic | A lasting conversation with an agent, or in a Chat Channel | Its participants | People |

That's several meanings of "topic" before the graph adds its own. Grouping has the same problem: #6411's glossary says to avoid "Area" for
Subject, while decision forms in the same PR say "Area".

## Recommendation for Jordan (not a decision)

**A metric stays a metric everywhere, and a topic is something it relates to.** This follows Jordan's view. It's the only option where
the semantic layer stays the one source for what a metric is. There are two ways to get there:

- **Option A, recommended: keep Brain's page, and change what it's called and what it's built from.** ARR's page stays useful, since it
  gathers what agents use about ARR, but it's the metric's page, not a Topic. A concept with no metric, such as a churn policy, can
  still have a page. Then "Topic" is free for the level above, and Subject may already be that level.
- **Option B: keep Topic as #6411 has it,** with a metric as one member, and add a relation up to Subject. It costs less now, but the
  naming problem stays and ARR is still a Topic.

**For the graph, whichever is chosen:**

1. **No Topic type in the graph until this is settled.** Ticket 03's core types don't have one, and "about" links point at organisations
   only. A new type is cheap to add later and hard to rename once agents and pages rely on it.
2. **Relate metrics to Subjects or Categories, not to Conversation Topics, unless Jordan rules otherwise.** Jordan suggested relating a
   metric to session analysis's categories and topics. Conversation Topics are found from conversations and only admins can see them,
   while ticket 06 keeps chats out of the shared graph. A discovered topic's name can reveal what people have been asking about, so
   putting it on a shared node would widen who sees it. Whether a fixed Category's name carries that risk needs checking.
3. **Grouping by name isn't a graph link.** #6411's Map matches a topic to a node with the same name. That's fine for browsing, but it
   hits the namesake problem from ticket 02, so it shouldn't become an edge.

Whichever word wins goes in `GLOSSARY.md` in the same PR (rule 17). `agnes-domain-language` is the skill for that.

## Not in this ticket

Open questions that should propose a metric rather than a decision, decisions needing to be applied and followed, and Improvement and
Brain becoming one surface with a reviewer role. Jordan raised these on the same call. They're about Brain and Improvement, not the
graph, so they belong with that conversation.
