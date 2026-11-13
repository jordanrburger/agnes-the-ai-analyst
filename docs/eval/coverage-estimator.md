# Coverage estimator: graph coverage with confidence intervals

`python -m scripts.eval.coverage` states a fact graph's coverage as rates with 95% intervals, from a labelled sample of
documents, on a corpus that has no full truth. Test B, the synthetic wide company, has full truth, so the estimator is
validated there first. The design and its evidence are in TEAG-1872 (card 1 of the coverage plan, TEAG-1871).

Every command except `label --submit` is free and makes no model call.

## What it estimates

Every rate is computed for a reader: an admin, who reads every document, or a real non-admin user, who reads the
documents their groups can read. A label inherits the readers of its document, and the graph is cut to the claims the
reader can read.

| Rate | Definition | Unit |
|---|---|---|
| Fact, attribute and edge recall | Stated facts the graph holds in the same document ÷ stated facts | (document, fact) statement |
| Entity recall (mention) | (document, entity) pairs where the document's extraction names the entity ÷ pairs stated | mention |
| Entity exists for the reader | Mentions whose entity the reader can find anywhere in the graph ÷ mentions | mention |
| Split rate (B-cubed) | 1 − mean, over graph mentions, of the share of that entity's mentions sitting on the mention's node | graph mention |
| False-merge rate (B-cubed) | Share of judged mention pairs, drawn from graph nodes, that are two different entities | pair check |

A fact stated in two documents counts twice. On Test B that statement recall is 0.2–0.4 points below the fact recall card
1 reported (attributes 0.941 against 0.944, edges 0.932 against 0.936), because a labelled sample can only see statements.

## How

1. **Draw a design.** Documents are stratified by kind. A document with a table part or at least `--take-all-rows` table
   rows (default 10) goes into a take-all stratum that is labelled in full: clustered failures, such as a long table whose
   parts came back empty, sit there, and a sample of a few hundred documents usually misses them. The rest are sampled
   in proportion, at least two per stratum.

   ```bash
   .venv/bin/python -m scripts.eval.coverage design --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --total 400 --seed 1 --out <results>/plan445.json
   ```

2. **Write the labelling requests and read their cost.** The labeller must differ from the extractor in model and prompt,
   so a labeller that is the build's extraction model is refused. Long tables are split into parts of 120 rows, each with
   the title and the table header, and the parts' labels are merged on collection. The command prints the expected cost
   and the worst case, where every request uses its full `max_tokens`.

   ```bash
   .venv/bin/python -m scripts.eval.coverage label --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design <results>/plan445.json --model claude-opus-5-5 --batch --out <results>/label-opus
   ```

   `--submit` sends the requests as one Message Batch. It needs `--batch`, `--max-usd` and `--api-key-env`, and refuses
   when the worst case is over the cap, so the cap holds however long the replies are. `label-collect --out <dir>` fetches
   the results once the batch has ended. A document is reported and left out when a reply did not parse, stopped at
   `max_tokens`, or labels fewer than half the table rows its part holds (rows the labeller lists as skipped drafts count
   as accounted for). `estimate` then refuses the design until it is labelled; `label --retry-unusable <dir>` (repeatable)
   sends only the documents no run has labelled yet, and `estimate --drop-unlabelled` leaves them out of the population,
   saying which.

3. **Estimate.** The combined ratio estimator weights each stratum by N_h/n_h. The interval is Korn–Graubard: a
   Clopper–Pearson interval at the effective n, n_eff = R̂(1−R̂)/SE², from the linearised standard error. A Wilson
   interval at the same n under-covered rates near 1 (0.83–0.93 for "entity exists", whose truth is 0.9999).

   ```bash
   .venv/bin/python -m scripts.eval.coverage estimate --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design <results>/plan445.json --labels <results>/label-opus
   ```

   With labels, the estimate reports fact recall two ways, and only one of them is coverage:
   - **`fact_coverage`** counts every fact the labeller stated, including those it listed as unrepresentable, which
     the graph cannot hold and so always misses. This is the number to quote as coverage.
   - **`fact_within_ontology`** counts only facts the ontology can hold. It answers how well extraction fills the
     ontology, not how much of what the documents say is in the graph, and it is never lower than `fact_coverage`.
   - `attr` and `edge` are within the ontology too, and `ontology_gap` is the share of stated facts the ontology cannot
     hold.

   Entities are reported two ways too:
   - **`entity_recall`** counts the entities a document states something about, and how many the graph holds for that
     document. This is the entity figure to quote, and its ground truth is the same as the facts'.
   - **`passing_mention_coverage`** is a diagnostic, not recall. It counts entities the labeller names with nothing
     stated about them, and how many the graph holds anyway. It keeps passing mentions visible, but out of a recall
     figure whose truth has no facts for them. Whether the graph should hold such mentions is a product question.

   With `--truth-scope`, only label statements and unrepresentable entries that name a truth fact count, so the
   estimate can be checked against truth on the same sample.

   Without `--labels` the estimate uses Test B's truth for the sampled documents and reports `fact_coverage`, since
   truth lists facts whether or not the ontology can hold them. `--readers admin,<email>` picks the
   readers; the default is admin plus one real user per group pattern of the company. Entities that the labels name
   in different ways are unified when they share a type and a name form, so a mention is not lost as ambiguous. A graph
   type that the stated facts never use is matched to the stated type its ids name: when at least 10 of its ids, and 80%
   of its matches, point to one type. On Test B that maps the build's `person` to truth's `staff`; without it every
   person counts as missed.

4. **Correct for the labeller (two phase).** A second, independent labeller (a person, or a model of another family with
   another prompt) labels a random share of the sampled documents. `estimate --second-labels <dir>` measures the first
   labeller's capture rate separately on facts the graph holds and facts it misses, reweights, and bootstraps documents
   within strata for the interval. Agreement between the labellers is reported but is not the error term: it stays near
   0.95 whether or not the first labeller misses what the extractor misses.

   On a real corpus the second labeller is a person checking about 10% of the sampled documents. Test B measured the
   model labeller against truth instead (recall 0.980, every miss an ontology gap), and on a real corpus that
   measurement comes from the human check. The person also checks a sample of the labeller's unrepresentable entries:
   is each one a fact the document states, and is it really one the ontology cannot hold?

   **The unrepresentable list is the ontology-gap detector.** No separate gap test runs. On Test B it named all 57 facts
   the ontology cannot hold. Its precision depends on the prompt: with the current prompt, 58 entries over 138
   documents were all real gaps; with the first prompt, 826 entries over 300 documents were mostly the generator's
   filler sentences. So every document in an estimate must be labelled with the current prompt, and the human check
   above is what keeps the list honest on a real corpus.

5. **Bound false merges.** `merge-checks` draws mention pairs from graph nodes (a random mention, then a random mention of
   the same node) into a file a person or judge fills in. `merge-bound` gives the rate and its one-sided 95%
   Clopper–Pearson upper bound: 600 checks with none different bound the rate at 0.50%, and 1,500 at 0.20%.

6. **Check a non-admin through the product.** `readers-live` searches the loaded graph as each reader with their own
   token (`POST /api/graph/search`) and compares the entities found with the offline expectation from document ACLs. A
   difference is an ACL effect to explain before a non-admin number is quoted. It needs a stack with the build loaded
   (`run_eval load-build`) and writes no state of its own. It tries every name truth gives an entity, because search is
   literal ("Aluminium Alloy (210D)" finds nothing where "Aluminium Alloy 210D" finds the entity), and it searches with
   the graph's own type (`person` for truth's `staff`).

   **Run on Test B (13 Nov 2026)** against the Test B session's plain stage1r stack, search only. The stack has no
   reconcile, so 865 entities are split, and any split node counts as found.

   | Reader | Entities in sampled documents they can read | Found live | Found offline |
   |---|---|---|---|
   | admin | 1,750 | 1,750 | 1,750 |
   | Ada (Everyone + Support) | 1,575 | 1,575 | 1,575 |
   | Cleo (Everyone + Ops) | 1,613 | 1,613 | 1,613 |
   | Devika (Everyone + Sales) | 1,568 | 1,568 | 1,568 |
   | Ken (Everyone + Sales + Support) | 1,601 | 1,601 | 1,601 |
   | Lena (Everyone + Finance + Ops) | 1,698 | 1,698 | 1,698 |
   | Maya (Everyone + Finance) | 1,630 | 1,630 | 1,630 |

   - The product shows each reader every entity the document ACLs say they should see, so the offline per-reader
     estimates hold through the product.
   - One split shows the ACL at work: a supplier's "Ltd" node comes only from Finance contracts, and Ada, who cannot read
     them, finds the supplier through its other split nodes instead.
   - The check asks only for entities from documents the reader can read. So it tests that nothing is wrongly hidden,
     not that nothing leaks; leak testing belongs to the ACL harness.

## Validation on Test B

`validate` draws each design 1,000 times from Test B's truth, with stage1r as the graph, and reports bias, the mean
half-width and how often the 95% interval holds the true value, for the admin and for six real users.

```bash
.venv/bin/python -m scripts.eval.coverage validate --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --out <results>/validation
```

Results with seed 7, with the `person` → `staff` alias and the Korn–Graubard interval (`validation.md` holds every
cell). Truth on stage1r for the admin: fact 0.938, attribute 0.941, edge 0.933, entity mention 0.987, entity exists
0.9999, split 0.299. Each range runs over the admin and the six readers; bias is in points.

| Design | Docs | Largest bias | Coverage, fact / attribute / edge | Coverage, entity mention / exists | Coverage, split |
|---|---:|---:|---|---|---|
| proportional 400, no take-all | 401 | 0.99 | 0.93–0.95 / **0.39–0.96** / 0.95–0.96 | **0.63–0.73** / 1.00 | **0.59–0.70** |
| proportional 200 + take-all rule | 244 | 0.12 | 0.94–0.97 / 0.85–1.00 / 0.95–0.98 | **0.80–0.87** / 1.00 | 0.94–0.96 |
| proportional 400 + take-all rule | 445 | 0.07 | 0.95–0.96 / 0.96–1.00 / 0.95–0.97 | 0.88–0.94 / 0.99–1.00 | 0.96–0.99 |
| proportional 800 + take-all rule | 844 | 0.04 | 0.94–0.96 / 0.99–1.00 / 0.95–0.97 | 0.93–0.98 / 1.00 | 0.99–1.00 |
| proportional 400 + every price list (card 1) | 497 | 0.10 | 0.94–0.96 / 0.97–1.00 / 0.95–0.97 | 0.87–0.95 / 0.99–1.00 | 0.96–0.98 |

- The estimator is unbiased in every cell, with or without the take-all stratum. Without it, intervals under-cover:
  the misses cluster in a few long price lists that a sample usually skips. For the four readers outside Ops, attribute
  recall's interval holds the truth only 39–55% of the time at 400 documents: their attribute recall is about 98.5%,
  and most of the attribute misses they can see sit in those lists.
- The content rule (table parts, or 10 or more table rows) takes 45 documents whole and does as well as taking all 97
  price lists, which needs knowing the document kind in advance.
- Entity mention recall (0.987) under-covers at 445 documents (0.88–0.94). Its sampled misses are rare and spread out (61
  in 35 of 226 meeting notes, 32 in 27 of 650 project briefs), so a few hundred documents give an unstable variance;
  844 documents give 0.93–0.98.
- At 445 documents the half-widths are 1.2–1.8 points for fact recall, 0.4–0.9 for attributes, 2.8–4.1 for edges,
  0.5–0.6 for entity mention, 0.1 for entity existence and 1.3 for the split rate.

**Two-phase correction** (fact recall, 445 documents, B labels 25% of them and misses 5% of facts; 200 draws, 300 bootstrap
replicates):

| A misses, of facts the extractor found / missed | A alone: bias, coverage | Corrected: bias, sd, coverage | A–B agreement |
|---|---|---|---:|
| 3% / 3% | −0.02, 0.96 | 0.00, 0.60, 0.98 | 0.96 |
| 3% / 15% | +0.77, **0.69** | −0.01, 0.75, 0.96 | 0.96 |
| 3% / 30% | +1.66, **0.18** | −0.08, 0.86, 0.96 | 0.95 |

**False merges** (synthetic merges of random same-type nodes on the stage1r graph, which has none of its own; 1,000 draws):
the pair-check estimate is unbiased within 0.02 points at true rates of 0–3.0%, and the one-sided 95% bound holds in
95–100% of draws. An earlier run had one cell at 93%, noise at a rate where the exact coverage is 0.950.

## The paid labeller-error test (run 12 Nov 2026)

The estimator assumes the labeller finds what the document states, and above all that it does not miss what the
extractor misses. Test B measures that directly against truth. Jordan approved one arm: Opus 5.5 in batch over the
445-document design, cap $25. The extractor is Haiku 5.5, so the labeller differs from it in model and prompt.

**Spend: $22.42.** $20.13 under the first $25 cap, then $2.29 under a separate $5 cap for the re-label.
- The first submission was refused request by request (Opus 5.5 takes adaptive thinking, not a fixed budget) and cost
  nothing.
- The main batch (463 requests, `--effort low`) cost $11.27.
- Two retries of unusable documents cost $1.08 (12 documents, `--min-max-tokens 16000`) and $7.78 (9 documents,
  `--effort medium --part-rows 60`).
- The re-label of 138 supply-contract, contract-amendment, meeting-notes and store-review documents with the fixed
  prompts (relationship attributes, unrepresentable facts about named entities only) cost $2.29 against $4.25 expected.
- The optional Sonnet arm was not run.

**The labeller, over the 438 documents it labelled (2,896 truth facts), after the re-label:**
- Recall is **0.980**. It found every fact of 24 of the 26 fact types, including all 233 `yearly_cost` facts (138
  before the re-label).
- The only misses are `rating` and `sales`: 57 store-review and meeting-notes facts the ontology has no slot for.
- **The labeller names every one of them as unrepresentable.** Each of the 57 has an unrepresentable entry carrying
  its value and its store's name. In those documents its gap list holds 58 entries, and the 58th is a real gap too (no
  relation from a store to its review). So on Test B the labeller detects ontology gaps; it does not stay silent.
- The gap list is clean only with the current prompt. The 138 re-labelled documents hold 58 entries, all real gaps. The
  other 300, labelled with the first prompt, hold 826, almost all of them the generator's filler sentences ("two
  people will shadow the Sourcing team next month").
- It missed **none** of the facts the extractor found, and 35.6% of those the extractor missed. Those it missed are
  exactly the 57 ontology-gap facts; outside them it found all 103 facts the extractor missed. So the two-phase
  correction has nothing to correct here except the ontology gap, which the gap rate reports separately.
- Precision against truth is 0.49, because the labeller also states 3,196 true statements truth does not list: document
  date, owner and status, material variant, SKU, fiscal year and others.
- The first prompt said a fact is a relationship or a value, never both, so the labeller hung each cost on the
  `supplies` relationship only in its quote. The fixed prompt gives relationship attributes in `attributes`, and the
  collector's duplicate check then had to key on them too: until it did, a supply contract's three yearly rows
  collapsed into one and recall read 0.921. Re-collecting the batch was free.

**Long tables defeat the model labeller.** Seven price lists of 108–642 rows were never labelled.
- At low effort, whole 120-row parts came back with the document header and none of the table. Each cost about $0.013
  and ended normally, so only the row census caught them.
- At medium effort, every 60-row part spent its 16,000 tokens and was cut off.
- These are the take-all documents. For table-stated facts there, the deterministic table parser from card 1 is the
  census to use, not a model.

**The estimate from the labels, after the matching audit and the re-label** (`--drop-unlabelled`, 438 documents):

| Fact recall, same 438-document sample | Truth's own estimate | From the labels (`--truth-scope`) |
|---|---|---|
| Admin | 0.9453 [0.9340, 0.9552] | **0.9454 [0.9343, 0.9551]** |
| Ada | 0.9616 [0.9431, 0.9754] | 0.9617 [0.9435, 0.9753] |
| Cleo | 0.9231 [0.9066, 0.9376] | 0.9232 [0.9069, 0.9375] |
| Devika | 0.9602 [0.9411, 0.9745] | 0.9603 [0.9415, 0.9744] |
| Ken | 0.9633 [0.9460, 0.9763] | 0.9634 [0.9463, 0.9762] |
| Lena | 0.9398 [0.9270, 0.9509] | 0.9398 [0.9273, 0.9508] |
| Maya | 0.9686 [0.9532, 0.9800] | 0.9686 [0.9535, 0.9799] |

The label column is `fact_coverage`. For every reader it agrees with truth to within 0.01 points.
- **Within the ontology the admin reads 0.974.** The 2.9 points between that and coverage are the 57 rating and sales
  facts, which the graph cannot hold. Quoting 0.974 as coverage would overstate it.
- **How the last gap closed.** With unrepresentable entries counted as misses, the labels first read 0.952 against
  0.945. Breaking that down by document kind put all of it in supply contracts: 457 label statements against truth's
  284 facts, all found. Each yearly row repeats the contract's one `supplies` relationship, so one fact counted three
  times and weighted a fully covered stratum too heavily. The estimand counts each (document, fact) pair once, so the
  labels now do too. What is left is four statements: two project-brief facts the matcher calls found and truth calls
  missed, and two spec-sheet statements truth does not list. These are the matching audit's disagreements.
- These values are for the sample drawn. Truth over the whole Test B population is 0.934 for the admin; this draw runs
  1.1 points above it, inside its interval, and the label estimate inherits the same draw.
- **Over every label statement**, `fact_within_ontology` reads 0.757 and `fact_coverage` 0.646 for the admin. The graph
  really lacks most of the statements truth does not list: it has document metadata for only about 37% of documents, no
  category edges for price-list products, and a material's variant only inside its name. `fact_coverage` there is
  depressed further by the first prompt's filler entries on 300 documents. On a real corpus every document needs the
  current prompt before that number means anything.
- **`entity_recall`** reads 0.940 for the admin over every label statement and **0.994 [0.991, 0.997]** within
  truth's scope.
- **`passing_mention_coverage`** reads 0.052 for the admin: 1,198 entities named with nothing stated, of which the
  graph holds 60. 1,160 of them are teams. The generator writes a random team into each document's `Owner:` line
  and into filler sentences ("Two people will shadow the Merchandising team next month"), and truth records neither.
  - The graph keeps the owner as the document's `owner_team` attribute, since the extractor never emits document
    nodes.
  - It keeps teams named only in filler 9 times in 729.
  - Where a fact exists it keeps them: 180 of 181 team nodes in staff profiles carry a `member_of_team` edge.
  - The label prompt now asks for the owner as the document's `owner_team` attribute, not as a team entity. The
    existing labels were not rerun: their owner-only mentions are factless, so they fall into this diagnostic
    anyway.
- `--truth-scope` judges each statement on its own. It first kept a whole label fact when any part matched truth, which
  carried a matched cost's `supplies` edge and `fiscal_year` into scope.

**Matching audit.**
- **Inside truth's scope:** the matcher's verdict agrees with truth on 2,752 of 2,757 statements.
- **Fixed on the way:**
  - "Last, First" names;
  - word order (a label entity is linked to a same-document, same-type graph id with the same words);
  - attributes on a relationship separated by commas;
  - fiscal years written FY23, FY2023, fiscal 2023 or a bare year;
  - `name` and `title` treated as aliases rather than facts;
  - relationship direction (a label relationship matches an edge either way, as truth's facts do).
- **Outside truth's scope:** 221 statements were hand-checked across 15 types, 10 the matcher matched and 10 it did not
  per type. The verdict is right on 220. Precision is 1.0 on every type, and the one miss (a bare "2024" against "FY24")
  is fixed.
- The audit script and sample are in `~/agnes-reports/test-b/coverage/audit/`.

Commands, as run:

```bash
.venv/bin/python -m scripts.eval.coverage label --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design ~/agnes-reports/test-b/coverage/plan445.json --model claude-opus-5-5 --batch --max-usd 25 --submit --api-key-env ANTHROPIC_API_KEY --out ~/agnes-reports/test-b/coverage/label-opus
```

```bash
.venv/bin/python -m scripts.eval.coverage label-collect --out ~/agnes-reports/test-b/coverage/label-opus
```

```bash
.venv/bin/python -m scripts.eval.coverage label --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design ~/agnes-reports/test-b/coverage/plan445.json --model claude-opus-5-5 --batch --documents ~/agnes-reports/test-b/coverage/relabel-docs.txt --max-usd 5 --submit --api-key-env ANTHROPIC_API_KEY --out ~/agnes-reports/test-b/coverage/label-opus-relabel
```

```bash
.venv/bin/python -m scripts.eval.coverage label-score --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --labels ~/agnes-reports/test-b/coverage/label-opus --labels ~/agnes-reports/test-b/coverage/label-opus-retry --labels ~/agnes-reports/test-b/coverage/label-opus-retry2 --labels ~/agnes-reports/test-b/coverage/label-opus-relabel
```

```bash
.venv/bin/python -m scripts.eval.coverage estimate --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design ~/agnes-reports/test-b/coverage/plan445.json --labels ~/agnes-reports/test-b/coverage/label-opus --labels ~/agnes-reports/test-b/coverage/label-opus-retry --labels ~/agnes-reports/test-b/coverage/label-opus-retry2 --labels ~/agnes-reports/test-b/coverage/label-opus-relabel --drop-unlabelled
```

A later `--labels` directory overrides an earlier one for the documents it holds.

Before spending, the label path was checked with perfect labels built from truth for the same 445 documents: every rate
estimated from them equals the truth-based estimate, and `label-score` gives labeller recall and precision 1.0 over 5,542
facts.
