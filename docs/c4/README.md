# C4 model

A [C4](https://c4model.com/) model of Agnes in
[Structurizr DSL](https://docs.structurizr.com/dsl): the people, the software
systems, every container and its components, and the relationships between
them. The DSL is the source of truth; everything else here is generated from it.

| Read | For |
|---|---|
| [`MODEL.md`](MODEL.md) | every container and component: what it does, what it uses, what uses it |
| [`DIAGRAMS.md`](DIAGRAMS.md) | the same as Mermaid diagrams, which GitHub renders, so a pull request that changes the model shows the change |
| [`../diagrams/agnes-c4-*.svg`](../diagrams/) | the five figures in [`ARCHITECTURE.md`](../../ARCHITECTURE.md), rendered by the real Structurizr parser |

The model describes the architecture, not the files: it does not track which
source file belongs to which component. Component descriptions name the modules
and entry points that matter.

## Commands

```bash
python3 scripts/c4.py show wkOrchestrator     # what an element does, what it uses, what uses it
python3 scripts/c4.py diff                    # what this branch changes in the model, as Markdown
python3 scripts/c4.py diff --max-chars 30000  # the same, shortened to fit a review comment
python3 scripts/c4.py check                   # lint the model; MODEL.md and DIAGRAMS.md up to date
python3 scripts/c4.py generate                # rewrite MODEL.md and DIAGRAMS.md
```

## When the code changes

Before changing a component, read its entry in [`MODEL.md`](MODEL.md) or
`python3 scripts/c4.py show <id>`. A change that adds a component, a
relationship, a process, a datastore or an outside system updates the model in
the same PR. `check` runs in CI whenever `docs/c4/` or `scripts/c4.py` changes
(`tests/test_c4_model.py`); reviewers check that the model follows the code.

| You | Update |
|---|---|
| add a capability with its own entry point (a connector, a router family, a job family) | a component, in the container whose process runs it, with its relationships |
| make a component call another component, a datastore or an outside system | a relationship |
| add a process, a sidecar or a datastore | a container in `l2/containers.dsl` |
| talk to a new outside system | a software system in `model/external-systems.dsl`, plus an L1 relationship |
| change what a component does | its description |

Then run `python3 scripts/c4.py generate` and commit the DSL together with
`MODEL.md` and `DIAGRAMS.md`. Re-render the SVGs only when a figure view
changes what it shows: `scripts/dev/render_c4.sh` (needs Docker or Podman).

## Rules

**Placement.** One image runs every role, so a library under `src/` belongs to
the container whose process mainly runs it, and the other users reach it through
relationships. All repositories are one component next to the factory.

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
model provider Agnes supports; one instance connects a subset. Every runtime
destination in `docs/on-prem-deployment.md` Appendix A has an element, except
what only deployment and build tooling reaches: the container registry the
host's Docker pulls images from, and the npm and package-index fetches of the
sandbox image build. Ingress is drawn for the TLS deployment, where every client
reaches Agnes through Caddy; a plain-HTTP instance without the `tls` profile
exposes the app's port 8000 directly, which the Caddy description states rather
than every client relationship being drawn twice.

## Views

`views/views.dsl` declares the five figures (`agnes-c4-*`). The context and
container views include everything; the three component figures list their
elements explicitly, so they stay readable as the model grows. The container
figure excludes every external system (`element.tag==Vendor`, which every system
in `model/external-systems.dsl` carries): the context figure shows what Agnes
talks to, and the cloud each container runs in would otherwise sit next to every
box.

The component diagrams in `DIAGRAMS.md` are derived, not declared: one per
container, or one per group of a grouped container, with every element its
components have a relationship with. They exist only as Mermaid; the
authoritative compile stays `render_c4.sh`.

To browse the model interactively:

```bash
docker run -it --rm -p 8080:8080 \
    -v "$PWD/docs/c4:/usr/local/structurizr" structurizr/structurizr local
```

## DSL subset

`scripts/c4.py` reads the subset this model uses, one statement per line, and
fails with file and line on anything else: `workspace`, `model`, `views`,
`styles` (skipped), `properties`, `!include`, `!impliedRelationships false`, `person`,
`softwareSystem`, `container`, `component` (always with an identifier of
letters, digits, `_` and `-`), `group` (not nested), `tags`, relationships
`a -> b "label" "technology"`, and `systemContext`, `container` and `component`
views with `include` of `*`, identifiers, `"element.tag==X"` and
`"element.group==X"`, `exclude` of the same except `*` (Structurizr rejects
it), and `autoLayout` with an optional direction (`tb`, `bt`, `lr`, `rl`) and
integer separations. Strings carry no double quotes.
Definitions come before the relationships that use them, which is why every
relationship file is included at the end of `model/model.dsl`.

## Layout

```
docs/c4/
  workspace.dsl                    root
  model/model.dsl                  people, the two software systems, the includes
  model/external-systems.dsl       everything Agnes talks to but does not run
  model/relationships.dsl          L1 and L2 relationships
  l2/containers.dsl                Agnes containers; components come from l3/<container>/
  l2/workstation.dsl               the analyst workstation's containers
  l3/<container>/components.dsl    components, grouped
  l3/<container>/relationships.dsl relationships whose source is a component there
  views/views.dsl                  the five figures and the styles
  MODEL.md, DIAGRAMS.md            generated by scripts/c4.py generate
```

No level 4: the repository already is the code diagram.
[`docs/architecture.md`](../architecture.md) is the module-level prose
reference.
