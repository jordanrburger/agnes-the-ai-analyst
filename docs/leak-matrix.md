# Leak matrix — persona × resource sweep

`scripts/leak_matrix.py` presents each persona's own credential to the real
read surfaces and records what actually comes back. Run it after every grant
change.

## Why not read the grant graph

`/admin/access` and the `effective-access` diagnostic behind it describe
**intent**. The read surfaces **enforce** it, through different code paths.
A review of the graph can therefore come back clean while a persona still
reads something they should not — and every incident of this shape looks the
same afterwards: someone widened a grant (or a default) for one surface, and
nobody re-checked what the other surfaces then answered.

So this sweep does not inspect configuration. It makes real requests as real
personas and compares the answers against what each persona declared it
should reach. It also asks the server, with the persona's own credential,
what it *claims* that persona can read (`GET /api/me/effective-access`) and
diffs the claim against the actual reads — a mismatch there means the audit
view an operator reads during an incident is not describing the enforcement
path, which is worth knowing on its own.

## What it probes

| Surface | Question |
|---|---|
| `GET /api/v2/catalog` | which tables the persona is **offered** |
| `POST /api/query` | whether an undeclared table is **refused** |
| `GET /api/collections` | which collections are listed |
| `GET /api/collections/search` | whether canary text surfaces in content |
| `GET /api/knowledge/search` | the same question on the other index |
| `GET /api/graph/type-map` | whether ANY graph subject is visible to a persona declaring no readable collection |
| `POST /api/graph/search` | whether a restricted subject's **existence** is disclosed by a name lookup |
| `GET /api/graph/facets` | the same question through the facet values of the subject's type |
| `POST /api/graph/edges` | the same question through a subject's relationships, when its entry declares `edge_type` |
| `POST /api/graph/aggregate` | the same question through an exact answer's rows, when `graph.exact_answers` is on (skipped, not a gap, while it is off). With `edge_type`, a count that disagrees with the edges the persona gets is a `DISAGREEMENT`. With `via_edge_type` too (and `via_from`, `dst` by default), the pairs a second hop counts are compared with the pairs `POST /api/graph/edges` lists with `extend_edge_type`, and the subject reached as the far end of a hop it shouldn't see is a `LEAK` |
| `GET /library/facets/{facet}` | the same question through the Library entity typeahead, matching the subject's name in the offered labels (`facet`, default: the subject's `type`) |
| `GET /api/graph/{id}/claims` | whether its **findings** and document quotes are readable |
| `POST /api/graph/neighbors` | the same question through traversal |
| `GET /api/v1/agents` | reachability for an agent-PAT persona |

The query probe is the important one. The catalog is a projection; a table
absent from the catalog but still queryable is exactly the gap a
catalog-only check reports as clean. Listing a collection and reading its
contents are likewise separate gates, which is why canary text is searched
rather than inferred from the listing.

Every request is a `GET`, or a `POST /api/query` whose body is a
`SELECT … LIMIT 1`, or a `POST` to a graph *read* route. The sweep never writes anything. Table names come from a
catalog *response*, so they are quoted through the repo's `quote_ident` like
any other untrusted identifier — run the script from the checkout (it needs
no venv, only `src/sql_ident.py`).

## Source parity for anchored claims

A graph claim can cite a Source Record (an artifact, a table, a metric, a skill, a memory item or an Entity List row) instead
of a Document. On every read the source's own access rule decides, so a persona who
cannot read the source must not reach a subject evidenced only by it. Declare the
source on the subject:

```yaml
fact_subjects:
  - id: <a subject evidenced only by one source object>
    source: {kind: artifact, id: <artifact id>}
    visible_to: [analyst-with-package]
  - id: <another>
    source: {kind: table, id: <table id>, name: <its query name>}
  - id: <another>
    source: {kind: metric, id: <metric id>}
  - id: <another>
    source: {kind: skill, id: "curated/<marketplace>/<plugin>/skill/<skill>"}
  - id: <another>
    source: {kind: skill, id: "flea/<store item id>"}
  - id: <another>
    source: {kind: memory, id: <memory item id>}
  - id: <an organisation from the Entity List, mentioned by no skill or memory item>
    source: {kind: organisation, id: <list table id>, name: <its query name>}
```

For each persona the sweep reads the source directly (`GET /api/artifacts/{id}`,
`GET /api/metrics/{id}`, a `SELECT … LIMIT 1` through `POST /api/query`,
`GET /api/marketplace/curated/{marketplace}/{plugin}`, `GET /api/store/entities/{id}`, or the item's row in
`GET /api/memory/received`) and compares the answer with
`GET /api/graph/{id}/claims`. A source refused with anything but a 404 on the
subject is a `LEAK`; a readable source whose subject 404s is `WRONGLY_DENIED`.
An organisation's source is the whole Entity List table: it counts as readable only when the query answers
200 with no `row_scope`, because the graph shows the list's organisations only to someone who may read the
whole table, and to nobody while it carries an access policy. Run it before and after attaching a policy to
the list table: the second run proves the organisations went dark at once, before any sweep.
`GET /api/memory/received` refuses an agent's or a service account's credential, so such a persona reports a `GAP` for memory.
A plugin's detail route lets an admin through without a grant and the graph does not, so an ungranted admin
reports `WRONGLY_DENIED` on a plugin skill: run this check as a non-admin.

Run it **before and after an unshare**. The sweep only reads, so it cannot
perform the unshare itself: run it, remove the share, run it again, and swap the
persona in the declaration. The second run proves the claim went dark with the
source and not at some later sweep.

### Building the check for one instance

`scripts/leak_matrix_source_parity.py` writes that declaration for a live
instance, so nobody picks subjects by hand. With an admin token that sees every
artifact (for discovery) and the non-admin's own token, it takes, for each kind,
subjects evidenced only by their own source: one claim, from that source, and
every edge at the subject evidenced by the same source, since an edge's claim
also makes its endpoints visible. Because the discovery token sees only what it
may read, a skill it holds no grant on could still evidence a subject, so each
subject is checked again through the non-admin's own neighbors read, and dropped
if they see evidence from any other source. It then reads each source directly
as the non-admin and keeps up to `--per-kind` subjects they can open and as many
they can't. A kind with none on one side is reported "not testable" rather than
widened. A graph search that fails is reported as a failed discovery and makes
the generator exit 1, never as a kind with no subjects. The persona's current
graph total becomes its `expect_graph_subjects` baseline, since Source Records
let a persona with no collection see subjects.

```bash
python scripts/leak_matrix_source_parity.py --base-url https://agnes.example.com \
  --discovery-token env:AGNES_ADMIN_TOKEN --persona-token env:AGNES_NONADMIN_TOKEN \
  --out /tmp/parity.json
python scripts/leak_matrix.py --config /tmp/parity.json --redact
```

The config holds subject and source ids and the persona's catalog, so write it
outside the repository. The generator prints only counts per kind. `--redact`
makes the sweep print the same way: subjects by their `label` (such as
`artifact-closed-1`), other resources as `resource#N`, table, collection and
file lists as counts, and no response text or quoted names; with `--json` it
writes the same redacted shape and leaves out `base_url`. Pass
`--organisation-list-table` when organisations are on.

## Knowledge graph probes

On the fact graph the sweep reports **existence** and **findings**
separately, because the access model distinguishes them: a persona may be
meant to learn that an entity exists while being refused its findings and
the document quotes behind them. A probe that only asked "was I refused"
could not tell those two outcomes apart. Traversal is probed on its own
because it re-evaluates visibility at every hop — a different code path from
the single-subject read, which is this sweep's founding argument applied
inside one subsystem.

The **declaration** is split the same way, or the separation would be
decorative. A `fact_subjects` entry carries either one `visible_to` list,
meaning "may reach all of it", or `existence_visible_to` and
`findings_visible_to` stated apart. A tiered subject needs the second form:
with one list, the same bit would have to authorize both the name lookup and
the quote read, so a policy that opens the first and closes the second
reports a false finding whichever way it is set. A findings grant implies
existence — you cannot read an entity's quotes without learning it is
there — so the narrower list widens the broader one automatically.

Which probe answers to which declaration:

| Probe | Judged against |
|---|---|
| `claims` answering with quotes | **findings** |
| `claims` answering with none (endpoint-only, or a `revealed` subject) | **existence** |
| `neighbors` (no `include_claims`, so no quotes) | **existence** |
| `search` by name | **existence** |

Declaring existence visible today produces a `WRONGLY-DENIED` naming the
reason: existence and findings are currently one gate, so a caller with no
readable claim cannot see the subject at all. That is the intended output —
it is how the sweep reports that the entity-metadata tier is not
implemented, rather than quietly passing.

The fact-graph probes also run a preflight (`GET /api/graph/type-map`) and
decline to run without it. Every fact-graph route answers `404` when
`graph.enabled` is off, which at the HTTP layer is the *same* status the
visibility gate returns for a subject with no readable claim — so without the
preflight a switched-off subsystem would render as "nothing leaked" on every
persona. `type-map` is subject-agnostic, so a `404` there means the router is
absent rather than the caller denied. The fact graph is Postgres-only, so a
`501` says the same thing. A `200` is not proof either: the aggregate check
needs the contract's integer `total`, and a body without one is a `GAP`,
since with no `fact_subjects` declared that count is the only graph
assertion there is.

That unavailability is a `GAP` only when the config asked for something it
could not then test — i.e. when `fact_subjects` are declared. On an instance
that never enabled the fact graph and declares no subjects there is nothing
to assert, so it is recorded as *not probed* instead, the same treatment an
agent PAT gets on the analyst surfaces. A `GAP` on every run of every such
instance would teach operators to skim past the one severity that exists to
stop them doing that.

### Exact answers

`tests/db_pg/test_leak_matrix_facts_pg.py` holds the proof that an exact answer
reveals nothing its caller couldn't read row by row, for a real non-admin:

1. **Same as reading the rows.** Each answer equals the same calculation, in
   Python, over what `search`, `edges` and `claims` give that persona.
2. **Hidden rows change nothing.** Rows that persona can't read are added,
   including a group of one and a contradicting value on a subject it can read,
   and the whole answer stays identical while an admin's moves.
3. **Limits don't depend on hidden rows.** Part 2 repeats with a small page, so
   truncation flags and cursors reflect only the caller's own set. Timing isn't
   covered by a test: it needs a graph of millions of rows, and hidden rows do
   move it. The measure is in the PR that added this read.

## SharePoint profile

`config/leak-matrix.sharepoint.example.yaml` sweeps the SharePoint read model.
It adds a `files:` inventory and, per persona, the files that persona should
reach. Per file it probes:

| Surface | Question |
|---|---|
| `GET /api/collections/{id}/files/{file_id}/preview` | can the persona open the file |
| `GET /api/collections/{id}/files` | does a collection listing name the file |
| `GET /api/chat/citation?kind=document` | does a chat document link resolve to it |
| `GET /api/library` | is the Library's `counts.knowledge` what the persona should see |

File ids are not configured. The persona named by `discovery_persona` (an
admin) lists every collection and its files once, and each inventory `key` is
matched against the file `path` (or `filename`). An admin does not list the files
of a collection another person owns and never shared, so a file there is
reported as not found by the discovery persona; share the collection, or use a
discovery persona who owns it or holds the right to read private content.

Expectations may be a `{mode: value}` mapping instead of a plain value:
`expect_tables`, `expect_collections`, `expect_files`, `expect_listed`,
`expect_library_knowledge` and a canary's `visible_to`. `--mode collection`
or `--mode document` (or `mode:` in the config) selects one; a mapping without
the selected mode, or any mapping with no mode selected, means "nothing".
Plain values apply to every mode, so existing configs behave as before.

- A canary hit is a result row of type `chunk` (or `document`) whose text
  contains the whole canary phrase, or, when the canary declares `filename`,
  whose filename equals it. Other result types (plugin rows every user gets) and
  rows matching only one word of the phrase do not count.
- Search and preview are declared apart: a canary's `visible_to` is the search
  expectation and `expect_files` the preview expectation. Search covers
  collections only, so a persona who reaches a file through a per-file grant
  (`p-none` and the upload) is in `expect_files` but not in that canary's
  `visible_to`.
- `expect_files` is used for preview and chat links; `expect_listed` defaults
  to it, and is set separately for a persona that opens a file through a
  per-file grant without being allowed to list its collection.
- `expect_library_knowledge` is an exact number of knowledge rows: more is a
  `LEAK`, fewer `WRONGLY-DENIED`. The example numbers count only the fixture's
  collections; add the instance's other knowledge rows before relying on them.
- A persona with a missing credential or an agent PAT is handled as before
  (a gap and a skip). A chat document probe refused with `401`/`403` (chat
  not enabled for the persona or instance) is a `GAP`, not a pass.

The eight personas (`p-full`, `p-a-only`, `p-direct`, `p-link`, `p-none`,
`p-admin`, `p-nosso`, `p-disabled`) and the fixture files come from
`scripts/sharepoint_fixture/` ([README](../scripts/sharepoint_fixture/README.md)).
In `collection` mode the expected sets are what the collection read model
returns today (validation Run A: `p-a-only` reaches `A/unique.xlsx`,
`p-direct` nothing, `p-admin` everything). `p-disabled` is expected to read
what its group grants give it, because collection mode never asks SharePoint
whether the account is disabled. In `document` mode only an admin with an unrestricted (`surface=all`) PAT reads SharePoint files, since admins read everything as with tables; every other persona, including an admin with a `surface=stack` PAT, reaches none, and the SharePoint collections themselves are still listed and counted (a known exception, slice 3), with their files hidden; the non-SharePoint upload stays visible to its
readers. Run both modes and compare the two reports; for `p-admin` also run
with a `surface=stack` PAT.

The graph probes run in this profile through `fact_subjects`: the three
fixture entities (`Orvantis Holdings`, `Brenmoor Ltd`, `Kelvenna Ltd`) with
`visible_to` per mode. In `collection` mode `p-a-only` reaches the Orvantis
subject through the claims of `A/unique.xlsx` (validation Run A); in `document`
mode a persona reaches a subject only through a document it can open in
SharePoint (Orvantis: `p-full`, `p-a-only`, `p-direct`; Brenmoor and Kelvenna:
`p-full`), and `p-admin` reads all three through the admin bypass. Subject ids are opaque: read them off
`POST /api/graph/search` as an admin.

## Findings

| Severity | Meaning |
|---|---|
| `LEAK` | the persona reached something it did not declare |
| `DISAGREEMENT` | the self-audit view and the enforcement path disagree |
| `WRONGLY-DENIED` | a declared resource was refused — a broken grant, not safety |
| `GAP` | part of the matrix did not run (usually a missing credential) |

`GAP` exists so a missing credential can never render as an empty row that
reads like "nothing leaked". A run with gaps is **not** a clean result, and
the report says so. The same severity covers a narrower hole: the query
probe only exercises the tables the catalog offered plus the ones the
persona declared, so a table the self-audit view claims *outside* that set
is untested rather than contradicted — it is reported as a gap, and
declaring it in `expect_tables` turns the claim into a tested one.

## Usage

```bash
python scripts/leak_matrix.py --config leak-matrix.yaml
```

```bash
python scripts/leak_matrix.py --config leak-matrix.yaml --json sweep.json --fail-on-leak
```

`--fail-on-gap` adds coverage gaps to what exits 1: `--fail-on-leak` alone
exits 0 on a run whose coverage quietly disappeared. `--fail-on-leak` exits 1
on any `LEAK` or `DISAGREEMENT`, for a scheduled
run. Exit 2 means the sweep itself could not run (bad config, unreachable
host).

## Config

See [`config/leak-matrix.example.yaml`](../config/leak-matrix.example.yaml).
Tokens are written as `env:NAME` and read from the environment, so no secret
lands in the file or in the process's argv.

Each persona declares what it *should* reach; anything else that answers is
a finding. Personas worth keeping in the matrix permanently:

- a user from outside the allowed domain (expects nothing)
- a user in no group / with no data package (expects nothing)
- an analyst with exactly one package (expects that package's tables)
- an agent PAT (expects its declared scope — agent PATs only authenticate
  `/api/v1/*`, so the analyst probes are skipped by design and reported as
  not probed)
- `expect_graph_subjects` on a persona holding no collection: the number of
  subjects an admin deliberately `revealed`, which are visible without a
  collection grant. The `type-map` response carries no ids, so only a count
  above that baseline is a finding.
- a persona for each collection that is meant to be restricted, with a
  canary string from inside a document that must not surface

## Adding a probe

Add it to `sweep_persona` and, in the same change, extend
`tests/test_leak_matrix.py` — it drives the sweep against a real app in
three directions: a correctly-scoped persona (no findings), a persona
reaching more than declared (must be reported), and a declared-but-
unreachable resource (must be reported). A probe that only ever runs against
a correctly-configured instance proves nothing.
