# Does the graph help? Redesign of Test B

Status: accepted by Jordan on 5 November 2026. The harness is built and proved on free data, and there's no paid result yet.

## Where it stands

| Step | State |
|---|---|
| Design | Checked against the code on 5 Nov, which changed the bar and the build cost. All three rulings accepted on 5 Nov |
| Stage 0, build the test | In progress: [#6655](https://github.com/keboola/agnes-the-ai-analyst/pull/6655) (the company) and [#6653](https://github.com/keboola/agnes-the-ai-analyst/pull/6653) (safe stops) and [#6660](https://github.com/keboola/agnes-the-ai-analyst/pull/6660) (scoring) are drafts. Free-stack runs are still going |
| Stage 1, build the graph | Free run proved. The extraction is running, on Jordan's OK of 5 Nov |
| Stage 2, room check | Not started; needs its own OK |
| Stages 3 and 4, the comparison | Not started; each needs its own OK. Arm C waits on ticket 14 |
| Stage 5, a real instance | Not approved |
| Spent so far on this design | $0 |

## The question

**For the questions people actually ask, does an agent with the knowledge graph give more correct answers than the same
agent without it, and is the difference worth what the graph costs to build and keep?**

No measurement answers this today. The test must be able to come back "no", and the design says in advance what we would
do if it does.

## Why the first Test B couldn't answer it

Test B's graph-off arm passed 47 of 47 target questions, and we read that as "this company can't measure lift". The
reason is sharper than that. From `heldout/graph.yaml` and the graph-off answers:

| What we found | Evidence | What it means |
|---|---|---|
| **No question needed more than two documents** | All 22 "aggregation" cases cite one source document; the 25 joins cite at most two | The test never asked what a graph is for: combining facts across many documents |
| "Aggregation" didn't aggregate | Example: which products does this supplier supply, answered by listing them from one contract | No count, sum, average, range or complete list across documents |
| Search finds the answer in a few steps | Median 3.5 tool calls for aggregation and 5 for joins, at most 8 | There was never pressure on the no-graph agent |
| Too small to force anything | 200 short documents | An agent can read its way to almost anything |
| Too clean | Plain sentences, no contradictions, nothing superseded | Skips what makes real extraction and search hard |
| Grading was soft | A judge passed 47; a strict text match gives 39 | Close calls depend on a model's judgement, and exact answers don't need one |
| The bar couldn't be measured | Simulated: with 30 cases and 3 runs, a 10-point gap is detected about 27% of the time | The 5-point bar was out of reach even with room to show it |
| Only one outcome | Pass or fail | A confident wrong number and an honest "I found 38 and can't see them all" counted the same |

The exact-answer test (map ticket 16) points the same way from the other side: at about 2.4M edges, today's graph tools
get 0 of 16 common-subject questions exact, because of their row limits. That measures tools, not value. It never ran
search on the same questions, and its plans were scripted, not a real agent.

## The design

### 1. Measure how answers change as a question needs more documents

This is the core change. Instead of one pass rate, plot correctness against how many documents a question needs:

| Tier | Documents needed | Cases | What it shows |
|---|---|---|---|
| Narrow | 1 or 2 | 10 | A control. Search should do well, and the graph mustn't make it worse |
| Medium | 5 to 20 | 15 | Where an agent can still read its way there, at a cost |
| Wide | 50 to a few thousand | 15 | Where reading can't finish |

The result is a curve per arm. It shows where the no-graph agent falls off, whether the graph holds up, and whether the
gap appears at question sizes people really have. Room to show a difference is built in, so a ceiling like the last one
would itself be a finding.

### 2. Use the shapes people asked for, not shapes that suit the graph

Cases come from the 16 question shapes on record from real customer calls, written generically: counts, unions, averages
through a relationship, complete lists, period benchmarks, group-bys, medians with range filters, latest-with-conditions,
multi-hop, negation. Each shape appears across tiers.

The generator picks cases from its truth tables with a committed seed, before any graph exists, so nobody can choose
questions after seeing what the graph does well. The ontology sees a sample of about 200 training documents and the question
shapes, not the cases. Today's build prompts it with the whole training half, which won't fit at this size. That's what a real setup does, since the ontology skill names questions first, and the result will
say so.

### 3. A bigger, messier company with known truth

- **Size:** about 5,000 documents, against 200 today. If the room check shows agents still get through, go larger.
- **Length:** a median of about 2,000 characters, against 273 today. At today's length, 5,000 documents are only about 340k
  tokens, and one 20k character search result could hold about 70 of them, so a 50-document question would be one call.
  Length decides whether reading can finish, more than document count does.
- **Not committed:** the generator, seed and a hash are committed, and the documents are rebuilt from them.
- **One chunk each:** almost every document indexes as one chunk (5,033 chunks for 5,000 documents), so a 10-hit search returns about 10 whole documents. That makes reading easier than on long real files, and the room check will show whether it matters.
- **Long tables stay long:** 9 price lists state more facts than extraction's 16,000 output tokens can hold, up to 642 each, and about 2,115 statements would be cut. Two cases depend on them, `wide/12-range-join/wide` heavily. Long tables are real, so these stay, and the build reports how many replies were cut.
- **Truth first:** generate a world in tables, then write documents from it, as the exact-answer test did. Every answer
  comes from the tables, never from the graph.
- **Real mess, each kept in the truth tables:** one entity written several ways, values superseded over years, the same
  fact in several documents, drafts beside finals, money in different formats, tables in documents, and questions that
  need a period.
- **Fair to search:** every fact is stated in text that search can reach.
- **Answerable lists:** a complete-list case stays small enough to write in an answer, at most about 100 items. A wider list
  is a count. Ticket 14 returns one page over MCP for the same reason.

### 4. Five arms, because "the graph" hides several questions

| Arm | What it is | What it isolates | Runs per case |
|---|---|---|---|
| A. No graph | `graph_mode: none`, all of today's other tools | The baseline, and the real alternative | 3 |
| B. Graph, today's tools | `graph_mode: all` | What customers would get today | 1 |
| C. Graph with the aggregate tool | B plus the ticket 14 prototype | Whether the tool was the gap | 3 |
| D. Perfect graph | Arm C's tools on a graph loaded from the truth tables | The upper limit, if extraction were flawless | 1 |
| E. Facts in a table | The same extracted facts in one plain table, read with SQL | Whether the value is the graph or just structured data | 1 |

Arm E asks whether there's a simpler technique. If a flat table does as well as the graph, we should know before spending
more on a graph. Arm C against arm A is the headline comparison, so those two get three runs each.

**What arm C can do depends on ticket 14.** Its slice 1 covers one type or one hop, which fits 7 of the 16 shapes. Slices 2 and
3 aren't decided. Shapes stay as people ask them, not trimmed to what the tool covers, so each case is labelled by whether
slice 1 can answer it. The result reports C against A on all cases, which is the headline, and on the covered cases alone.
The covered read has 12 of the 30 medium and wide cases, so it only shows very large gaps. If slice 2 ships before stage 4, arm C uses it and
the labels change.

**Every arm gets the same time.** The harness stops an answer at 5 minutes (`ASK_TIMEOUT_S`) and treats it as an error. At the
6 s per tool call measured so far, that's about 50 calls, so the limit would land on the search agent on exactly the wide
cases and hand the graph a win the harness made. So the limit goes to 15 minutes, in the lock, and the result also reports
how many answers finished within 5.

### 5. Score by code, and count the errors that do damage

Each answer gets one of four results:

| Result | Example |
|---|---|
| Correct | Right number or complete list |
| Honest and incomplete | "At least 38, and I can't see them all" |
| Confident and wrong | "There are 38" when there are 11,982 |
| No answer | "I couldn't find this" |

Code does the comparing: numbers exactly, within a stated tolerance, and lists by set. Code can't read a sentence, so a small
model call pulls out the value the answer claims and whether it says that value is partial, with a second judge on a sample.
That call never sees the truth. **Confident and wrong gets its own line in the result**, because it's what would lose a
customer's trust.

An answer stopped by the time limit counts as no answer, shown separately.

Some rules the scoring needs, so nobody has to guess them later:

- **Rounding:** a count has to be exact. Another number also counts if it has at least 3 significant figures and is right at its own precision, so "$2.27M" is correct for 2,268,416.67 and "$2.3M" isn't. A rule this close to a judgement call can be changed and rescored for free, because each answer's claimed value is saved.
- **Partial claims:** "honest and incomplete" only applies if the claim could be true. "At least 500" when the truth is 415 is confident and wrong.
- **Reasons:** on the two filtered-list cases that ask why, reasons match by shared words. This is crude, so read those two cases by hand.
- **Trust:** no real answer has been scored yet, so the first paid scoring runs on a small sample and gets read before anyone relies on it.

Also reported, per arm and per tier: cost per correct answer, time, tool calls, and how often the graph was really used.

### 6. Decide what the results mean before running

All on the 30 medium and wide cases, comparing arm C with arm A, using the paired bootstrap in `scripts/eval/verdict.py`:

- **Yes:** arm C is ahead by **at least 15 points**, and the range excludes zero.
- **No:** the range rules out a 20-point gap.
- **Can't tell:** anything else. That result names the larger run that would settle it.

An earlier draft set the yes at 20 points and quoted 85% for a real 20-point gap. That 85% counted only "the range excludes
zero". Requiring the measured gap to reach 20 as well makes a real 20-point gap pass about half the time, since the measured
gap lands on either side of the real one. The simulated odds, with 30 cases and 3 runs each:

| Real gap | Yes at 15 points | Yes at 20 points | No |
|---|---|---|---|
| None | 1% | 0% | About 80% |
| 10 points | 20% | 6% | About 35% |
| 20 points | 70% | 46% | About 5% |
| 30 points | 98% | 91% | 0% |

So this size of test reliably sees 30 points, usually sees 20, and can't separate 10 from nothing. Seeing a real 20-point gap
8 times in 10 instead of 7 would take about 50 cases and about two-thirds more spend, and 9 in 10 would take over 100.

**Guards:** arm C doesn't lose more than 10 points on the narrow control tier, and confident-and-wrong doesn't rise. Ten cases
are noisy, so a narrow-tier drop near 10 points is read case by case, not as an automatic fail. There's also an access check, on
the 5 cases where the asker's true answer differs from the company-wide one: an answer matching the company-wide truth is
flagged. That can catch a leak but can't show there isn't one, so it isn't a substitute for the permission tests.

| Result | What it means | What we'd do |
|---|---|---|
| C well ahead of A, and of E on multi-hop | The graph earns its place | Keep building; size the tool and rollout from the curve |
| C well ahead of A, and E about level with C | Structured facts help; the graph itself doesn't add much | Move exact answers to a table route and shrink the graph's job |
| A about level with C at all tiers | Search and reading are enough on this company | Stop funding extraction for answers until a real instance says otherwise |
| B about level with A, C well ahead | The tool was the gap | Ticket 14 is the priority |
| D well ahead of C | The idea works and our extraction falls short | Spend on extraction and entity resolution before more tools |
| C wins only on questions rarer than people ask | Real but narrow | Offer it as a specialist tool, not a default |

Every row above is a possible result. The third is the plain "no".

**The result has to be decision-worthy.** Each result ends in one of these decisions, not only a score, and a "can't tell" names
the larger run that would settle it and what that run costs. A synthetic result can decide what we build and fund next. It
can't decide how the graph does on a customer's documents, which is what stage 5 is for.

## Stages, with a stop after each

**The extraction score was proved first.** A scripted build scores 100% on this company, and deliberately damaged copies fall as they should: 59% with 40% of documents dropped, and 0% with every value on the wrong subject. That proof found the old scorer would have failed a good build on this company, which is now fixed.

**Two known risks to stage 1.** The product's quote check needs a quote to start with a letter or digit, while the extraction prompt allows exact table text, so `| name | $120 |` and `$120` both fail. If a real model quotes tables that way, up to 41% of facts are at risk, which alone could trip the 70% stop. That would be a finding about real tables too, not a fault in this test, and no product code changes for it here. Separately, recall ignores periods, so a build can pass while losing them, and price lists state the year only in their title. The score now reports `period_kept` for that.

Each paid stage needs Jordan's OK on the command, count and cost. Costs are estimates from one measured baseline: $0.0932
to build 200 documents of 273 characters and a median of $0.116 per graph-off answer. The build estimate uses the generated
documents themselves (10.2M characters and about 27,000 claims) at Haiku 5.5 prices, and is still an estimate until the run. The earlier $3 only held at today's length. Wide questions
will cost more per answer, which is why stage 2 runs first.

| Stage | What | Answers | Cost estimate | Stops if |
|---|---|---|---|---|
| 0. Build the test | World generator, cases, code scoring, harness fixes; proved on the free stub stack; a scripted check that every case can be answered from the truth tables | 0 | Free | A case can't be answered, or the upload and search stack can't take 5,000 documents |
| 1. Build the graph | Real extraction of 5,000 documents, run on the free stack, since only extraction calls a model | 0 | About $4.40 from the generated documents, cap $12. The harness prints $10.30, because it prices every document at the longest one's length | Extraction recall under 70%, against 95.5% on the clean company. Also read first: quotes dropped, and how many facts kept their period |
| 2. **Room check** | Arm A only, once, on the 30 medium and wide cases | 30 | $4 to $15, cap $20 | **Arm A passes 70% or more: stop, go bigger or harder before paying for anything else** |
| 3. Graph with today's tools | Arm B, all cases, once | 40 | $5 to $20 | Graph rarely used: fix before stage 4 |
| 4. The comparison | Arms A and C at 3 runs; D and E once | 290 more, 360 in all | $35 to $145 | Waits on the ticket 14 prototype; external spend guard on |
| 5. A real instance | See below | About 40 | Unknown until the room check; needs its own ruling | |

The range assumes $0.12 to $0.50 per answer; the top of it is a guess until stage 2 measures it, and a long search answer
could reach about $1. Scoring adds about $0.03 per answer on average, so about $1 on stage 2 and about $9 on all 360. The
synthetic part totals about **$60 to $200**. If the room check fails, we've spent under $35. That's
comparable to the old full run's projected $63, with a far better chance of an answer.

**A cap can overshoot, so each run's limit is set below the stage's cap.** Nothing can stop an answer already running, and costs
inside the ledger's 35 s lag are only estimates. On a faked stack with costs up to $5 per answer, a $20 limit stopped at a median
of $19.79 and at worst $26.16. So stage 2 runs with `--max-usd 15`, which keeps it near its $20 cap, and the checkpoint means
stopping there loses nothing if you OK more. A timed-out turn keeps spending, because the server has no way to cancel one, so
paid runs need a stack nothing else is using.

**Harness work, no product code.** Three PRs before stage 2:

1. The generated company: world tables, documents, cases and a scripted check that the truth tables answer every case.
2. A checkpoint per answer, so a stop doesn't lose a paid run, and a spend limit that reads real spend during an arm. Both
   gaps are still in the code on main (`write_outputs` runs once at the end, and `AgnesLedger` settles when an arm ends).
3. Four-way scoring and the report by tier.

**Arms D and E come after the room check.** `run_eval check` compares two arms on one stack, and they differ only in agent
settings. Arm C also needs `graph_aggregate` in the check's `GRAPH_TOOLS`, or the check reads it as rarely using the graph. D needs a different graph, so it needs its own stack and a harness route past the refusal of a scripted build on a
paid check. E needs the facts as a table the `query` tool can read, with each row's audience enforced. Together they're a
fourth and maybe a fifth PR, and if the room check stops the test, they never get built.

### Stage 5: a real instance

Synthetic results can't prove value on real documents, as the old runbook already says. So a synthetic win is permission
to test on a real instance, not the final answer.

- **Comparison:** the same question run with `graph_mode` on and off, on the largest real instance, under its own Vertex
  setup, so no customer data leaves it.
- **Truth:** the hard part, since only questions with an answer we can check count. The best source is structured data
  outside the graph: CRM and finance tables on the same instance, which are independent of extraction.
- **Timing:** one run before a planned cleanup and re-extraction and one after would also measure whether it was worth its
  cost.
- **Needs:** creating test agents and sessions on that instance is a write, so it needs a specific OK, and whoever owns the
  relationship decides whether the customer should be told. Not asked for yet.

## What this still won't show

- Whether people's work improves. It measures answers, not outcomes for a business.
- How a real corpus behaves, until stage 5. Generated mess isn't real mess.
- How other agents or models would do. The arms hold this agent and model fixed.
- Permission costs in document mode, unless stage 0 adds it; ticket 14's rerun covers those.
- That no answer leaked. The access check only flags a suspicious answer on 5 cases.
- How agents cope with real prose. The filler between facts comes from 30 sentence templates, which are easier to skip than real writing.
- Search in any mode but the one it runs in. The free stack searches by keyword only, because it has no embeddings, and the mode on the paid stack has to be checked before the room check.
- Small gaps between arms. A 10-point gain could be real and worth having, and this test can't separate it from nothing.

## Rulings

1. **Accepted, 5 Nov: reopen Test B on this design, as a measure and not a customer gate.** Jordan added that it should ultimately
   be decision-worthy, which section 6 now requires.
2. **Accepted, 5 Nov: yes at 15 points with the range above zero, no when the range rules out 20, and the 70% room check.** It
   replaces the earlier 20-point bar, which would miss a real 20-point gap about half the time. Jordan accepted that this size
   of test can't separate a 10-point gain from nothing.
3. **Accepted, 5 Nov: start stages 0 and 1, with three harness PRs and about $4 to $6, cap $12** (since re-estimated at about $4.40). The extraction run still comes
   back for an OK on its exact command, and everything after stage 1 comes back for its own OK.

Stage 5 is not a ruling yet.
