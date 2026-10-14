---
status: proposed
---

# Personal, agent and organisation memory share one store, separated by Memory Scope

On 2026-10-04 the #3113 thread settled "one capture gesture, two stores": a
person's notes stay in the agent notebook (`agent_memories`) and the
organisation's knowledge in the rebuilt corporate memory (`memory_items`),
meeting only at the `remember` tool. This record reverses that. Every kind of
memory is a `memory_items` row whose revisions each carry a Memory Scope
(everyone, a group, one person, an agent for every caller, an agent for one
caller), and every read takes the reader's scopes and filters in SQL, so the
organisation pipeline cannot read a personal item, let alone propose from one.

Why: two stores meant two access rules (the shared-agent notebook leak fixed in
#4078 had no counterpart in corporate delivery), three rule-file budgets with
no allocator, two erase paths, no retrieval for notes beyond the budget, and
no route at all for the personal signals session analysis already
finds. In the 2026-10-11 memory benchmark the agent wrote no note on its own,
and the automatic-capture arm could not run because `capture.py` drops them.
(That B1 relay ran on `claude-opus-4-6`, the unpinned engine default; a re-run
on `claude-opus-5-5` is the go/no-go before the store moves.) What still
differs by scope is policy,
written down once: the owner approves personal and agent items with no memory
check and may hard-delete them; organisation items are reviewed, checked and
retired with history.

Considered: keeping two stores and sharing only signals and proposals (least
churn for the notebook code, but it keeps both access paths); promoting a
personal note by changing its scope (rejected in review: it would replace the
person's note and show its text to reviewers, so promotion submits a
generalised statement and keeps a private link);
folding domains into the scope (loses the domain grant check, so domains stay a
separate axis). Design: [2026-10-12-unified-memory-scopes-design.md](../superpowers/specs/2026-10-12-unified-memory-scopes-design.md).
