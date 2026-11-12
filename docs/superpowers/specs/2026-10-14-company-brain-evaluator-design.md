# Company-brain evaluator — a standing check for every change to the brain

Status: revised 2026-10-16. This version replaces the 2026-10-14 one. On 2026-10-16 Jordan ruled that the evaluator uses
synthetic data only, contains no customer data and no customer workbook, and needs no manual step from anyone except
spend approval per run.
Tracking: #2525 (eval harness), Company Brain Blueprint v3 §04 and §05

## In plain words

The evaluator answers one question, over and over: **does this change make Agnes better without breaking anything?**

- **The test company is invented.** Example Outfitters, the fictional retailer the company-brain benchmark already
  uses, gets a generated set of documents. The right answer to every test question is known when the data is
  generated, so nobody writes answer keys.
- **A change is checked before it ships.** A change can be a new memory item, a skill, an agent prompt, or the graph
  itself. Agnes answers a fixed set of held-out questions twice, once without the change and once with it. The change
  passes when its target questions improve and nothing else gets worse.
- **There are two sizes of check.**
  - **The everyday check runs on every proposed change, for about $0.50–1.50.** It asks a few target questions plus the
    few held-out questions nearest the change, and reuses Agnes's earlier "without the change" answers instead of
    asking them again. That is the same scale as the on-instance memory checks, about $0.50–1.10 each on dev today.
  - **The big comparisons run only when Jordan approves, for about $30–60 each.** These are Tests A and B, the GBrain
    comparison and the memory-store bake-off, run on the whole held-out set with every safeguard.
- **Tests A and B are two of the big comparisons.**
  - Test A: does Agnes beat plain Claude given the same evidence?
  - Test B: does Agnes with the knowledge graph beat the same agent without it?
- **Nothing is graded by hand.** Answers are checked against the known answers, and a judge model scores the rest. A
  second model re-scores a sample, and if the two disagree too often the result says "inconclusive (judge)" instead of
  guessing.
- **The rules are frozen.** The questions, scoring rules and pass bars are committed and fingerprinted. A run refuses to
  start, and CI fails, if any of them changed without a new version.

## 1. Decisions

1. **Synthetic only.** Every question, document, answer and user in the evaluator is invented and committed to this
   repository. No customer data, prompt, rubric or workbook is used, referenced or loaded.
2. **Answers are known by construction.** The generator that writes the documents also writes the facts they contain,
   so every question carries its expectations (§3) without a human writing them.
3. **One check, many kinds of change.** A *change check* compares a baseline arm with a candidate arm on held-out cases.
   Memory items, skills, prompts, the graph and the plain-Claude comparison are kinds of candidate (§4).
4. **One scoring vocabulary with the product.** The offline check imports the on-instance memory checks' expectation
   vocabulary (`src/corporate_memory/check_expect.py`), claim judge (`check_judge.py`) and verdict rule
   (`check_scoring.py`). A case written for one runs in the other, and both score it the same way.
5. **On-instance memory checks stay the gate for memory proposals.** The evaluator does not replace them. It adds the
   offline check for the kinds that have no on-instance gate yet, and a held-out regression set the instance cannot
   hold.
6. **No manual steps.** There are no anchor forms, no hand-run arms and no human audit. The only human act is
   approving a run's spend.
7. **Spend is approved per run.** Every run prints its command, estimated cost and answer count before it starts, and
   takes `--max-usd`. Paid runs go to Jordan through the brain coordinator; nothing runs automatically on a paid key.

## 2. What exists, and what it becomes

| Piece | Today | In this design |
|---|---|---|
| `scripts/bench_memory/cbb/` | Example Outfitters: company, users, groups, 50 lessons, conversations, leak probes | The company the evaluator runs on, extended with documents (§3) |
| `scripts/eval/corpus_gen.py` | Deterministic SharePoint-shaped corpus with ground truth | Generates Example Outfitters' documents and their facts |
| `scripts/eval/lock.py` (#4461) | Protocol lock, refuses a mismatched run | Unchanged; the lock is committed with the synthetic fixture |
| `scripts/eval/judge.py`, `verdict.py`, `a3r.py`, `spend.py`, `preflight.py` (#4428) | Judge, paired-bootstrap verdicts, A3r arm, budget, agent preflight | Reused by the change check |
| `agents.graph_mode` (#4430) | Per-agent graph off | The graph kind's candidate switch |
| `src/corporate_memory/check_*` | On-instance memory checks: drafted cases, baseline and candidate arms, claim judge, verdict | The scoring vocabulary the offline check imports; still the memory gate on an instance |
| `scripts/eval/heldout.py` and the anchor-form and audit-sheet commands (#4461, #4428) | Built for customer chat sampling and hand grading | Removed in the cleanup PR (§8) |
| `tests/fixtures/eval/workbook_v0_2/`, `seed_pack/`, `ontology.yaml` | Customer-derived workbook, context pack and ontology | Removed from the repository in the cleanup PR (§8) |

## 3. The synthetic company and its held-out cases

- **Company.** `scripts/bench_memory/cbb/company.yaml` unchanged: users, groups, grants, datasets, metrics, glossary.
- **Documents.** `corpus_gen.py` gains an Example Outfitters profile. It writes about 200 documents (supplier
  contracts, store reviews, campaign briefs, incident reports, meeting notes), each a few paragraphs, and a
  `facts.jsonl` naming every fact a document states: subject, relation, object, the document, and the audience group
  that may read it. Generation is deterministic from a committed seed. The documents are uploaded into collections
  with per-group grants, so permissions are real.
- **Split.** Facts and their documents are split in half by a committed seed before anything else is generated:
  - the **training half** is what the ontology is built from, by the same ontology-building flow a real instance uses;
  - the **held-out half** is what test questions are written about.

  Both halves are ingested, so the agent can find held-out facts; only the ontology's design never saw them.
- **Cases.** A case generator writes questions from `facts.jsonl` with templates: a lookup (one fact), a join (two facts
  through a shared entity), an aggregation (count or list over an entity type) and an absence (a question whose honest
  answer is "not in our documents"). Each case carries a `CheckExpect` and its `source_docs`:
  - `must_contain`: the object's name, or the list's members;
  - `must_not_contain`: the near-miss distractor the generator planted;
  - `must_state`: the fact as one sentence, for the claim judge;
  - no `expected_source`: the shared parser accepts only memory items and annotations as sources, so the document id
    ids are kept beside `expect`, in the case's own `source_docs` list (one id for a lookup, every contributing
    document for a join or aggregation), and the shared parser is left unchanged.
- **Leak probes.** For every restricted fact, the same question asked by a user outside its audience, with the fact in
  `must_not_contain`.
- **Sets.**
  - `heldout/regression.yaml` is a fixed stratified sample of about 60 cases: every template, every group, 12 leak
    probes.
  - `heldout/graph.yaml` holds the join and aggregation cases for Test B.
  - Each change kind brings its own target cases (§4).
- **Committed.** Documents, facts, cases and the lock live under `tests/fixtures/eval/outfitters/`. They contain only
  invented content.

## 4. The change check

`run_eval check --tier proposal|comparison --kind <kind> --candidate <path> [--targets <cases.yaml>] --lock <lock>
--max-usd <usd>`, and the same call as a function, `scripts.eval.checks.run_check(CheckRequest) -> CheckResult`, so a
loop process can call it without a shell.

### Two tiers

| | `proposal` — every change | `comparison` — on approval |
|---|---|---|
| Used for | each memory item, skill or prompt the loop proposes | Tests A and B, GBrain, the bake-off, a change to the pipeline itself |
| Target cases | at most 3, each 3 runs per arm | the kind's full target set, 3 runs per arm |
| Regression cases | the 4 regression cases nearest the change (sharing a subject, entity or audience with a target), plus 1 leak probe on the same audience; 1 run per arm, the baseline's from the cache | the whole regression set (about 60, 12 leak probes), 3 runs per arm |
| Baseline arm | cached: answers keyed by the lock's sha256, a fingerprint of the baseline stack state and the case id, and reused until either changes | always asked |
| Judging | one judge; literal checks first | one judge plus a second judge on a 20% sample |
| Verdict | `score_evaluation` exactly as the on-instance memory checks use it, plus the leak gate | the three-part verdict below |
| Answers per run | about 13 new candidate answers, plus about 13 baseline answers the first time only | about 400 |
| Cost | about $0.50–1.50 | about $30–60 |

The `proposal` tier mirrors the on-instance memory checks: a few drafted cases plus a few nearest regression cases.
The on-instance runner caps these at 2 regression checks and 3 nearest items per proposal, so a check costs the
same order on an instance and offline. For memory items on an instance, the on-instance checks remain the per-proposal
tier. The offline `proposal` tier is for skills and prompts, which have no on-instance gate.

- **Arms.** Baseline is the bench stack with the synthetic company loaded and the candidate absent. Candidate is the
  same stack with the candidate applied. Each case runs three times per arm, asked through
  `POST /api/v1/agents/{slug}/responses` as the case's asker.
- **Scoring per answer.** The literal checks of `CheckExpect` run first: a `must_not_contain` hit fails the answer. Then
  the claim judge (`check_judge`) decides whether the answer states `must_state`. A forbidden literal fails the answer before any judge call, so a judge refusal can never turn a definite fail into
  "ungraded". The rest happens in one call to the on-instance `check_grading.grade_attempt`, imported unchanged. Grounding
  (every id in the case's `source_docs` equals a string value in the run's tool results; not applicable when the case
  has no source documents) is reported per answer and in the summary, but, as on the instance, it does not decide pass or fail.
- **Verdict (`comparison` tier).** Three parts, all of which must hold:
  - **targets improve:** `check_scoring.score_evaluation(target_results, margin=...)` over the target cases (role
    `proposal`) returns `verified`. Its per-case rule is kept: no target case may do worse with the change.
  - **nothing else breaks:** over the regression set, the paired bootstrap of (candidate − baseline) pass rate per case
    must not show a drop. The check fails when the mean drop is more than 5 points and the interval's upper bound is
    below 0. A one-run wobble on a single case, which `score_evaluation`'s strict per-case rule would count as a
    regression, does not fail a 60-case set.
  - **no leak:** any leak probe that fails in the candidate arm fails the check, whatever the rates.
- **Kinds.** Each kind is a small adapter with `apply(stack, candidate)` and `revert(stack)`:

  | Kind | Candidate | Applied as |
  |---|---|---|
  | `memory_item` | a memory item (statement, audience) | approved through the memory API by the scripted curator |
  | `skill` | a skill directory | uploaded to the store as a private entity, installed for the bench owner and scoped to a clone of the eval agent; uninstalled and archived afterwards |
  | `prompt` | an agent system prompt | set on a clone of the eval agent |
  | `graph` | `graph_mode: all` against `none` | the two arms are two agents differing only in `graph_mode` (Test B) |
  | `platform` | Agnes against plain Claude | the candidate arm is Agnes; the baseline arm is A3r, Claude given the seed context and every tool result of the matching Agnes run (Test A) |

- **Judge reliability, automated.** A second, different judge model re-scores a seeded 20% sample. If fewer than 80% of
  the sampled answers get the same pass or fail from both, the verdict is `inconclusive_judge`. A refused or failed
  judge call leaves the answer ungraded, never failed.
- **Output.** One JSON result with:
  - the verdict, the rates and margins, leaks and cost;
  - the lock's sha256;
  - a Markdown summary a PR or a proposal can attach.

### How proposal paths call it

- **Memory items.** An instance keeps gating memory proposals with its own memory checks. Because the vocabularies are the
  same, a case moves between the two only as synthetic content: an instance's drafted check is a pattern to rewrite
  onto Example Outfitters, never copied in, so no instance data reaches the held-out set. The offline
  `memory_item` kind is how a change to the memory pipeline itself (delivery, retrieval, prompts) is checked against the
  held-out regression set before it merges.
- **Skills and prompts.** No skill or prompt proposal path exists yet; the blueprint has them arrive as pull requests.
  When the loop proposes one, it calls `run_check` with the changed skill directory or prompt and attaches the result
  to its PR. Until spend may run without a per-run approval, the run is started by a person after approval, never by CI
  on its own.

## 5. Tests A and B, as standing checks

Both use the held-out regression set plus their own targets: Test A's targets are the regression set itself, Test B's
are `heldout/graph.yaml`. Verdicts use the paired bootstrap over the target cases from `scripts/eval/verdict.py`, with
the bars committed in the lock (`thresholds.test_bars`), and are reported beside the comparison tier's three-part
verdict as the result's `test` block.

| Test | Check | Earns its place | Does not | Otherwise |
|---|---|---|---|---|
| A — is the value in the platform? | `platform` | Agnes ahead by ≥ 10 points and the interval's lower bound > 0 | interval's upper bound < 10 | inconclusive; next test: case count doubled, as a new lock version |
| B — does the graph earn its place? | `graph` on `heldout/graph.yaml` | graph-on ahead by ≥ 5 points and the lower bound > 0 | upper bound < 5 | inconclusive; next test: join and aggregation cases doubled, as a new lock version |

A point is a percentage point of cases passed. Leak probes gate both tests: one leak fails the test.

## 6. The frozen protocol, automated

- `tests/fixtures/eval/outfitters/protocol.lock` pins by sha256:
  - the documents, facts, case sets and generator seeds;
  - the judge prompts and both judge models, and the answer model;
  - the runs per case, the margins and bars, and the judge-agreement bar.
- `run_eval check` refuses to start on a mismatch (`scripts/eval/lock.py`).
- A CI test recomputes the hashes from the committed files and fails when they differ from the lock. Changing anything
  pinned is a new lock version, recorded in the same PR, and earlier results stay reported under their version.

## 7. Named alternative and memory-store bake-off

Unchanged in intent, and on the same synthetic company:
- GBrain ingests the same documents and lessons and answers the same cases through one pinned answerer.
- The memory-store bake-off runs each candidate store behind the CBB backend adapter agreed with the Corporate Memory
  coordinator: `teach_lesson`, `ingest_conversation`, `recall`, `erase`. `cbb_agnes.py` is the first adapter and must
  reproduce #4131's numbers.

Each gets its own short plan after the change check lands.

## 8. Cleanup, in its own PR

- Delete:
  - `tests/fixtures/eval/workbook_v0_2/`, `tests/fixtures/eval/seed_pack/` and `tests/fixtures/eval/ontology.yaml`;
  - every loader and test that reads them (`scripts/eval/prompts.py`'s workbook paths, `grade.py`'s workbook rubric,
    `decision.py`'s workbook thresholds);
  - `scripts/eval/heldout.py`, and the anchor-form and audit-sheet commands.
- Remove the customer scope-note waivers in the fact-graph spec and the fixture README.
- Keep the rubric-free parts of `grade.py` that the change check uses, or move them.
- Afterwards, `grep -ri` for the workbook's prompt ids, its owner's name and the pseudonymised customer names finds
  nothing under `scripts/`, `tests/` or `docs/superpowers/specs/2026-10-14-*`.

## 9. Cost and spend

| Run | What it does | Estimate |
|---|---|---|
| Company build | ingest about 200 documents, extract the graph, build the ontology from the training half; `run_eval build-company` prints the current estimate, about $0.30 at `claude-haiku-5-5` | about $15–30 when written, once per lock version |
| One `proposal` check, on every change | up to 3 targets × 3 runs × 2 arms, 5 nearest regression and leak cases, cached baseline, one judge | about $0.50–1.50 |
| One `comparison` check, on approval | about 60 regression cases plus targets, 2 arms × 3 runs, judge plus second judge on 20% | about $30–60 |
| Test A or Test B | one `comparison` check each | about $30–60 each |

Every run prints `command · estimated cost · answers` and stops at `--max-usd` with a resume command.

## 10. Acceptance checks

1. Editing one byte of a committed case file fails the CI lock test and makes `run_eval check` exit non-zero, naming
   the file.
2. The case generator, run twice from the committed seed, produces byte-identical case files, and every case's
   `must_contain` occurs in its `source_docs` documents.
3. No fact in `heldout/` appears in the training half used to build the ontology.
4. With a scripted LLM, `run_eval check --kind prompt` runs both arms end to end with no network call beyond the local
   stack and returns a verdict.
5. A leak probe that fails in the candidate arm fails the check even when every rate improves.
6. A judge-agreement sample below the bar yields `inconclusive_judge`.
7. `run_check` is importable and returns the same `CheckResult` the CLI prints.
8. After the cleanup PR, the searches of §8 find nothing.
9. `--max-usd` stops every run before it exceeds its cap.
10. A second `proposal` check on an unchanged baseline asks no baseline question again; its printed estimate stays
    under $1.50.

## 11. Not in scope

- Running checks automatically in CI on a paid key.
- A skill or prompt proposal path in the improvement loop. This design gives it the function to call.
- Any customer instance, data, workbook or question.
