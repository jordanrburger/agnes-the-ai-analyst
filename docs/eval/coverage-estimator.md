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
   the results once the batch has ended. A document whose reply did not parse, or stopped at `max_tokens`, is reported
   and left out, and `estimate` then refuses the design until it is labelled.

3. **Estimate.** The combined ratio estimator weights each stratum by N_h/n_h. The interval is the linearised standard
   error turned into a Wilson interval at the effective n, n_eff = R̂(1−R̂)/SE².

   ```bash
   .venv/bin/python -m scripts.eval.coverage estimate --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --design <results>/plan445.json --labels <results>/label-opus
   ```

   Without `--labels` the estimate uses Test B's truth for the sampled documents. `--readers admin,<email>` picks the
   readers; the default is admin plus one real user per group pattern of the company. Entities that the labels name
   in different ways are unified when they share a type and a name form, so a mention is not lost as ambiguous.

4. **Correct for the labeller (two phase).** A second, independent labeller (a person, or a model of another family with
   another prompt) labels a random share of the sampled documents. `estimate --second-labels <dir>` measures the first
   labeller's capture rate separately on facts the graph holds and facts it misses, reweights, and bootstraps documents
   within strata for the interval. Agreement between the labellers is reported but is not the error term: it stays near
   0.95 whether or not the first labeller misses what the extractor misses.

5. **Bound false merges.** `merge-checks` draws mention pairs from graph nodes (a random mention, then a random mention of
   the same node) into a file a person or judge fills in. `merge-bound` gives the rate and its one-sided 95%
   Clopper–Pearson upper bound: 600 checks with none different bound the rate at 0.50%, and 1,500 at 0.20%.

6. **Check a non-admin through the product.** `readers-live` searches the loaded graph as each reader with their own
   token (`POST /api/graph/search`) and compares the entities found with the offline expectation from document ACLs. A
   difference is an ACL effect to explain before a non-admin number is quoted. It needs a stack with the build loaded
   (`run_eval load-build`) and writes no state of its own.

## Validation on Test B

`validate` draws each design 1,000 times from Test B's truth, with stage1r as the graph, and reports bias, the mean
half-width and how often the 95% interval holds the true value, for the admin and for six real users.

```bash
.venv/bin/python -m scripts.eval.coverage validate --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --out <results>/validation
```

VALIDATION_RESULTS

## The paid labeller-error test

The estimator assumes the labeller finds what the document states. Whether a model labeller does, and above all whether it
misses what the extractor misses, is the open question; the two-phase correction covers it in production, and Test B can
measure it directly against truth.

PAID_TEST
