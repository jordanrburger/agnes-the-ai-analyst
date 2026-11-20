# 07 — Which questions must the graph answer first on the internal instance, and how do we measure that?

Type: grilling
Status: resolved
Blocked by: —

## Question

Name the questions that justify this, and the measure of success. Tables and metrics are
already reachable through the catalog and semantic tools, so a record graph only pays when a
question crosses sources. Test B could not measure lift (ticket 10), so the rerun of these
questions is the first evidence of whether a graph helps.

## Recommendation for Jordan (not a decision)

Pick five to ten real questions that cross sources, for example "which artifacts rely on this
metric, and who owns them?" or "which skills and memories mention this table?". Before building
anything, run them against today's tools on the internal instance and record what fails, at no
LLM cost beyond the agent answering. If today's tools answer them, the record route is not worth
building first.

## Results (3 Nov, for Jordan to decide from)

Five questions, run on the internal instance with today's tools. **Of 10 answers, none was fully answered
and verified. 6 were partly answered and 4 failed.** Failures are mostly links that exist in pieces no tool
reads together, and one source (data apps) with no link anywhere. Jordan's ruling is at the end.

### The questions

1. Which artifacts rely on this metric, and who owns them?
2. If we change this table, what breaks: metrics, artifacts, data apps, skills?
3. Which skills and memories mention this table?
4. What do we know about this customer across tables, documents, artifacts and memory?
5. What has been decided about this topic, and where's the evidence?

### How subjects were chosen

The rule was fixed before any answer was seen, with a seeded random draw (seed 20261103) for "ordinary". No usage
data was readable (`agnes_audit` and `agnes_telemetry` answer 403 for this profile), so **"well used" is a proxy,
not real usage**.

| Subject | "Well used" | "Ordinary" |
|---|---|---|
| Metric | Drawn from the largest metric category | Drawn from the other categories |
| Table (questions 2 and 3 share a pair) | The table the most metrics declare | Drawn from tables outside the curated gold layer |
| Customer | Most CRM activity rows among accounts with status `customer`, excluding Keboola itself | Drawn from accounts with status `customer` |
| Topic | Most-used artifact tag under 100 uses, excluding years | Drawn from tags with 3 to 15 uses |

The exclusion of Keboola itself was added after seeing it top that list. Status `customer` is not the same as
"contracted", which the one recorded company decision defines by a different CRM field.

### Verdicts

"Calls" counts what an agent would plausibly make to reach the answer. "Tokens" is what it would read, assuming it
filters large JSON with `jq`. Both are rough.

| Question, subject | Verdict | Calls, tokens | What was missing, and why |
|---|---|---|---|
| 1, `<metric A>` | Partly | About 10, 70k | No artifact pins it. One live artifact reads the same table with a similar count, found only by reading query SQL. `artifact list` answers "no match". **Tool can't reach:** `artifact_metric_usage` is written but nothing reads it. |
| 1, `<metric B>` | Partly | About 10, 70k | No pin and no mention. The same artifact uses a related column; I did not prove it is the same logic. **No link** between a metric and SQL that re-implements it. |
| 2, `<table A>` | **Failed** | About 15, 75k | See below. |
| 2, `<table B>` | **Failed** | About 15, 75k | See below. |
| 3, `<table A>` | Partly | About 20, 45k | Memory: truly none. Skills: the one Store skill that names it was not in search's top 12, and I found it only by reading all 15. **Tool can't reach:** contributed plugin bodies. |
| 3, `<table B>` | Partly | About 20, 45k | Memory and Store skills: none. Search returns a plugin I could not confirm. Same limit. |
| 4, `<customer A>` | Partly | About 30, 5k to 15k | Tables are good: rows in 11 tables by account id and 14 by domain (one further table errored on my query), but only once the agent ignores search and uses schemas. Documents, artifacts, memory: exact checks found none, which appears true. Search returned 7 documents, none mentioning the customer. |
| 4, `<customer B>` | **Failed** | About 30, over 20k | The name is also a large vendor's. 65 artifacts and 103 documents use the word, and 14 documents the domain. Nearly all look like the vendor, from titles and a sample, and no tool separates them. **No link** from prose to the CRM account. |
| 5, `<topic A>` | **Failed** | About 10, 50k or more | Search's top results were unrelated. The company register holds 1 decision, unrelated. Recorded artifact decisions: 0 on 39 tagged artifacts. Real decisions sit in prose: reading the tagged ones is about 52k tokens, and 294 artifacts and 60 documents use the word. |
| 5, `<topic B>` | Partly | About 10, 80k | Register and artifact decisions: none. The 15 tagged artifacts are about 79k tokens; in a sample, "decide" was deck wording, not a decision. "Nothing was decided" is probably right, but no tool can show it. |

### Question 2 in detail, and how I know what was missed

| Dependent | `<table A>` | `<table B>` | Reachable with today's tools? |
|---|---|---|---|
| Metrics | 23 declared, 6 more only in SQL | 2 | Yes, by filtering 920 KB of catalog JSON. |
| Semantic models | 1 | 0 | Only by exporting each model. `semantic-model search` by table name says no match. |
| Artifacts | 1 live | 2 live, 1 of them only in the admin-wide list | Only by reading each live artifact's SQL. `artifact list` missed `<table A>` although the name is in that artifact's text. I did not diagnose why. |
| Documents | 2 | 0 | Yes. Search found both. |
| Store skills | 1 | 0 | Only by reading all 15. |
| Plugins | Unconfirmed | Unconfirmed | **No.** Search matches, but contributed plugin bodies are not readable, and `marketplace detail` lists only file paths. |
| Data apps | **Unknown** | **Unknown** | **No.** None of the 12 apps declares a data package. Reading hosted code needs `app git-credential`, which mints a credential, so I did not use it. |
| Keboola pipelines | **Unknown** | **Unknown** | **No.** Not visible from Agnes, and I did not check outside it. |

**Measured recall.** Independently of the tools above, I read everything this profile could reach in bulk and matched
names exactly: 781 artifacts, 637 collection files (22 unreadable), 15 Store skills, 18 memory items and all 16 live
artifacts' query names. Of the 781 artifact texts, 80 came back empty.

**So the table above is a lower bound.** Not measured: 12 data apps, contributed plugin bodies, about 200 artifacts
outside this profile's default list (except their live queries), pipelines, and anything used by name in chat or by an
analyst. The Agnes query history that could show real use answers 403. An agent running the obvious commands would have
reported a complete-looking answer without the artifact and the skill.

### Other findings

- **Raw output is very large.** `artifact data` on 7 artifacts returned 33.6 MB, about 8M tokens, because it includes
  cached rows. An agent that does not filter it fails outright.
- **Unified search does not cover artifacts,** by its own footer.
- **The 18 memory items:** 17 have `entities` filled, which settles ticket 11's open point.
- **The bulk check cost no LLM tokens** but took 1,400 reads. No agent would do that per question.

### What this does and doesn't show

- **Admin profile.** Results show what's possible, not what a normal user gets. A non-admin would be refused
  `admin memory items list`, `admin list-tables` and `artifact list --view instance`, and `app list` would show only
  their own and shared apps. I did not run anything as a non-admin.
- **Small sample.** Ten answers on one instance, by one agent that knew it was being tested and knew the schema. My
  verdicts are my own judgement.
- **A questionable subject.** The ordinary customer has status `customer` but no revenue rows, so it may be a CRM
  artefact. It still tests name ambiguity fairly.
- **Reads only.** GET and read-only search routes, plus `SELECT` counts. No writes, view-as, Agnes chat or paid calls
  beyond this session. Downloaded text stayed in the session's scratch folder and was deleted.

### What this implies for build order

| Finding | Implication |
|---|---|
| Questions 1 to 3 fail because links sit in pieces: query manifests, metric definitions, skill text. | **Record route first.** No LLM needed: name matching found everything measured here. |
| Data apps have no link anywhere. | Needs something new either way, such as apps declaring their tables. No route provides it. |
| Question 4 fails on prose, where a name means two things. | Entity lists and resolution (ticket 05) are the part only a graph-like approach helps. Later than records. |
| Question 5 fails because decisions aren't recorded as decisions. | Mostly not a graph problem. A register with 1 decision and no artifact decisions is an adoption gap. Extraction could help, at real cost. Not first. |
| Few artifacts go through a publish step (ticket 11), and nothing here needed a declaration. | **The declared route should not come first.** |

**These results partly argue against building a graph first.** Questions 1 to 3 could be answered by a plain "what
depends on this" lookup: a table of mentions filtered by each source's own read rule (ticket 11). That needs no
ontology, no entity resolution, and would avoid ticket 13. Claims and traversal earn their cost only if question 4's
resolution matters or if multi-hop questions turn up. Multi-hop did not appear here: no metric is pinned by an artifact.

**Recommendation (Jordan's call):** build the record route first, scoped to dependents of a table or metric, and rerun
these questions. Choose between a plain lookup and anchored claims based on whether customer questions matter enough for
the entity work. If they do, use anchored claims from the start so it isn't built twice. Hold declared claims and
extraction until then.

## Ruling (Jordan, 4 Nov)

**Agnes must answer questions about real-world things, such as customers, vendors and projects, across
sources.** So the plain lookup is not enough on its own, and the build uses anchored claims from the start
(ticket 01).

What follows from that:

- **Order stays record route first.** It is scoped to dependents of a table or metric, and built on anchored
  claims rather than a separate lookup table.
- **Entity resolution and the shared ontology are now on the critical path.** They are tickets 05 and 03. Question
  4 cannot pass without them, so their rulings come next.
- **Declared claims and extraction stay held** until the record route has run. Ticket 10 has since put "about" links
  right after organisations.
- **The measure is these five questions, rerun.** Questions 1 to 3 should pass on the record route alone. Question 4
  should pass once entities resolve, including telling apart a customer that shares a vendor's name. Question 5 stays
  an adoption gap, so it is not used as the measure.
- **Document mode still waits on ticket 13**, so the internal instance goes first (ticket 10).

## Rerun of questions 1 to 3 (9 Nov)

Same subjects as 3 Nov, on the internal instance with the record route on, skills and memory included, and organisation nodes
off. **Of 6 answers, 2 pass and 4 are partly answered, with none failed.** On 3 Nov the same 6 were 0 passed, 4 partly and 2 failed.
Question 1 stays partly because a link through a table doesn't show reliance on the metric. Question 2 does not pass as written,
because it asks about data apps and nothing links them.

| Question, subject | 3 Nov | 9 Nov | Calls, answer size | What it found and what it still misses |
|---|---|---|---|---|
| 1, `<metric A>` | Partly | Partly | 3, under 1 KB plus the owner read | No artifact pins the metric. One artifact reads its table, and the owner comes from the artifact list. The link is through the table, so it doesn't show the artifact uses this metric's logic. Same limit as 3 Nov, now far cheaper to reach. |
| 1, `<metric B>` | Partly | Partly | 3, under 1 KB plus the owner read | Same shape and limit, and the same artifact as 3 Nov. |
| 2, `<table A>` | Failed | Partly | 1, about 3 KB | 23 of 23 declared metrics, the 1 live artifact and 5 skills. Misses 6 metrics that use it only in SQL, 1 semantic model and 2 documents. Data apps and pipelines remain unknown. |
| 2, `<table B>` | Failed | Partly | 1, under 1 KB | 2 of 2 metrics and 1 of 2 live artifacts. The other was seen on 3 Nov only in the admin-wide list, which this credential is now refused, so I can't say whether a reader rule or a gap hid it. Data apps and pipelines remain unknown. |
| 3, `<table A>` | Partly | Pass | 1, about 3 KB | 5 skills and no memory, matching 3 Nov on memory. It includes the Store skill that search missed, and 4 plugin skills that 3 Nov could not reach. |
| 3, `<table B>` | Partly | Pass | 1, under 1 KB | No skills and no memory, matching 3 Nov. The plugin search match 3 Nov could not confirm has no link here, and still can't be confirmed. |

**What was checked against what.**
- **The baseline** is 3 Nov's exact-name scan, which was itself a lower bound. It was not repeated.
- **Confirmed:** the Store skill's text names `<table A>`, and the artifact and its owner come from the artifact's own record.
- **Not confirmed:** whether the plugin skills really mention the tables. Plugin bodies aren't readable from this profile, and a mention's quote is only the skill's name. Unified search does return plugin matches for these table names, but I didn't match them one by one.

**What this does and doesn't show.**
- **It shows the links exist and can be read cheaply:** 1 to 3 calls and under about 3 KB, against 10 to 20 calls and 45k to 75k tokens on 3 Nov.
- **It doesn't show that agents answer better.** I ran the graph commands by hand, knowing the schema and the expected answers. No agent or Agnes chat was tested, and the analyst prompt was not checked for steering agents to these tools.
- **It doesn't argue for a graph over a plain lookup.** Each question needed at most one extra hop, which a table of mentions could also answer. The graph's case still rests on question 4 (ticket 05).
- **The credential reads artifacts like any analyst,** so this is closer to a normal user than 3 Nov but is not the source-parity check.

**Ruling (Jordan, 9 Nov): questions 1 and 2 are narrowed to what records hold.** Question 2 must name data apps as unknown, never
none. Question 1 accepts a link through the table if it is labelled as one.

**Where that leaves the rerun:**
- **Question 1 passes on both subjects.** The path is two typed edges, `computed_from` then `uses`, so it reads as a link through the table. Whether an agent presents it that way hasn't been tested.
- **Question 3 still passes on both,** with the plugin mentions unconfirmed.
- **Question 2 is still open, for a smaller reason.** Records answer it, except that nothing yet says data apps are unknown: a graph answer is silent about them, and silence reads as none. It needs that said where agents read it. The second artifact on `<table B>` also stays unexplained.

So 4 of 6 pass under the narrowed wording and 2 are one small change away. The 3 Nov wording's score above stays as the record of what was measured.

## Question 2's gap and the rerun (18 Nov, TEAG-2226)

**The answer now says what it doesn't know, behind `graph_record_unknown_sources` (off by default).** A `neighbors` or
`edges` answer that holds a table or a metric carries `not_tracked`: data apps, and pipelines that run outside Agnes,
each marked unknown, with a reason that says to report them as unknown, not none. REST, CLI and MCP all carry it.
Pipelines were added on the coordinator's ruling: the 3 Nov finding listed both, and silence reads as none for them too.
The kinds sit in one list in `src/source_anchors.py`, so a kind drops out the day the record route covers it.

**Rerun of questions 1 to 3, read-only CLI on internal, the same calls as 9 Nov, before the switch is on there:**
identical to 9 Nov.

| Question, subject | 9 Nov | 18 Nov | What it found |
|---|---|---|---|
| 1, `<metric A>` | Partly, pass under the narrowed wording | Same | `computed_from` `<table A>`, then 1 artifact `uses` that table. 2 skill mentions. |
| 1, `<metric B>` | Partly, pass under the narrowed wording | Same | `computed_from` its table, which 1 artifact `uses`. |
| 2, `<table A>` | Partly | Same until the switch is on | 23 metrics, 1 artifact, 5 skills, about 12 KB. No data-app or pipeline line yet. |
| 2, `<table B>` | Partly | Same until the switch is on | 2 metrics, 1 artifact, about 2 KB. |
| 3, `<table A>` | Pass | Pass | 5 skills, no memory. |
| 3, `<table B>` | Pass | Pass | No skills, no memory. |

**Table B's second artifact is a reader rule, not a gap.** An admin read of the instance-wide list found it: a draft
shared with a named audience, last updated 26 Oct. The 9 Nov credential reads artifacts like an analyst outside that
audience, so its own list doesn't show the artifact and the graph correctly left out the `uses` edge it evidences.
Whether the graph holds that edge for someone in the audience wasn't checked, since that needs a POST read as them.

**Question 2 passes once the switch is on for internal,** which is Jordan's call. Its answers then name data apps and
pipelines as unknown. Until then it stays one switch away.

### Small fixes noticed, whichever way this goes

Recorded here under rule 15. None is built.

- `artifact list` missed a table name that is in an artifact's text.
- `semantic-model search` does not find a model by its table names.
- Nothing reads `artifact_metric_usage`.
- `artifact data` has no way to skip cached rows.
