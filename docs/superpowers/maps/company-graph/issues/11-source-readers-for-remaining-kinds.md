# 11 — Does each remaining source kind have a read rule an anchor can use?

Type: research
Status: resolved
Blocked by: 01

## Question

Ticket 01 relies on each kind answering "which of these may this caller read?", for people, agents
and admins alike. It confirmed this far enough for artifacts, tables and memory. For metrics,
semantic relationships, plugins, skills, agents, people and groups: what is the rule, can it return a
set cheaply, and does it fail closed? A kind with no such rule is out of the record route until it
has one.

Also compose memory's rule with its SharePoint dependency check
(`src/sharepoint_access/dependencies.py`).

## Answer

**Six of the eight kinds can go on the record route, two of them only after some work. People and groups
should not be kinds at all.** Separately, links from an artifact's own data queries are real and free but
rare: 16 of 989 artifacts on the internal instance. That corrects ticket 02, which leaned on them.

### What was read and run

Read on `origin/main` at `6bca395f56`: `src/rbac.py` (`get_accessible_tables`, `get_accessible_ids`);
`app/api/metrics.py`; `app/api/semantic_models.py`; `src/marketplace_filter.py`; `src/skill_catalog.py`;
`app/api/store.py`; `app/api/agents_builder_shared.py`; `src/repositories/agents_pg.py`;
`app/api/_people_search.py`; `app/api/users.py`; `app/api/access.py`; `app/api/sharing.py`;
`src/corporate_memory/delivery.py`; `src/artifacts/queries.py`; `src/artifacts/live_data.py`;
`src/artifacts/links.py`; `docs/artifacts.md` (Summaries and keywords). The code was read in the
sections the rules live in, not end to end.

Run on the internal instance, as profile `internal`, reads and counts only: `artifact list` (paged,
`--view instance`), `artifact list --live`, `artifact facets`, `memory items list`. Nothing was timed.

### Per kind

| Kind | The rule today | Gives a set? | Record route |
|---|---|---|---|
| Table | `get_accessible_tables`: the caller's stack, `None` for an admin, the live intersection for an agent. | Yes. | **In.** Table-level only, since policies do not reach the graph. |
| Metric | No grant of its own. Readable when every table it names is readable; an unresolved name hides it (`_first_inaccessible_table`). A metric naming no table is open to everyone. | No. It loops, with one registry lookup per table name. | **In**, with a batch helper. |
| Semantic relationship | The model's rule, `_can_read_model`: a grant on the model or a linked package; admins pass; an unlinked model is admin-only. | No, per row. | **In**, but require the model **and** the tables at both ends, since a model's rule does not imply table access. |
| Plugin | `resolve_allowed_plugins`: grants only, and no admin shortcut. Hidden when switched off. | Yes. Its cost is unknown. | **In.** This is the case ticket 01's condition 5 guards. |
| Skill | Two sources. A plugin's skills follow the plugin. A Store item's rule sits inline in the `list_entities` route (approved, granted or owned). `skill_catalog.existing_skills` checks no caller and **must not** be used as a reader. | Plugin: yes. Store: no. | **Plugin skills in. Store items** after the rule moves out of the route. |
| Agent | The owner (`agents_repo.list_for_user`) plus group grants (`_granted_agent_ids`, which returns nothing on an error). | Not as one function. | **In**, once composed. |
| Memory | `audience_for` plus `admits`: active, the scope admits the caller, and a granted domain. `sharepoint_readable` applies in document mode. | No, per item. | **In.** Organisational scopes only (ticket 06). `admits` also honours a person's dismissal, so dismissing an item would hide its claims from them; that errs towards hiding. |
| Artifact | `reachable_ids_for_user` covers people, but not admins or agents. `effective_level` is the full rule. | Yes, once composed. | **In** (ticket 01). Timed in ticket 12. |
| Person | **No list rule exists.** Any signed-in caller can search, with a 2 to 64 character query, 10 results and 30 searches a minute, active human accounts only. `GET /api/users` is admin-only. | No, and deliberately not. | **Not a kind.** A person entity would turn a rate-limited lookup into a browsable directory. |
| Group | Listing and members are admin-only (`/api/admin/groups`). `/api/sharing/groups` shows a caller's own memberships. | Own memberships only. | **Not a kind.** No rule lets a non-admin see who is in a group. |

### People and teams can still appear

A person can be named through an object the caller can already read: an artifact's list row already
returns its owner's name. Ticket 01's condition 3 gives this behaviour without a new rule, because that
name is tied to that object's anchor. The same applies to a team named as a metric's or a domain's owner,
if such a record exists. This was not checked further.

This changes the starting ontology. "Person" and "team" can be core entity types, but they get no anchors
and no membership edges. See ticket 03.

### Failing closed

Metrics, artifact table resolution and agent grants fail closed in the code I read. For the others, I did
not check what happens on an error, so ticket 01's condition 2 has to hold in the wrapper rather than rely
on each rule.

### How far artifact-to-table links go

**The mechanism is good.** A version's query manifest names its tables. `_query_table_ids` returns pinned
tables for metric and certified queries, and otherwise parses the SQL with `resolve_table_dependencies`,
raising when a reference cannot be resolved. There is no LLM and no author trust. `Manifest.metric_usage`
gives artifact-to-metric links in the same way.

**The coverage is small.** On the internal instance:

| Artifacts, all 989 (`--view instance`) | Count |
|---|---|
| With live data, so with queries at all | **16** (9 shared, 7 viewer) |
| No queries | 973 |
| Created through an agent profile (`created_by_agent_id`) | 2 |
| With author-supplied keywords and topics | 860 |
| Owners | 38 |

Of the 782 artifacts this profile can read, 595 are tagged as migrated from Confluence and 413 as
postmortems. I did not count queries or tables inside the 16, because `artifact data` may refresh results.

So query links give a clean, high-trust edge for about 1.6% of artifacts on this instance. Other instances
may differ. It also means a number pasted into a static artifact has no link, and nothing records what a
session queried before publishing it.

**Security wrinkle.** A shared-mode artifact's reader may not hold the table it reads. So the edge's evidence
can be the artifact's anchor, but the table's **name** must not gain provenance from it. Such a reader sees
the edge with an opaque id, which spec §4 already allows. I did not read whether the artifact data route
already shows table names to that reader; if it does, this is stricter than today, which is the safe way round.

### Other free signals on artifacts

- **Owner and agent:** on every row, and already readable.
- **Links between artifacts:** `artifact_links` holds `reference` and `related` rows, and
  `referenced_artifact_ids` finds references in text. I did not count them.
- **Keywords:** the publish API already takes optional `keywords`, up to 20 of up to 40 characters, used as
  public tags. 860 of 989 have them. Matching a keyword against an entity list, then requiring it in the text,
  would give "about" links with no new tokens. This is the closest existing thing to Jordan's "publish its
  entities", and it also reaches artifacts that were not published by an agent. **Untested:** I did not look at
  keyword quality, and these are author-supplied, so ticket 02's limits apply. Worth a prototype if ticket 07
  shows artifact questions matter.

### What this changes elsewhere

- **The declared route has less to work with than the brief assumed.** Only 2 of 989 artifacts came through
  an agent profile. That undercounts AI-written work, since a person's own Claude Code publishes as the
  person. Still, the 595 migrated artifacts will never fire a publish hook, so reaching them takes a backfill
  or extraction.
- **Memory:** `memory_items.entities` exists and capture's prompt asks for entities, so that entry may cost
  nothing extra. `memory items list` does not return the field, and I did not check how often it is filled on
  items, so this is unproven.

### What this ticket did not settle

- Cost of the plugin, metric and memory readers. Only the artifact reader was timed.
- Whether the readers keep up with an agent's intersection for every kind. This was read for tables, artifacts,
  plugins and memory.
