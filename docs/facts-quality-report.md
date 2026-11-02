# Knowledge Graph quality report

`scripts/facts_quality_report.py` gives a cleanup a real before and after.
Node count alone can't do that, because deleting anything improves it,
including deleting real clients. This report would catch that: real Entities
stop being covered, and evidence and type rates stop improving.

It is an operator script with no product surface. It reads the database
directly, because the API filters by caller and an admin can legitimately see
0 Nodes. It can't write: the connection opens with
`default_transaction_read_only`, and the whole run reads one snapshot.

## Layers

| Layer | Turned on by | Costs |
|---|---|---|
| 1. Counts | always | nothing |
| 2. Anchors | `--anchors FILE` | nothing |
| 3. Named checks | `--checks FILE` | nothing |
| 4. Evidence sample | `--judge --max-usd N` | LLM calls, on the instance's own provider |

```bash
DATABASE_URL=postgresql://... python scripts/facts_quality_report.py --json before.json --redact
```

Exit code `0` means the report ran, even with sections unavailable. `2` means
it could not: bad options, no DSN, an unreachable database, no graph tables or
an unwritable `--json` path.

## What each number means

### Layer 1: counts

| Number | Means | Can't tell you |
|---|---|---|
| Nodes, Edges, Claims | What is stored, in total and per Entity Type. An Edge counts once under each type it touches, so per-type Edges add up to more than the total. | Whether any of it is true. Includes anything a Correction withholds. |
| Off-ontology share | Nodes and Edges whose type the instance's Ontology doesn't define. System `possible_duplicate_of` Edges are counted apart, not as off-ontology. | Whether the type is wrong or the Ontology is behind. If the Ontology can't be loaded, the metric is unavailable, never 0. |
| Dated Claims | Share of Claims with a `document_date`. | Whether the date is right. |
| Source dates | Share of source files with a modified date. Unavailable on older schemas. | Whether Claims have been re-extracted to use it. |
| Duplicate surplus | Nodes that would disappear if Nodes with the same name, once legal words are dropped, became one. This is the fragmentation audit's `exact_core` tier only, because its looser tiers chain unrelated names. | Whether a merge is right: dropping `group` also joins a holding company to its operating company. It also misses spelling differences. |
| Same name, several types | Names under two or more types, for example a company stored as both client and sponsor, with the type pairs. | Which type is right. Some are legitimate, such as a person and a company sharing a name. |
| Thin evidence | Nodes with one Claim, and Nodes evidenced by one file, counting a Node's own Claims and those on its Edges. | Whether the Entity is real: a real Entity can be mentioned once. |
| Malformed ids | Nodes with a producer id (`node_aliases.natural_key`) whose prefix doesn't match their type. `nodes.id` is a surrogate and carries no type. | Which of the two is wrong. |
| Share from excluded paths | With `--exclude-path`: Claims from matching files, and Nodes and Edges evidenced only by them. Patterns match as the prune matches them. | Exactly what one connection's prune removes unless you also pass `--exclude-collection`, because a prune only covers that connection's unshared collections. It also leaves out Nodes that already had no evidence, which the prune's sweep removes too. |

### Layer 2: anchors

An operator keeps a YAML file outside the repository, listing real Entities per
Entity Type. It holds real names, so don't commit it.

```yaml
client: [Example Holdings, Northwind Trading]
sponsor: [Contoso Capital]
```

Names compare on the `exact_core` rule, within the same type. Per type it
reports:

- **Anchors covered:** anchors with at least one Node. Falling after a cleanup
  means a real Entity went missing. This is the number that catches deleting
  real clients.
- **Nodes per covered anchor, mean and worst:** a client with 20 Nodes should be
  close to 1.
- **Unanchored Nodes:** Nodes matching no anchor. This is not a count of wrong
  Nodes, because a real diligence target may be missing from the list.

An anchor stored under a different type counts as uncovered, which the same
name under several types above will often explain. `--show-failures` lists the
uncovered anchors.

### Layer 3: named checks

An operator keeps a YAML file outside the repository, with one entry per check.
Each `sql` returns one number, and `op` is one of `<`, `<=`, `>`, `>=`, `==`,
`=`, `!=`.

```yaml
- id: no-untyped-companies
  description: Nothing stored under the retired type
  sql: SELECT count(*) FROM nodes WHERE type = 'company'
  op: "=="
  value: 0
```

Each check runs as a single statement on the read-only connection. A check with
bad SQL, or that doesn't return exactly one number, reports as an error and the
others still run. `id`, the value and the verdict reach the JSON, and
`description` and `sql` don't, so keep names out of `id`. The SQL's cost is
yours, and `--statement-timeout` applies.

### Layer 4: evidence sample

A seeded sample of Claims on Nodes, about 300 by default (`--sample-size`),
split evenly across on-ontology types. Off-ontology types are left out, because
there is no definition to judge them against, and the skipped count is reported.
The same `--seed` gives the same Claims while they still exist, so runs compare.

Claims are judged one type at a time in rotation, in a random order within each
type, so a run that stops at the cap has still covered every type evenly.

For each Claim, the judge sees only the stored Quote, the Node's name and type,
and the Ontology's type definition, and answers two questions:

1. **Supports:** does this Quote support the Claim?
2. **Is type:** is the Entity really of this type?

The report gives both rates per type with 95% Wilson intervals, and a rate for
the whole graph weighted by each type's Claims.

| Outcome | Counted as |
|---|---|
| `yes`, `no` | The rate |
| `cannot_tell` | Its own count, left out of the rate |
| Provider refusal, provider error, unusable response, empty Quote | `not_judged`, by kind, never as "no" |
| Reply cut off at the token limit | `not_judged.truncated`, charged like any other call |
| Not reached after the cap, a spent account or a model the provider doesn't have | `not_judged.not_reached` |

**When the whole-graph rate is withheld.** A type with many Claims and few answers
would otherwise set that rate almost alone. It is `null` and listed under
`unavailable`, with the reason in `weighted_rate_withheld`, separately for each
question. Per-type rates are always reported.

| Reason | Means |
|---|---|
| `too_many_not_judged` | More than 10% of the Claims with a Quote got no answer, for any reason. |
| `too_few_answers:<types>` | These types have fewer than 5 `yes` or `no` answers, or fewer than all their Claims if they have under 5. |
| `mostly_cannot_tell` | More than half of the judged Claims got `cannot_tell` on this question. |

**What `is_type` measures.** Whether one stored Quote shows the type, not whether
the type is right. The judge sees a single sentence or two. "Northwind Trading
renewed its contract" names a company but doesn't say it is a client, so
`cannot_tell` is the honest answer for it, and a high `cannot_tell` count on a type
doesn't mean the type is doubtful. The `is_type` rate is only over the Quotes that
do show a type, which aren't a fair sample of that type, so a high rate is weak
evidence and a `no` is the useful signal. To see whether a type's `cannot_tell`
answers are of this kind, read them with `--show-failures`, which lists everything
that wasn't `yes` on both questions.

It can't tell you:

- Whether the graph is complete. It only samples what is stored.
- Whether an Edge is right. It only judges Claims on Nodes.
- Whether an Attribute is right. The judge doesn't see Attributes.
- Fine differences on a small sample. With about 30 Claims a type, an interval
  is commonly 25 to 35 points wide, so small moves between runs are noise.
  Compare intervals, not point rates.

Cost and data:

- `--max-usd` is required. Before each call the run checks that the worst case
  still fits, then stops at the cap and reports what it judged. Add `--dry-run`
  to print the count and estimate without any calls.
- It prints two numbers before the first call. The estimate is for planning: the
  most tokens the prompt could be, 400 output tokens and a 10% allowance for
  retries. "At most" is the ceiling: every call retried and using its whole token
  limit. The answer itself is about 20 tokens, but a first real run on Opus used at
  least 180 output tokens a call, which fits a Claude 5 model thinking first and
  being billed for it. `usage` in the report gives the real tokens, so check the
  estimate against it after a run.
- `--judge-model` picks the model: a tier (`light`, `standard`, `heavy`, or `haiku`,
  `sonnet`, `opus`) or a model id. With `llm_model_routing` on, a tier follows
  `ai.tiers`. The default is the instance's `ai.model`, which may be a costly one,
  so read the model it prints, or use `--dry-run` first. A model the provider
  doesn't have, such as one not enabled in Vertex Model Garden, stops the run at the
  first call, at no cost. Compare runs only when they use the same model and `--seed`,
  because a different judge can answer differently about the same Claim.
- Replies get up to 1,500 tokens, because a Claude 5 model spends the same limit on
  thinking first, and a reply cut off there gives no answer at all.
- It calls the instance's own `ai:` provider through `connectors/llm`, or the
  key saved in its vault, so Quotes stay within that customer's account. It
  never falls back: it ignores `ANTHROPIC_API_KEY`-style environment keys, and
  with no instance provider the section reports as unavailable.
- `--judge` needs the instance's config, so run it in the app container. It
  reads the vault over the app's own connection, not `--dsn`.
- A provider that reports no token usage is charged at the worst case for each
  call, retries included, shown as `cost_basis: estimated`. That can stop a run
  well before the real spend reaches the cap.
- When several Ontologies define a type, the judge uses the first non-empty
  definition, in semantic model id order. Admin annotations on a semantic model
  aren't applied.

## Output

The JSON has a stable shape: `{schema_version, generated_at, graph_fingerprint,
sections, unavailable}`. `sections` always has the same keys, and one that didn't
run is `null`. `unavailable` lists what could not be measured and why, which is
different from 0.

`graph_fingerprint` hashes the schema version, the Ontology's type names, the
counts per type, the number of dated Claims and the time of the newest Claim.
Different fingerprints mean one of those changed. The same fingerprint is not
proof of the same graph: an in-place edit that leaves them all alone, such as
renaming an alias, doesn't change it.

**Names.** By default the JSON and text hold no Entity names, and they do hold
type names, which are extraction output. `--show-failures` adds names and Quotes.
`--redact` replaces those with a keyed digest and also digests every type the
Ontology doesn't define, so `--redact` output is safe for the Scorecard. Digests
change per run, so per-type rows for off-ontology types don't compare across
redacted runs. The totals do. With no Ontology loaded, `--redact` digests every
type.

## Running it on a live instance

`.dockerignore` keeps `scripts/` in the image, apart from `scripts/backlog/`, so
an image that includes this script runs it directly. `--dsn` defaults to
`$DATABASE_URL`, which the Postgres compose overlays set in the app container.

```bash
docker compose exec app python scripts/facts_quality_report.py --json /tmp/report.json --redact
docker compose cp app:/tmp/report.json ./report.json
```

**An older image doesn't have the script,** or the two modules it imports. Copy
a source tree in and run it with the image's Python and dependencies, by absolute
path, so it still starts in `/app` and finds the instance's config. Nothing on the
instance changes:

```bash
git archive <commit> app config connectors scripts src | gzip > quality-report.tgz
docker compose cp quality-report.tgz app:/tmp/quality-report.tgz
docker compose exec app sh -c 'mkdir -p /tmp/qr && tar xzf /tmp/quality-report.tgz -C /tmp/qr'
docker compose exec app python /tmp/qr/scripts/facts_quality_report.py --json /tmp/report.json --redact
docker compose cp app:/tmp/report.json ./report.json
```

Copy anchors and checks files the same way, then give them to the app user, or
they report as `bad_file:PermissionError` and that layer doesn't run. Delete them
from `/tmp` afterwards, because they hold real names:

```bash
docker compose cp anchors.yaml app:/tmp/anchors.yaml
docker compose exec -u root app chown agnes /tmp/anchors.yaml
docker compose exec app python /tmp/qr/scripts/facts_quality_report.py --anchors /tmp/anchors.yaml --json /tmp/report.json --redact
docker compose exec -u root app rm /tmp/anchors.yaml
```

**What it costs the database:**

- `--statement-timeout` (seconds, per statement, default 600) limits each
  statement. A section that runs over reports as unavailable and the rest still
  run, with wall time printed per section.
- The run holds one `REPEATABLE READ` transaction open, which holds back vacuum
  for that long. Avoid running it during a heavy ingest.
- Thin evidence and excluded paths scan and sort the Claims, so they use
  temporary disk on the database server. Leave room for roughly the size of the
  `claims` table.
- The Python process streams every alias, and holds one entry per distinct name.

**How long it takes.** Measured on a laptop with Postgres's default memory
settings and a warm cache, on an invented graph of 820,000 Nodes, 1,000,000 Edges
and 3,685,200 Claims (a 2.2 GB database, with quotes of about 150 characters):

| | |
|---|---|
| Layers 1 to 3 | 41 s in total |
| Slowest statement | 21 s, thin evidence |
| Temporary disk written, in total | 1.5 GB |
| Peak memory of the Python process | 383 MB |
| Layer 1 plus drawing the evidence sample (`--dry-run`), on a second run | 19 s in total |

These are not VM numbers. Allow 3 to 5 minutes on a VM with a cold cache and a
slower disk: about eight full reads of `claims`, plus the sorts, at around 100 MB/s.
Longer quotes mean a bigger table, so check `pg_table_size('claims')` first and
scale from 1 GB. The judge then adds one sequential LLM call per Claim. Its call
time was not measured against a real provider, so read the wall time it prints.
