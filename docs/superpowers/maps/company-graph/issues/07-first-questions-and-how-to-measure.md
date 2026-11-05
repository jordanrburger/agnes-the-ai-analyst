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

### Small fixes noticed, whichever way this goes

Recorded here under rule 15. None is built.

- `artifact list` missed a table name that is in an artifact's text.
- `semantic-model search` does not find a model by its table names.
- Nothing reads `artifact_metric_usage`.
- `artifact data` has no way to skip cached rows.
