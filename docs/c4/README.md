# C4 model and code map

A [C4](https://c4model.com/) model of Agnes in
[Structurizr DSL](https://docs.structurizr.com/dsl), and the map of its source:
**every source file belongs to exactly one element of the model.** The model is
the source of truth; everything else here is generated from it.

| Read | For |
|---|---|
| [`CODEMAP.md`](CODEMAP.md) | every container and component: what it does, its code globs, what it uses and what uses it |
| [`DIAGRAMS.md`](DIAGRAMS.md) | the same as Mermaid diagrams, which GitHub renders, so a pull request that changes the model shows the change |
| [`../diagrams/agnes-c4-*.svg`](../diagrams/) | the five figures in [`ARCHITECTURE.md`](../../ARCHITECTURE.md), rendered by the real Structurizr parser |

## Finding your way

```bash
python3 scripts/c4.py where src/orchestrator.py     # which element owns a file, what it talks to
python3 scripts/c4.py where connectors/databricks   # which elements own the files under a directory
python3 scripts/c4.py where apiQuery                # describe an element by id
python3 scripts/c4.py diff                          # what this branch changes in the model, as Markdown
python3 scripts/c4.py check                         # lint, code ownership, generated files up to date
python3 scripts/c4.py generate                      # rewrite CODEMAP.md and DIAGRAMS.md
```

Before changing a component, read its entry with `where`: the description names
the property the component must keep, and *used by* lists what a change reaches.

## When the code changes

`check` runs in CI on every pull request (`tests/test_c4_model.py`); reviewers
check what it cannot see.

| You | Update |
|---|---|
| add a file under a directory a glob already owns | nothing; `check` passes |
| add a file no glob owns, or a new module | a glob in the `code` of the component it belongs to, or a new component |
| rename or delete a file an exact glob names | that glob (`check` reports it as owning no file) |
| add a capability with its own entry point | a component, in the container whose process runs it, with its relationships |
| make a component call another component, a datastore or an outside system | a relationship |
| add a process, a sidecar or a datastore | a container in `l2/containers.dsl` |
| talk to a new outside system | a software system in `model/external-systems.dsl`, plus an L1 relationship |
| change what a component does | its description |

Then run `python3 scripts/c4.py generate` and commit the DSL together with
`CODEMAP.md` and `DIAGRAMS.md`. Re-render the SVGs only when a figure view
changes: `scripts/dev/render_c4.sh` (needs Docker or Podman).

## Rules

**Code ownership.** The workspace declares what must be covered:
`codeRoots` (directories) and `codeExclude` (tests and test tooling). Every file
under a root that no exclude matches — tracked, or untracked and not ignored —
must be owned by exactly one element. `tests/test_c4_model.py` pins the six
roots and the approved excludes, so narrowing the perimeter is a visible change
to that test, never a silent edit of the workspace:

- A component's `code` property lists its globs, separated by spaces. A
  container with no components may carry `code` itself; people and software
  systems never do. Every component has `code`.
- `*` matches within one path segment, `**` any depth (`a/**` is everything
  below `a`, `**/x` is `x` at any depth), `?` one character. Character classes
  and braces are refused: list the paths instead.
- When globs of several elements match a file, **the most specific glob wins**:
  the one with the longest literal part before its first wildcard, an exact path
  beating any wildcard. `app/web/static/js/chat*.js` carves the chat client out
  of `app/web/static/**`. Equally specific globs of two elements are an error.
- Every glob owns at least one file, so a deleted or renamed file cannot leave a
  stale glob behind. A glob may point outside the roots (`migrations/**`,
  `Caddyfile`); it is then optional, but still checked.

**Placement.** One image runs every role, so a library under `src/` belongs to
the container whose process mainly runs it, and the other users reach it through
relationships. All repositories are one component next to the factory: the table
family is in the file name.

**Relationships say what crosses the line**, and the technology says how:

| Technology | Means |
|---|---|
| `in-process` | the source's process runs the target's code itself; across containers this is shared code, not a network call |
| `job queue` | the source queues a job the target runs (the jobs table) |
| `SQL`, `Redis`, `S3`, `File`, `DuckDB`, `git` | the store or transport |
| `HTTP`, `HTTPS`, `WebSocket`, `SSE`, `stdio`, `Docker socket`, … | a network or process boundary |

CLI and SPA components point at the server component that serves the endpoint
family they call, not only at Caddy, so a change to an endpoint shows its
clients.

**Implied relationships are off** (`!impliedRelationships false`). Each level
states its own relationships in the words that level's reader needs; otherwise
Structurizr rolls a component's sentence up to its container and its system.

**The model is idealized.** It shows every data source, identity provider and
model provider Agnes supports; one instance connects a subset.

## Views

`views/views.dsl` declares the five figures (`agnes-c4-*`). The context and
container views include everything; the three component figures list their
elements explicitly, so they stay readable as the model grows. Cloud vendors are
excluded from the container figure: every container depends on the cloud it runs
in, and they appear at L1.

The code-map diagrams in `DIAGRAMS.md` are derived, not declared: one per
container, or one per group of a grouped container, with every element its
components have a relationship with. They exist only as Mermaid; the authoritative
compile stays `render_c4.sh`.

To browse the model interactively:

```bash
docker run -it --rm -p 8080:8080 \
    -v "$PWD/docs/c4:/usr/local/structurizr" structurizr/structurizr local
```

## DSL subset

`scripts/c4.py` reads the subset this model uses, one statement per line, and
fails with file and line on anything else: `workspace`, `model`, `views`,
`styles` (skipped), `properties`, `!include`, `!impliedRelationships`, `person`,
`softwareSystem`, `container`, `component` (always with an identifier), `group`
(not nested), `tags`, relationships `a -> b "label" "technology"`, and
`systemContext`, `container` and `component` views with `include` and `exclude`
of `*`, identifiers, `"element.tag==X"` and `"element.group==X"`, and
`autoLayout`. Strings carry no double quotes. Definitions come before the
relationships that use them, which is why every relationship file is included
at the end of `model/model.dsl`.

## Layout

```
docs/c4/
  workspace.dsl                    root: coverage properties, includes
  model/model.dsl                  people, the two software systems, the includes
  model/external-systems.dsl       everything Agnes talks to but does not run
  model/relationships.dsl          L1 and L2 relationships
  l2/containers.dsl                Agnes containers; components come from l3/<container>/
  l2/workstation.dsl               the analyst workstation's containers
  l3/<container>/components.dsl    components, grouped, each with its code
  l3/<container>/relationships.dsl relationships whose source is a component there
  views/views.dsl                  the five figures and the styles
  CODEMAP.md, DIAGRAMS.md          generated by scripts/c4.py generate
```

No level 4: the repository already is the code diagram, and `where` points into
it. [`docs/architecture.md`](../architecture.md) is the module-level prose
reference. `scripts/`, `infra/`, `migrations/` and `config/` are outside the
coverage roots; a glob may still name them.
