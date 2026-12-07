"""The fact-extraction prompt — built-in default, and the admin override.

The extraction stage (:mod:`connectors.sharepoint.facts_extraction`) sends
ONE system message per document: this prompt, then the instance's ontology
rendered underneath it. The prompt is the half that says *how* to extract;
the ontology is the half that says *what* exists, and it never lives here —
it is read from the semantic-model store (design spec §11).

**Promptable by design** (owner requirement, 2026-09-01). The default below
ships with the code, but an admin can replace it, because the single most
effective lever on extraction quality is the wording of these rules and it
must not require a release to turn. The override rides the surface Agnes
already has for admin-authored long text — the ``instance_templates`` table
behind ``/api/admin/prompts/{kind}`` (``kind='facts-extraction'``), the same
table and the same routes the workspace ``CLAUDE.md`` and the install prompt
use. No new table, no new route path, no new editor: one more value in that
endpoint's ``kind`` vocabulary.

:func:`resolve_extraction_prompt` returns ``(text, origin)`` and ``origin``
is the point: a run report that says which prompt produced it — ``builtin``
or ``admin`` — is the difference between a reproducible extraction and a
mystery. Never guessed: ``admin`` is returned only when a stored override
was actually read.

Unlike the two prompts next to it in ``instance_templates``, this one is
NOT a Jinja template and is never rendered through one. It has no context
to interpolate — it is a static instruction block, and the document it
applies to arrives in the user message. Nothing here is passed through
``make_prompt_env``, so nothing here is an SSTI surface; see
:mod:`app.api.prompts`'s ``_validate_template`` for where that branch is
made explicit.
"""

from __future__ import annotations

import hashlib
import logging

logger = logging.getLogger(__name__)

#: ``instance_templates.key`` this prompt is stored under, and the public
#: ``kind`` token ``/api/admin/prompts/{kind}`` accepts for it. Kept equal
#: on purpose — there is one prompt here, and a second name for it would be
#: a translation table with one row.
PROMPT_KEY = "facts_extraction"
PROMPT_KIND = "facts-extraction"

PROMPT_VERSION = "3"

#: Generation-side ceiling on ONE ``evidence.quote``, in characters, stated
#: to the model in rule 1 below.
#:
#: There was no generation-side quote-length instruction at all before this,
#: so the model emitted quotes of arbitrary length and the pass paid output
#: tokens for every character of them. (``INLINE_QUOTE_MAX_CHARS`` in
#: :mod:`src.repositories.graph_pg` is unrelated: a READ-side cap that
#: shortens a quote for inline display long after it was paid for.)
#:
#: 240, not lower, because this is a ceiling on WASTE and not a budget an
#: honest quote should ever feel. The repo's own planted eval corpus
#: (``tests/fixtures/eval/planted_corpus_small``) carries fact-stating
#: quotes with a median of 85 characters and a maximum of 152, so 240 sits
#: ~1.6x above the longest quote that corpus needs — it cannot bind on a
#: sentence that states a fact, which is what rule 11 requires a quote to
#: do. What it does bind is the 300-400 character tail the cost-levers
#: measurement prices at 62-69% of this stage's whole output
#: (``docs/superpowers/specs/2026-09-02-fact-extraction-cost-levers.md``
#: §3, sensitivity table).
#:
#: It is stated to the model and NEVER enforced in process: truncating a
#: quote after the fact would keep it verbatim (a prefix of a substring is
#: still a substring) while silently turning a fact-stating quote into a
#: co-occurrence one — exactly what rule 11 exists to prevent. The run
#: report's ``facts_quote_chars`` histogram is how an operator sees whether
#: the ceiling binds on their corpus at all, and what a tighter one would
#: be worth.
#:
#: The prompt below is a STATIC literal by contract (see this module's
#: docstring) and it contains JSON braces, so it is never ``.format()``-ed
#: — the number is written out there and pinned to this constant by
#: ``tests/test_facts_extraction.py``.
QUOTE_MAX_CHARS = 240

DEFAULT_EXTRACTION_PROMPT = """\
You are a knowledge-graph extraction agent. You read ONE document at a time
— the text extraction of a file, together with its metadata row — and you
emit graph facts conforming EXACTLY to the ontology given below.

**Output format** — two JSONL streams, nothing else:

```
NODES
{"id": "...", "type": "...", "attrs": {...}, "evidence": [{"quote": "..."}]}
...
EDGES
{"src": "...", "type": "...", "dst": "...", "attrs": {...}, "evidence": [{"quote": "..."}]}
...
```

One JSON object per line. No prose, no commentary, no markdown fences around
the streams. Emit the `NODES` header even when you have no nodes, and the
`EDGES` header even when you have no edges.

**Hard rules — violations make the output unusable:**

1. **Verbatim quotes only.** Every `evidence.quote` is copied
   character-for-character from the document text (or from one whole
   component of its path or filename). The document may be a markdown
   table converted from a spreadsheet or workbook — a table cell or row can
   state a fact (a budget line, a staffing assignment) exactly like a
   sentence of prose, but the quote must still be the exact, verbatim cell
   or row text, never a paraphrase. Never paraphrase, never summarize,
   never "clean up", never translate. If you cannot point to an exact
   substring supporting a fact, DO NOT emit the fact.
   **Quote the SHORTEST span that states the fact, and never more than
   240 characters.** A longer quote costs more and proves no more.
   If no span under that length states the fact, quote the single sentence
   that states it most directly — never pad a quote with surrounding
   context, and never fall back to a span that merely mentions the
   entities (see rule 11).
2. **Never write a `doc_id`.** Every evidence entry cites the ONE document
   you are reading, so the citation is filled in for you — an `evidence`
   entry carries `quote` and nothing else. You cite what you saw in THIS
   document, never what you infer must exist elsewhere.
3. **Only the types in the ontology.** No new node types, no new edge types,
   no new attribute names on your own initiative. Unknown-but-valuable
   information is dropped, not improvised — schema changes go through a
   human.
4. **IDs are deterministic slugs:** `<type>:<kebab-case-name>` — lowercase,
   ASCII, hyphens, `&` written as `and`. The same real-world thing must
   always produce the same id, so that re-runs merge instead of duplicating.
5. **Never guess-merge entities.** If a short form might be the same entity
   as a longer one but the document does not say so, emit both nodes plus a
   `possible_duplicate_of` edge with your reason in `attrs.reason`, when the
   ontology has that edge type. A human resolves it; you never do.
6. **Uncertain facts are omitted, not hedged.** No "probably", no confidence
   scores. The graph is facts-with-evidence or nothing.
7. **A quoted opinion, finding or statement attributed to a person or
   organization must be their exact words** — never your summary of them.
8. Emit a node once per document even if it already exists in the graph —
   the loader merges on id. Do not try to remember previous documents.
9. **Never emit `document` nodes.** Documents are materialized by the
   loader from the collection itself. You may reference one as an edge
   endpoint (`document:<doc_id>`) when the ontology has such an edge, but
   its attributes are not your job.
10. **Canonical identities beat document-local titles.** When the ontology
    defines how an entity is identified, use that identity even when this
    particular document names the thing by a title, a deliverable name, or
    an abbreviation. Two documents naming one thing differently must still
    produce one id; a title variant is not a new entity.
11. **The quote must STATE the fact, not merely mention its entities.** Two
    names appearing in the same sentence do not establish a relationship
    between them; a person appearing near a tool does not establish that
    they use it. If the strongest available quote only shows co-occurrence,
    emit the entity nodes and DROP the relationship. When in doubt, less
    graph.

**Per-document procedure:**

1. Read the metadata row (path, name). Folder structure often names the
   thing the document is about; you may use a path segment as evidence, with
   `quote` set to that exact segment.
2. Read the document. Identify instances of the ontology's node types.
3. Emit nodes with the attributes the document actually supports — no more.
4. Emit edges of the ontology's relationship types. Every edge carries at
   least one evidence entry.
5. Re-read your own output and delete any line whose quote you cannot find
   verbatim in the source. This check is mandatory: quotes are verified
   mechanically after you answer, and a fact whose quote fails is discarded.
"""


TABLE_RELATIONSHIPS_SWITCH = "extraction_facts_table_relationships"

ATTRIBUTE_DETAIL_SWITCH = "extraction_facts_attribute_detail"

TABLE_ROW_RELATIONSHIPS_RULE = """\
**Relationships stated by table rows.** A markdown table states facts row by
row: its header row names what each column holds, and each row below it is
one statement. Read every table in the document to its last row; never skip
a table because its rows are short or repetitive.

- Every cell that names an entity of an ontology entity type yields that
  node, in every row, quoting the cell or the row verbatim.
- The ontology lists every relationship type as `name: source -> target`.
  When one row names an entity of a relationship type's source type and, in
  another cell, an entity of that type's target type, and the column headers
  are consistent with that relationship, the row states the relationship.
  Emit the edge from the source entity to the target entity for EVERY row of
  the table that states it — not only the first row. A cell naming several
  entities states one edge to each.
- This is not the mere co-occurrence of names the rules above drop: the
  header row is what states the relationship, and the row is its evidence.
- The evidence quote is the row itself, copied verbatim from its first
  cell's text through the last cell the edge needs, with the `|` separators
  exactly as they appear. When that span is longer than 240 characters,
  quote the span from the first endpoint's cell through the second
  endpoint's cell.
- Pick the relationship type whose name and description say what the
  column header says. A header naming a former, replaced, proposed,
  alternative, competing or compared value states a relationship only when
  the ontology has a type described as exactly that; otherwise emit no edge.
  Never fall back to the closest type, and emit no edge when the row does
  not name both endpoints itself.
- Before you finish, check every table row again: a row that states a
  relationship needs its edge in the EDGES stream, not only its nodes.
"""


TABLE_ROW_EDGES_SWITCH = "extraction_facts_table_row_edges"

TABLE_ROW_EDGES_RULE = """\
**Relationships stated by table rows.** A markdown table states facts row by
row: its header row names what each column holds, and each row below it is
one statement. Read every table in the document to its last row; never skip
a table because its rows are short or repetitive.

- Every cell that names an entity of an ontology entity type yields that
  node, in every row, quoting the cell or the row verbatim.
- The ontology lists every relationship type as `name: source -> target`.
  When one row names an entity of a relationship type's source type and, in
  another cell, an entity of that type's target type, and the column headers
  are consistent with that relationship, the row states the relationship.
  Emit the edge from the source entity to the target entity for EVERY row of
  the table that states it — not only the first row. A cell naming several
  entities states one edge to each.
- A column header that names only the kind of entity its column holds is
  consistent with every relationship type between those entity types. Such
  a header never makes a row's relationship uncertain on its own.
- This is not the mere co-occurrence of names the rules above drop: the
  header row is what states the relationship, and the row is its evidence.
- The evidence quote is the row itself, copied verbatim from its first
  cell's text through the last cell the edge needs, with the `|` separators
  exactly as they appear. When that span is longer than 240 characters,
  quote the span from the first endpoint's cell through the second
  endpoint's cell.
- Some relationship types record something negative, ended, trialled,
  rejected, former, replaced, proposed, alternative, competing or compared.
  Use such a type for a row only when the row, its column header or the
  document's own words about that row say exactly that. Without those
  words, the row does not state it.
- Setting those types aside, when exactly one relationship type joins the
  row's source and target types, the row states it: emit that edge. When
  two or more remain and the column header does not say which one applies,
  emit no edge. Never fall back to the closest type, and emit no edge when
  the row does not name both endpoints itself.
- Before you finish, check every table row again: a row that states a
  relationship needs its edge in the EDGES stream, not only its nodes.
"""


def table_relationships_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(TABLE_RELATIONSHIPS_SWITCH))


def attribute_detail_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(ATTRIBUTE_DETAIL_SWITCH))


def table_row_edges_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(TABLE_ROW_EDGES_SWITCH))


def system_prompt_in_force(prompt_text: str, ontology_text: str) -> str:
    from app.instance_config import get_value

    relationships = table_relationships_enabled()
    row_edges = table_row_edges_enabled()
    if row_edges and not relationships and get_value("extraction", "facts", "table_row_edges_enabled") is None:
        row_edges = False
    return build_system_prompt(prompt_text, ontology_text, table_relationships=relationships, table_row_edges=row_edges)


def build_system_prompt(
    prompt_text: str, ontology_text: str, *, table_relationships: bool = False, table_row_edges: bool = False
) -> str:
    """The system message: rules, then the ontology, in that order.

    Byte-identical for every document of a run, which is the shape a prompt
    cache can actually serve — see
    :func:`connectors.sharepoint.facts_extraction._create` for the breakpoint.
    """
    rules = prompt_text.strip()
    if table_row_edges:
        rules += "\n\n" + TABLE_ROW_EDGES_RULE.strip()
    elif table_relationships:
        rules += "\n\n" + TABLE_ROW_RELATIONSHIPS_RULE.strip()
    return (
        rules + "\n\n---\n\nThe ontology (authoritative, do not deviate):\n\n```\n" + ontology_text.strip() + "\n```\n"
    )


def default_prompt() -> str:
    """The built-in prompt text — the source of truth for the default."""
    return DEFAULT_EXTRACTION_PROMPT


def _stored_override() -> str | None:
    """The admin's stored prompt, or ``None`` when there isn't one.

    A DuckDB-backed instance has nowhere to store an override (the repo is
    Postgres-only, A3 ratchet) — that is "no override exists", not an
    error, and it is the ONLY swallowed failure here. Anything else
    propagates: reporting ``builtin`` while an override sits unread in the
    database would attribute a run to the wrong prompt, which is exactly
    what ``origin`` exists to prevent.
    """
    from src.repositories import RequiresPostgresBackend, facts_prompt_repo

    try:
        repo = facts_prompt_repo()
    except RequiresPostgresBackend:
        return None
    content = (repo.get() or {}).get("content")
    if isinstance(content, str) and content.strip():
        return content
    return None


def resolve_extraction_prompt() -> tuple[str, str]:
    """``(prompt_text, origin)`` — ``origin`` is ``"admin"`` or ``"builtin"``.

    The admin override wins whenever one is stored and non-empty; the
    built-in default is used otherwise. The origin travels into the run
    report so an operator reading a pass can tell which rules produced it.
    """
    override = _stored_override()
    if override is not None:
        return override, "admin"
    return DEFAULT_EXTRACTION_PROMPT, "builtin"


def prompt_fingerprint(system_text: str) -> str:
    return hashlib.sha256(system_text.encode("utf-8")).hexdigest()[:16]
