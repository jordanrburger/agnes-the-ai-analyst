# SA2-15: repeated questions

Slice SA2-15 of the session-analysis v2 umbrella (#4330), memory-facing
(TEAG-293). The Company Brain blueprint asks that the organisation is "never
asked twice"; the decision log (D3a, #4756) consumes this.

Open Knowledge Questions already group `knowledge_missing` memory signals by
`question_key` (the subject, lower-cased with spacing collapsed) with counts,
first and last seen, and reopening after a decision. This slice adds four
things, with no new LLM extraction and no migration.

## (a) History that carries across prompt versions

Today every read filters `prompt_version = SIGNALS_PROMPT_VERSION`, so a
prompt bump resets every question to the conversations re-read since.

- A conversation contributes the signals of the **newest prompt version that
  captured it**: the highest `memory_signal_captures.prompt_version` with
  status `complete`, at or below the current version. A conversation never
  re-read at the current version keeps its older signals. A re-read
  conversation counts once, at its new version, so nothing is double counted,
  and a re-read that no longer finds the question drops it.
- A decided question reopens only for a signal created **after** the
  decision, from a conversation the decision did not consider. Older
  history joining a question never reopens it.
- Each question reports `versions`: the signals behind it per prompt version.
- The call sites keep their signatures: `prompt_version` becomes the ceiling,
  so #4756's `threads(question_key, prompt_version=...)` keeps working.

## (b) Merging paraphrased subjects through Conversation Topic

Two questions are paraphrases when their conversations share a dominant
Conversation Topic (from `session_conversation_paths`, SA2-2) and their
subjects overlap on content words (`lexical_score` ≥ 0.5). Paraphrases form
connected groups. Each question lists its `paraphrases` (other question ids),
and the read API returns the group's combined counts. A question keeps its
own `question_key` and decision state: merging is for reading, never a
rewrite of keys, so the decision log's key stays the one expression,
`question_key_sql`, shared with #4756.

## (c) Same-Topic recurrence

Each question lists `topics`: the Conversation Topics its conversations fall
in, with the number of conversations in each, most first. A question asked
in one Topic by several conversations is recurring there.

## (d) A per-question read API

`GET /api/memory/open-questions/{question_id}`, admin only like the rest:
the question with its history, Topics and paraphrases, the conversations
behind it (newest first, at most 200) with their prompt version and Topic,
and the paraphrase group's combined counts. CLI `agnes admin memory questions
show <id>`. Audited as `memory.signals_browse`, like the list. No MCP tool:
an agent never curates (spec §7). API reference and OpenAPI snapshot updated.

## Coordination with #4756

#4756 adds `question_key_sql(column)`, a `decided` status and `decision_id`
to the same module. This slice adds the identical helper and uses it, adds
no status, and names no field `decision*`, so the second to land merges
mechanically.

## Tests

- Exception 3 (non-obvious SQL): a re-read conversation counts once at its
  new version; an un-reread one keeps its old signals; old history never
  reopens a decided question.
- Basic coverage of the read route: the main case, `404` for an unknown id,
  and the paraphrase boundary (shared Topic and overlap merge; overlap
  without a shared Topic does not).
