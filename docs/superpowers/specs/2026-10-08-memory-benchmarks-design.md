# Memory benchmarks — running LoCoMo and LongMemEval against Agnes

Status: design, awaiting review (2026-10-08)
Origin: the memory coordinator session. Two needs: every change to Agnes memory
should be measurable as better or worse, and Keboola wants credible public
numbers for Agnes memory and the "company brain".
Related: personal chat memory (#3113, #3352, #3361), corporate memory rebuild
(#3258 / TEAG-293, spec PR #3273), fact graph (#2752), closed memory survey #1505.
Tracking: #3840 (sub-issue of #3258).

This document changes no product code. It decides **what system is under
test**, how each benchmark phase maps onto real Agnes surfaces, and what an
honest number has to come with. It also defines the offline harness that
produces the numbers and the spike that produces the first one.

## 1. Summary of decisions

1. **The system under test is personal chat memory (Memory Notes).** Corporate
   memory is not an arm. Its design filters out personal facts before storing
   anything (rebuild spec §5.2), and today it delivers nothing to an agent.
   Every LoCoMo question and almost every LongMemEval question is a personal
   fact, so a corporate-memory arm would score at the no-memory floor. That
   result is a property of the design, not a measurement. It is recorded as a
   finding (§3.2), not run.
2. **Five arms**, all scored by the same pinned answerer and judges:
   - A0 — no memory
   - A1 — full context
   - A2 — plain RAG over raw turns
   - B1 — Memory Notes, the primary arm
   - B2 — automatic capture into Memory Notes, defined now and run once the
     rebuild routes personal signals to `/me/memories`
3. **Ingest goes through real agent turns.** Each benchmark session is relayed
   to the user's default agent in its own one-shot turn. Notes exist only if the
   agent itself calls `remember`. No notes are written directly into the
   database.
4. **The headline uses a fixed answerer.** It reads exactly the notebook file a
   turn receives. Answers through the real agent response path are reported
   alongside as a second number, never mixed into the first.
5. **We do not reuse Mem0's harness. We port its dataset loaders.** Their judges
   are far more lenient than the official ones. Their LongMemEval answerer
   prompt contains rules fitted to individual test questions. Their README
   numbers are not reproduced by their own committed result files (§2).
6. **Judges are pinned and published:**
   - LongMemEval: the official per-type prompts.
   - LoCoMo: the official token F1, plus the Mem0-paper "J" judge.
   - Mem0's lenient harness judge is used only as a sensitivity row, so readers
     can see the gap.
7. **Data is downloaded at run time into a gitignored directory and checked
   against pinned SHA-256s. Nothing is committed.** LoCoMo is CC BY-NC 4.0
   (non-commercial). Publishing numbers on it needs a legal sign-off first
   (§10, open question 1).
8. **Three tiers:**
   - regression: about $30–90, about 1.5 h
   - pre-publication: about $200–650
   - publication: about $3k–10k, dominated by B1 ingest on LongMemEval_S
   The spike measures the per-turn ingest cost that all three estimates rest on.

## 2. The starting harness, read in source

`mem0ai/memory-benchmarks`, read at `4b61c5d3`, Apache-2.0. Ingest → Search →
Evaluate per benchmark under `benchmarks/{common,locomo,longmemeval,beam}/`.

**No backend seam.** `Mem0Client` (`common/mem0_client.py:35`) is a concrete
class that branches on `oss` and `cloud`. Each runner constructs it directly.
The cheapest way in would be a shim that speaks the OSS server's three HTTP
endpoints:
- `POST /memories`
- `POST /search`
- `DELETE /memories`

That shim would force Agnes into Mem0's shape: `add()` per turn, then top-k
search by query. Agnes has neither. Memory Notes are written by the agent and
read as one whole file. A shim would therefore be a second memory system
wearing Agnes's name, so we do not build one.

**What we keep:**
- The loaders (about 150 lines each): session ordering by parsed date, one
  memory namespace per LoCoMo conversation or LongMemEval question,
  LongMemEval's `question_date` as "today".
- The result layout idea: per-question JSON, resumable phases.

**What we do not keep:**
- *Judges.*
  - The LoCoMo judge marks an answer correct if it "includes AT LEAST ONE
    correct item from the gold answer's list". It also accepts dates within 14
    days and durations within 50% (`locomo/prompts.py:218-245`).
  - The LongMemEval judge replaces the official per-type prompts with one that
    says "When in doubt, lean toward 'yes'" (`longmemeval/prompts.py:265-342`).
- *Answerer prompts.*
  - The LongMemEval answerer contains rules fitted to individual questions, for
    example "chandelier counts as jewelry" (`longmemeval/prompts.py:138-147`).
    That is test-set leakage.
  - The LoCoMo answerer forbids abstaining ("NEVER say 'not specified'") and
    hard-codes the dataset's year range.
- *top-k 200 with best-of-cutoff reporting.* LoCoMo conversations are 369–689
  turns, so 200 retrieved single-turn memories is a large share of the whole
  conversation.
- *Image `query` field.* LoCoMo image turns carry an annotator search query
  that is not part of the dialogue. Mem0's loader ingests it; we ingest only
  `blip_caption`.

**Their published numbers.** The README reports LongMemEval 94.4% (472/500,
top-200) and LoCoMo 92.5% (1425/1540), with gpt-5 as both answerer and judge.

Recounting the committed per-question files gives:
- LongMemEval 467/500 (93.4%)
- LoCoMo 1410/1540 (91.6%)

The commit that raised the numbers (`4b61c5d3`) changed only `README.md`. The
LoCoMo result files also record 156 re-run question ids spliced into the top-200
file. We cite their numbers as "reported, not reproduced from the artefacts"
and compare with them only under the sensitivity judge (§6.3).

## 3. What is the system under test

### 3.1 The memory paths, as they exist on 2026-10-08

| Path | Write | What a turn receives | Fit to LoCoMo / LongMemEval |
|---|---|---|---|
| **Memory Notes** (personal) | Only when the agent calls `remember` (MCP `app/api/mcp/foundation_tools.py:5940` → `app/chat/user_memory.py` `remember_from_chat` → `app/api/agent_memory.py` `write_memory`), or when the owner writes through the API. No automatic extraction exists. `memory_write_mode` `propose` → pending note, `auto` → active note. | The whole notebook as `.claude/rules/agnes_memory.md` in the engine's workspace archive (`app/chat/user_memory_rules.py`, `app/api/kai.py` `_user_memory_members`). Only notes activated before the session started are included, packed newest-first into `_MEMORY_BUDGET_CHARS = 24000`; older notes are dropped. No retrieval, no top-k. | **Direct.** Both benchmarks ask about one person's past conversations. |
| **Corporate memory rebuild** | Session analysis → signals (M1, on `main`) → proposals and review (M2a, on a branch) → delivery (M3, not built). | Legacy `knowledge_items` delivery (`km_*.md`) is being retired and the pilot's items have been wiped; the rebuild's items reach no agent until M3. | **None by construction.** See §3.2. |
| **Fact graph / claims** | One LLM call per Collections document (`connectors/sharepoint/facts_extraction.py`), no path from conversations. Temporal validity is `document_date` only. | Pull-based MCP tools `graph_search`, `graph_claims`, … | **Indirect.** Conversations would have to become documents first. |

### 3.2 Why the corporate path is a finding, not an arm

A LoCoMo or LongMemEval session would reach the rebuild through the analyst
JSONL upload (§4.1 explains why that is the only ingest that keeps
backdated timestamps). Three things then remove almost everything a question
asks about:

1. **Facet extraction clips the transcript.** It keeps 6,000 characters (40%
   head, then tail; `src/session_analysis/prompt.py`) and emits at most 5
   signals per conversation (`src/session_analysis/signals.py`).
2. **Personal signals are dropped before storage.** §5.2 of the rebuild spec,
   implemented in `src/corporate_memory/capture.py` `_drafts`, drops a
   signal with `audience_hint=personal`. "Caroline researched adoption
   agencies" is personal by every reasonable reading.
3. **Approval fails closed.** `auto` needs support from at least
   `min_distinct_users` (2) distinct users. One benchmark user can never
   provide that. A benchmark run would need an explicit auto-apply policy that
   no customer runs, and it would have to say so.

Running that arm would cost money and report a number near A0. The useful
statement is the reason, so it goes into the report as a finding: *the
corporate path does not store personal facts; a personal-memory benchmark
measures Memory Notes.*

The rebuild does intend to route personal signals to pending notes on
`/me/memories` (rebuild spec §5.2, §8.3, decision row 13). When that ships,
it becomes arm **B2** (§4.2). The corporate path proper is measured by the
rebuild's own labelled corpus and by the company-brain benchmark in §8.

### 3.3 Arms

| Arm | Memory | Ingest | Context given to the answerer |
|---|---|---|---|
| **A0** no memory | none | none | question only |
| **A1** full context | the whole history | none | every session, dated, in order |
| **A2** raw-turn RAG | harness-side index over raw turns | embed each turn with its session date | top-k turns (k = 10; 5 and 20 as sensitivity), re-sorted by date |
| **B1** Memory Notes (primary) | the user's default agent notebook | relayed replay through real one-shot agent turns, `memory_write_mode=auto` | the `agnes_memory.md` the question's session actually receives |
| **B2** automatic capture (later) | the same notebook | sessions relayed as B1 does, in web-chat sessions (origin `session`) → chat-corpus facets → signals → personal routing → notes (revised 2026-10-14, §4.1) | the same as B1 |

What each arm is for:
- **A0 is the floor.** It catches questions answerable without memory.
- **A1 is the reference every published memory number has to sit next to.**
  The Mem0 paper's own full-context baseline (72.9) beat every memory system
  in it, including its own.
- **A2 is the "verbatim" baseline.** The prior research report cites arXiv
  2601.00821: verbatim storage beat LLM-extracted memory by +15.9 points on
  LoCoMo and +22.0 on LongMemEval-S. B1 is extracted memory, so A2 is the arm
  it most needs to beat.
- A2 uses the same 384-dimension embedding model as Collections
  (`src/ingest/embeddings.py`, from the `agnes[embeddings]` extra) plus
  lexical scoring. Its numbers then also say something about how a Collections
  verbatim store would perform.

Later arms, listed so nobody builds them by accident before the four above are
stable:
- **G1, the fact graph** (LoCoMo only; sessions become documents in a test
  collection).
- **C1, Collections verbatim** (sessions as collection documents, read through
  `knowledge_search`).

## 4. Mapping each phase onto Agnes surfaces

### 4.1 Ingest

**One benchmark user per notebook.** The harness provisions one user per LoCoMo
conversation, or per LongMemEval question (each has its own haystack), with
addresses like `bench-<run>-<item>@bench.invalid`. Each user's default agent
is set to `memory_write_mode=auto`. Notebooks never share a user, so nothing
leaks between items.

**Relayed replay, one turn per session.** For each session, in date order, the
harness calls `POST /api/v1/agents/{default-slug}/responses` as that user. It
reuses `scripts/eval/arms.py` `ChatSurface`. The input is the session
transcript with its date, framed neutrally:

- LoCoMo: `This is my conversation with {speaker_b} from {date}. I am {speaker_a}.`
  followed by `{speaker}: {text}` lines. Image turns get
  `[shares an image: {blip_caption}]`.
- LongMemEval: `This is a conversation I had with an AI assistant on {date}.`
  followed by `user:` / `assistant:` lines. The `has_answer` markers are
  stripped.

The relay message does not tell the agent to remember anything. The headline
measures the product as it behaves, including its judgement about what is
worth a note. A diagnostic ingest policy, `instructed`, appends "Keep anything
worth remembering about me." This gives an upper bound on the write path. It
is reported separately and never as the headline.

**Capture policy and retrieval fail differently, and are reported apart.** The
notebook's own recipe (`app/chat/user_memory_rules.py`) asks the agent to keep
what the user says about themselves: standing preferences and their work. A
relayed multi-speaker conversation therefore tests the capture policy as well
as recall. A miss because nothing was written is a capture-policy result. A miss
with the fact in the notebook is a retrieval or answering result. The
write-recall and budget-shadowing diagnostics (§6.4) keep the two apart, and
LoCoMo scores are also split by whether a question is about the notebook owner,
the conversation partner, or both.

**Why relayed rather than lived.** LongMemEval asks about things the
*assistant* said (`single-session-assistant`, 56 questions). A lived replay,
where the user's turns are sent and the agent answers freshly, would replace
those assistant turns and invalidate the answers. Neither the chat API nor the
engine accepts pre-written assistant turns. A lived variant restricted to
`single-session-user` questions is a later fidelity check on the relayed
framing.

**Sessions within one notebook run in order, never in parallel.** A note is
included only if it was activated before the reading session started.
Different notebooks run concurrently.

**Instance settings the run must disclose:**
- `chat_user_memory` switch on.
- Agent profiles on.
- Postgres app state.
- `chat.agent_memory_writes_per_hour` raised. The default of 20 per hour
  rate-limits a replay that compresses months into minutes. Raising it changes
  no behaviour except pacing.

**Timestamps.** Chat messages are stamped by the server and cannot be
backdated, and a note's `activated_at` stays the time of ingest. A note's
`created_at` is backdated to its source session's date (amended 2026-10-14,
after review on #3840). M8 (#4247, still open on 2026-10-14) makes the
notebook render each note's saved date from `created_at`, and the answerer is
told "Today is" the dataset's date. Left at the ingest date, every note would
read as saved years after the question's "today", and a relative date left in a
note would be anchored to the wrong year. Until M8 lands, `agnes_memory.md`
shows no dates, so backdating changes only the newest-first order; B1 reads the
delivered file, so it picks the dates up as soon as the renderer does. After each relayed session the harness sets `created_at` on the
notes that session created (every new note id, whatever its status) to the
session's date, and records how many in `notes_backdated` on the ingest row.
This makes a note look as it would to a person who had these conversations on
those dates. Two side effects, both closer to real use: newest-first budget
order follows the conversation dates, and the per-hour write limit, which
counts by `created_at`, no longer sees months of conversations as one hour.
Dates written into a note's text are still reported separately (§6.4).

**B2 ingest.** Superseded on 2026-10-14 by the unified-memory spec (#4481,
§12 there): personal capture reads only conversations a person typed, so B2
relays through chat as B1 does, then drains chat-corpus session analysis. The
original upload design (`POST /api/upload/sessions` with Claude Code-shaped
JSONL) is not built.

**Which LoCoMo speaker is the user (decided 2026-10-14, for B2; B2 is not
built yet).** B2 uses B1's relay unchanged. `speaker_a` is the notebook owner
and the whole relayed transcript is one user turn, the owner's: "This is my
conversation with {speaker_b} from {date}. I am {speaker_a}." followed by every
line of both speakers, each prefixed with the speaker's name. Neither speaker
is mapped to the assistant role: neither API accepts pre-written assistant
turns, and splitting the dialogue into owner turns and agent-written replies
would replace half the conversation (the same reason B1 is relayed, not lived).
Consequences, reported rather than worked around:
- M9 reads only the owner's own typed turns, so it sees the whole transcript,
  both speakers' lines included. Its gates decide what is about the owner: a
  fact about `speaker_b` is expected to be refused (U5: first-person facts about
  the person). LoCoMo's "about the conversation partner" split (§6.4) shows
  that cost, as it does for B1.
- The relay must run in a web-chat session (origin `session`), not through the
  agent API with a personal access token. B1's relay uses a PAT, so its
  sessions have origin `user_pat`, which M9's corpus rule (`session` or
  `slack_dm` only) does not read. A B2 that copied B1's transport would capture
  nothing. B2 therefore signs in as the bench user and drives a web chat
  session for each relayed session.

### 4.2 Retrieve

"Retrieve" means whatever a turn actually receives:

- **B1 and B2:** the harness renders the notebook a fresh session of that user
  would receive by calling, in-process against the instance's Postgres, the
  functions that build that member of the engine's workspace archive:
  `app/api/kai.py` `_user_memory_agent` and `_user_memory_members`, on a
  `ChatSession` that stands for the user's next web conversation (amended
  2026-10-14). That is the real delivery path of `agnes_memory.md` with its
  gates (the `chat_user_memory` switch, the session's scope, "chat without
  memory", the write mode) and its per-reader filter (`memory_visible_to`). A
  gate that refuses stops the run instead of scoring an empty notebook. It cannot fetch
  the archive itself: `GET /api/kai/workspace` takes the engine's per-session
  credential, which the one-shot response API never hands out. What the
  harness gets is therefore the product's own selection (`select_in_budget`,
  the 24,000-character budget, newest first), not a reimplementation of it.
  It is frozen to a file at the end of ingest, so answering never depends on
  live state. Per question it also records:
  - note count
  - characters
  - shadowed-note count, meaning notes dropped by the budget
- **A2:** the top-k turns with their session dates.
- **A1:** everything. LongMemEval_S haystacks are about 122k tokens at the
  median, which fits a 200k-context answerer. LongMemEval_M (about 500
  sessions per question) does not, and is out of scope.

**Every arm reports the size of the context it handed to the answerer.** A
score is never shown without the number of context tokens it took. This is
the answer to the top-k inflation dispute: a result that needs 200 retrieved
memories says so in the same row.

### 4.3 Answer

- **Fixed answerer (headline).** One pinned model and one pinned prompt for
  every arm.
  - The prompt is ours: short, neutral, and it allows abstaining ("If the
    context does not contain the answer, say you do not know").
  - It gives "today" as LongMemEval's `question_date`, or as the last session's
    date for LoCoMo.
  - It runs through `connectors/llm` `StructuredExtractor.extract_json` with
    the schema `{answer: string}`, because that client has no free-text
    completion call.
  - Using a JSON wrapper is a disclosed deviation from free-text answering.
- **End-to-end answer (B1 only, secondary).** The question goes to the same
  user's default agent through `POST /api/v1/agents/{slug}/responses` in a
  fresh session, as `On {today}: {question}`. This measures what a user
  actually gets: the agent's own model, its tools, and its decision whether to
  trust the notebook. It is reported next to the headline. It is never pooled
  with the headline, because its answerer is not matched across arms.

### 4.4 Judge

The judge sees only the question, the gold answer and the response, never the
context.

| Benchmark | Primary metric | Second metric | Sensitivity only |
|---|---|---|---|
| LongMemEval | Official `evaluate_qa.py` per-type prompts (`xiaowu0162/LongMemEval` @ `9e0b455f`, `src/evaluation/evaluate_qa.py:24-43`), verbatim | — | Mem0 harness unified judge |
| LoCoMo cat. 1–4 | Official token F1 (`snap-research/locomo` @ `3eb6f2c5`, `task_eval/evaluation.py`; multi-hop uses partial F1 over sub-answers, open-domain answers are cut at `;`) | Mem0-paper J judge, verbatim as reproduced in `getzep/zep-papers` @ `4434662f` (`locomo_eval/zep_locomo_eval.py`) | Strict: LongMemEval's base "contains the correct answer" prompt (built 2026-10-14, the Strict column); Mem0 harness LoCoMo judge |
| LoCoMo cat. 5 | LongMemEval's official abstention template, scored separately | Official string rule ("not mentioned" / "no information available") | — |

**Judge model.** Every LLM judge runs as `gpt-4o-2024-08-06` at temperature 0.
That is the LongMemEval paper's judge, reported at more than 97% agreement
with human experts. It runs through `connectors/llm`'s `openai_compat`
provider.

If that snapshot is no longer served, the run uses a pinned Claude judge
instead. The report then states the substitution and the agreement between the
two judges on the 152-question LoCoMo slice. The answerer is never also the
judge.

**Hand audit before a paid run.** A lenient judge pushes every arm towards
the A1 ceiling and hides the differences between them. Before any paid
`regression`, `prepublication` or `publication` run, the judges are audited on
about 50 verdicts from an earlier run (the `dev` tier is enough):
`python -m scripts.bench_memory.audit sample --run-dir <run>` writes a blind
sheet of LoCoMo category 1–4 verdicts, half of them cases where J and Strict
disagree, with the judges' labels kept in a separate key file. A person marks
each answer correct or wrong against the gold answer, without the context, and
`audit score` reports each judge's agreement and how many wrong answers it
accepted. The audit result goes in the run's report and the PR or issue that
asks for the paid run's budget.

**On-prem and parity.** No new cloud dependency is involved: both providers
are already in `connectors/llm`, and the harness runs anywhere Python and an
API key are.

## 5. Where the harness lives

The harness goes in `scripts/bench_memory/`, next to `scripts/eval/`, which the
rebuild spec's §8.4 keeps as the offline benchmark harness. It follows the
`scripts/bench_extraction/` pattern: arms behind a protocol, a registry file,
and tests in `tests/test_bench_memory_*.py`. It is offline tooling. It never
runs inside the app, adds no switch, no setting and no secret, and changes no
product module.

```
scripts/bench_memory/
  __main__.py      run | report | download
  datasets/        locomo.py, longmemeval.py — loaders, pinned URLs + SHA-256
  tiers.yaml       fixed slices: item ids, seeds
  arms/            base.py (Arm protocol), baseline.py (A0, A1, A2), notes.py (B1, B2)
  agnes.py         provisioning, relayed replay, in-process notebook render, E2E ask (wraps ChatSurface)
  answer.py        the pinned answerer prompt
  judges/          locomo_f1.py, locomo_j.py, lme_official.py, sensitivity.py — prompts verbatim, with source SHA
  cost.py          captures `llm generation` log records; reads instance-side cost from the ledger
  records.py       per-question JSONL
  report.py        bench.json + bench.md
```

**Arm protocol.**
- `ingest(item) -> IngestResult` returns calls, seconds, notes written and
  refusals.
- `context(item, question) -> Context` returns text, token count and
  diagnostics.

The runner owns answering and judging, so no arm can change either.

**Phases** are `ingest`, `answer` and `judge`. Each can run alone and resumes
from the per-question records. `--rejudge` re-scores without re-answering.

**Data** is downloaded by `python -m scripts.bench_memory download` into
`.bench-data/` (gitignored). Each file is checked against a pinned SHA-256:
- `locomo10.json` (2,805,274 bytes)
- `longmemeval_oracle.json`
- `longmemeval_s_cleaned.json` (277 MB)

Run outputs go to `.bench-runs/<run_id>/` (gitignored). Neither directory is
in `.gitignore` today, so the harness PR adds both entries before anything
downloads or writes there.

**Cost.** Two sources:
- *Harness-side calls* (answerer, judges) go through `connectors/llm`.
  `trace_generation` emits an `llm generation` log record carrying the four
  token kinds and a `cost_usd` priced by `src/llm_pricing.py`. `cost.py`
  attaches a logging handler and sums those records per phase and arm, tagged
  by `llm_context(workload="memory_benchmark", purpose=…)`. This needs no
  database.
- *Instance-side calls* (B1/B2 ingest turns, end-to-end answers) are priced at
  write time into the instance's `llm_calls` ledger and read back with
  `GET /api/admin/telemetry/llm-cost`. A per-user total cannot separate phases,
  because ingest and end-to-end answering share each notebook's user. So the
  harness snapshots the ledger totals immediately before and after each relayed
  turn and each end-to-end question, and records the difference against that
  phase. That holds only while the benchmark is the instance's sole caller, and
  the bench instance is dedicated for that reason.

## 6. Publication rigour

### 6.1 Matching

The same answerer, the same answerer prompt and the same judges are used for
every arm in a run. The run manifest records:
- model ids (never a tier alias)
- prompt SHAs
- dataset SHA-256s
- Agnes commit
- the instance's memory settings
- engine model

### 6.2 What is reported

- Overall and per category (LoCoMo) or per question type (LongMemEval) for
  every arm, with A0 and A1 always in the table.
- 95% bootstrap confidence intervals that resample conversations (LoCoMo
  conversations, LongMemEval items), because questions about one conversation
  share its notebook and are not independent. A tier with a single
  conversation falls back to resampling questions.
- Context tokens per answer, and cost per correct answer.
- Per-question outputs are kept: response, context diagnostics, judge
  reasoning, verdict.
- LoCoMo categories are named by the official code's numbering: 1 multi-hop,
  2 temporal, 3 open-domain, 4 single-hop, 5 adversarial. The paper's ordering
  differs (locomo issues #3, #5, #6), and the report says which mapping it uses.

### 6.3 The LoCoMo disputes, and the position this design takes

| Dispute | Position |
|---|---|
| Category 5 excluded | The headline uses categories 1–4 (1,540 questions) for comparability. Category 5 (446 questions; their `answer` key is absent, `adversarial_answer` instead) is reported as its own abstention score and never folded into the headline. |
| Judge leniency | The headline is the official token F1 plus the J judge. A strict column (LongMemEval's "contains the correct answer" prompt) is reported beside it, so the gap is visible, and both judges are hand-audited on about 50 verdicts before a paid run (§4.4). The Mem0-harness judge is reported only as a sensitivity row. The locomo-audit found a gpt-4o-mini judge accepting 62.8% of deliberately wrong "vague but topical" answers. |
| Top-k inflation | No best-of-cutoffs. A2 is fixed at k = 10, with 5 and 20 shown as sensitivity. Context tokens appear in every row. |
| Answer-key errors | locomo-audit counts 99 of 1,540 gold answers as wrong (a ceiling near 93.6%; one example verified while writing this). The headline uses the dataset as published. A sensitivity row excludes the audited items once that list is pinned by SHA. |
| Speaker roles and timestamps (Zep's critique of Mem0's run) | Speaker names stay in the text. The session date is in the relay message. The harness never puts both speakers in one role without naming them. |
| Single run | Ingest runs once per item. The publication tier repeats the answer and judge phases 3 times and reports the spread. The variance from ingest (what the agent chose to remember) is measured on the regression slice by re-running B1 ingest 3 times. |

### 6.4 Diagnostics that explain a score

These diagnostics are not headline numbers:
- **B1 write recall.** For each question, does any note contain the evidence
  fact? This is judged against the dataset's evidence turns (LoCoMo `evidence`
  dia_ids, LongMemEval `has_answer`). It separates "never written" from
  "written but not used".
- **Budget shadowing.** How often the evidence-bearing note was dropped by the
  24,000-character budget.
- **Dates in notes.** The share of notes that carry an absolute date, set
  against temporal-category accuracy.
- **A2 evidence recall at k.** This is the official LoCoMo recall metric.

### 6.5 What the public benchmarks do not measure for a company brain

Both datasets are single-user dialogues about personal life. Neither touches:
- **Multi-user knowledge.** One person teaches a fact and another asks.
- **Organisational knowledge.** Definitions, metric rules, table caveats; facts
  about the business rather than the person.
- **Review.** Whether a human-approved item, and only that, reaches the agent.
- **Contradiction resolution across people and time.** LongMemEval's
  knowledge-update covers one user changing their own fact.
- **Access control.** A fact taught in one group must not reach a member of
  another group.
- **Attribution and staleness.** Which item was used, and whether it is still
  true.

These are exactly what the corporate memory rebuild exists for. Section 8
proposes how to measure them.

## 7. Tiers, cost and wall time

All estimates are planning numbers. The spike's first job is to measure the
one that dominates them: **the cost and duration of one relayed ingest turn.**

Assumptions behind the estimates:
- A relay turn costs $0.10–0.40 and takes about 45 s. This is a kai-agent turn
  with workspace prompt, tool definitions and a few `remember` calls, mostly
  served from prompt cache.
- Answerer: Sonnet-class at $3 / $15 per M tokens.
- Judge: gpt-4o at $2.50 / $10 per M tokens.
- A1 costs are given without prompt caching (the full-context prefix is
  different for each item).

| Tier | Slice | B1 ingest turns | Estimated cost | Estimated wall time | Use |
|---|---|---|---|---|---|
| **regression** | LoCoMo `conv-26` (19 sessions, 17.1k tokens, 152 Q, all four categories) + LongMemEval **oracle**, stratified 30 (5 per type, fixed seed, includes `_abs`) + B1 E2E on a fixed 50-question subset | ~19 + ~90 | $30–90 | ~1.5 h (LoCoMo ingest is sequential, ~15 min) | every memory milestone; before/after any change to Memory Notes |
| **pre-publication** | LoCoMo all 10 (1,540 + 446 Q) + LongMemEval **_S** stratified 30 | ~272 + ~1,440 | $200–650 | 3–6 h at 8 concurrent notebooks | before committing to the publication run |
| **publication** | LoCoMo all 10 + LongMemEval _S all 500; answer and judge ×3 | ~272 + ~24,000 | $3k–10k (B1 _S ingest $2.4k–9.6k; A1 _S ~$180 per pass) | 1–2 days at 16 concurrent notebooks | public numbers |

**Why the regression tier uses LongMemEval oracle.** Oracle includes only the
evidence sessions (1–6 per question, about 6.5k tokens). It tests whether
facts are written and read correctly, not whether they survive a 48-session
haystack. That is the right test for "did this change break memory", and it is
about 16 times cheaper than _S. Distraction and budget shadowing are measured
at the pre-publication tier.

**What a regression result can show.** A regression result is "better/worse"
only when a paired bootstrap interval over the same questions excludes zero.
At about 180 questions, the regression tier detects differences of roughly 7
points or more. Smaller differences are reported as "no detectable change",
never as a win.

## 8. How this feeds the rebuild without duplicating it

**Rebuild memory checks (§5.4) and this benchmark are different instruments.**
A memory check:
- runs on-instance, one proposal at a time;
- uses a question drafted from that proposal;
- compares with and without a candidate overlay.

This benchmark:
- runs offline, over a whole fixed corpus;
- compares systems, not proposals.

Neither replaces the other, and this design adds nothing to the check runner.

**The company-brain benchmark (CBB)** is the complement to the public benchmarks: multi-user, organisational,
reviewed, contradicted and access-controlled memory. It has its own design,
`docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md`, which replaces the sketch that stood here.

**Where the rebuild spec takes this up.** The three amendments proposed on
#3273 were adopted (rebuild spec at `4fb32d5579`):
- **§8.4:** `scripts/bench_memory/` plus the CBB is the offline memory
  benchmark, scored on the answer, so facts delivered by annotations count.
- **§10 criterion 12:** no regression on the CBB regression slice against the
  previous M3 run, and a leak rate of 0. The slice includes the four
  annotation failure modes the CBB design defines.
- **§10 criterion 2:** the labelled corpus uses the pilot scoring rubric.
- **§8.3:** personal routing to `/me/memories` is measured as arm B2 against
  B1 on the regression tier.
- **§5.10:** annotations follow their dataset's grants on every read path,
  which is what the CBB leak rate tests.

## 9. The spike

**Gated on approval of the arm choice above.**

**Question.** Can the harness produce a first LoCoMo number for B1 and A1 on
`conv-26`, and what does one relayed ingest turn cost?

**Steps:**
1. **Verify the two unknowns in the B1 path:**
   - does a one-shot `/responses` session of a default agent receive
     `agnes_memory.md`, and
   - does the `remember` tool accept that session's token?
   If either is false, the spike reports it and stops. That is a product
   finding, not a harness bug.
2. **Run against a local instance:**
   - Postgres app state, `chat_user_memory` on, kai-agent engine.
   - One bench user with `memory_write_mode=auto`.
   - Writes-per-hour cap raised.
3. **Relay conv-26's 19 sessions in order.** Record each turn's cost from the
   ledger, its duration, and the notes written.
4. **Answer and judge the 152 category 1–4 questions** for B1 (fixed answerer
   over the notebook rendered in-process, as in §4.2) and A1 (full context). Use
   token F1 and the J judge.
5. **Report:**
   - per-category scores for both arms
   - notebook size and shadowed notes
   - cost per phase
   - wall time
   - everything that broke

The spike code is throwaway unless the plan that follows this spec adopts it.
It lives on its own branch and is not merged.

## 10. Open questions

1. **LoCoMo licence.** It is CC BY-NC 4.0. Whether a commercial vendor may run
   it internally and publish numbers on it is a legal question. Mem0, Zep and
   Letta have all published, but that is not permission. Running it internally
   for engineering measurement and publishing numbers are two separate
   decisions. Either way, per-question outputs that quote LoCoMo text are not
   published. LongMemEval is MIT and has no such issue.
2. **The `gpt-4o-2024-08-06` snapshot** must still be served for the official
   judge configuration. If it is not, the Claude-judge substitution in §4.4
   applies and is disclosed.
3. **Publication budget.** B1 ingest on LongMemEval_S dominates every other
   cost by an order of magnitude. The pre-publication tier's measured per-turn
   cost decides whether the publication run covers all 500 questions or a
   disclosed stratified subset.
4. **Session tokens for the owner memory routes.** `GET`, `PATCH` and `DELETE`
   on `/api/v1/agents/{id}/memories` refuse PATs. The harness needs no writes
   there; it renders the notebook in-process (§4.2) against the instance's
   Postgres. Diagnostics that list archived notes read the same repository
   in-process, so no session token is needed.

## 11. Out of scope

- BEAM (CC BY-SA 4.0; 100 conversations up to 10M tokens; supported by Mem0's
  harness) is a possible later addition once B1 is stable. It stresses scale
  far beyond the 24,000-character notebook.
- LongMemEval_M.
- Any change to Memory Notes, the rebuild or the fact graph. Findings from a
  run are filed against those owners, not fixed here.
