# Issue comment formatting — the dialect, and the renderer's half of it

How a formatted comment survives the trip between a customer's support
tracker and the issue thread on `/me/issues` and `/admin/issues`, and what
this repo owes that contract.

**Scope.** This document pins the dialect and specifies the renderer
(`app/web/static/js/issue_markdown.js`). The comment *editor* — a rich view
over the same markdown document, so that a reporter can write one of these
constructs without knowing what markdown is — is a separate change and does
not widen the table below by one row. Attachments shipped separately again, and changed
exactly one row: an image renders when this instance minted its URL, and
every other image URL still renders as its own source text, which is what the
renderer does with everything it declines.

**Since 2026-10-07 the thread is React** (#3600), and this document's
renderer half describes `issue_markdown.js`, which now renders session
transcripts and artifact pages only. Bodies on `/me/issues` and
`/admin/issues` render through `IssueMarkdown`
(`web/src/features/issues/IssueMarkdown.tsx`): the design system's `Markdown`
(react-markdown with GFM) plus two issue-only rules. A single newline is a
line break and a blank line a paragraph, which keeps the reporter's Enter and
a support reply's hard break visible; and a `mermaid`, `flint` or
`flint-chart` fence and an inline `icon:<name>` stay code. The tier 1 table
still holds, with CommonMark's own answers where the list under "What the
renderer does that CommonMark does not" differs: a heading renders at its
level, backslash escapes work, a quote takes lazy continuation lines, a task
item is a disabled checkbox, a bare URL is a link, a `javascript:`, `data:` or
`vbscript:` destination becomes an anchor with an empty `href`, a
protocol-relative `//host` destination is an ordinary link to that host, and
an image renders for any URL, not only a minted attachment. `web/src/features/issues/IssueMarkdown.test.tsx` is
the renderer's half of the contract for the thread;
`tests/test_issue_markdown_rendering.py` stays the check for
`issue_markdown.js`.

## Why a table rather than a feature list

The dialect was defined **twice, implicitly** — once by this renderer's
parser, once by the emitter that turns a support agent's reply into the
markdown this repo receives — with nothing asserting the two agreed. So a
reporter typing `## Steps` saw literal hashes in their own thread while the
agent saw a heading, and a checklist synced back the other way arrived as
bullets with a stray `[ ]` glued to every row.

Naming the constructs in one place is what stops that recurring. The table
below is the contract. The renderer is held to its half by
`tests/test_issue_markdown_rendering.py` — one fixture per construct,
markdown in, rendered DOM out — and the emitter is held to the other half by
its own suite in the repo that owns it. Neither side asserts anything about
the other's code; they assert against the same table.

## Tier 1 — renders richly

| Construct | Markdown | Renders as |
| --- | --- | --- |
| paragraph | `text` | `<p>` |
| bold | `**x**` | `<strong>` |
| italic | `*x*` / `_x_` | `<em>` |
| strikethrough | `~~x~~` | `<del>` |
| inline code | `` `x` `` | `<code>` |
| link | `[x](https://…)` | `<a target="_blank" rel="noopener noreferrer">` |
| code block | fenced, ``` or `~~~` | `<pre><code>` |
| bullet list | `- x` | `<ul><li>` |
| ordered list | `1. x` | `<ol><li>`, `start` honoured |
| nested list | indented | nested, capped at 8 levels |
| heading | `#` … `######` | `<h4>`, **one visual step for every level** |
| blockquote | `> x` | `<blockquote>` |
| horizontal rule | `---`, `***`, `___` | `<hr>` |
| table | GFM pipe table | `<table>` inside a horizontal scroller |
| task list | `- [ ] x` / `- [x] x` | `<li>` with a **non-interactive** mark |
| image | `![x](url)` | an `<img>` when this instance minted the URL, otherwise its own source text — see below |

**Image is tier 1 in the contract, and the refusal lifted only for what this
instance minted.** A same-origin `/api/issues/<id>/attachments/<id>` path is
a file that came with a support comment, which this instance fetched once and
now serves itself; that renders as a picture. Every other image URL keeps its
source text. Downgrading one to a link would invent a destination the reader
never asked to visit, and rendering an arbitrary remote image in a body
written by whoever can reach the customer's tracker is a tracking pixel that
reports the reporter's IP and the moment they opened the thread — an image
loads with no click, which is the whole asymmetry with links. The allowlist
is the URL **shape** rather than a host, because a host test would still
admit any other image on this instance's own origin. A file that is not an
image is offered as a download and never typed inline.

## Tier 2 — degrades deliberately, and the degradation is the contract

These arrive already spelled as tier 1 constructs, so the renderer has
nothing special to do. They are listed because the degradation is a decision
somebody has to be able to look up, not an accident.

| From the tracker | Arrives as | Why not more |
| --- | --- | --- |
| panel (info/warning/note) | blockquote led by a bold label | a panel is a box, and a box inside a comment card reads as a second card |
| status lozenge | inline code | |
| mention | plain text, the display name | there is no user map, and minting a link to a tracker account the customer cannot open is worse than text |
| date | plain text | markdown has no spelling for it |
| decision item | list item | |
| expand / nested expand | heading plus its content | a disclosure inside a drawer that is itself a disclosure is one too many |
| block / embed / inline card | link | |
| layout columns | flattened to blocks | a drawer has one column |

## Tier 3 — lost, and the loss is recorded rather than fixed

underline, text colour, background colour, subscript, superscript.

Markdown has no spelling for any of them, so carrying them would mean
inventing syntax only this system understands — a second dialect, arriving by
the back door. An agent who underlines a word means "this matters", and bold
already says that.

## What the renderer does that CommonMark does not

Each of these is a decision, and each is pinned by a test.

- **A heading is one visual step.** `#` and `######` build the same `<h4>`.
  An h1 at page scale inside a comment card is absurd, and the level the
  agent picked carries nothing the reporter needs. `h4` is also the right
  document outline: the drawer is `h2` (report title) then `h3` (Comments).
- **Setext headings are not recognised.** `Steps` over `---` renders as a
  paragraph followed by a rule, because `---` is read as the thematic break
  it also is. The emitter writes ATX headings, so this shape only arrives
  from someone typing it by hand, and a rule under the words is close enough
  to what they drew.
- **A task-list glyph is a mark, never a checkbox.** Ticking one here would
  reach nothing — there is no write path back to the tracker — and a
  disabled control that looks clickable is a worse lie than a glyph that
  never did. It carries `role="img"` and a label so a screen reader says
  "done" rather than "ballot box".
- **A blockquote has no lazy continuation.** Every line carries its own `>`.
- **A table is scrolled, not shrunk**, and GFM's alignment colons are parsed
  only far enough to recognise the delimiter row. A column that is not
  right-aligned loses no information, and a per-cell `style` attribute on
  tracker-authored content is a door this file does not open.
- **There are no backslash escapes**, so a `|` inside a table cell splits it
  and backticks do not rescue it. Backticks remain the escape hatch for
  everything inline. Nothing on the page says so: the hint line under the
  reply box was removed once the toolbar named the same constructs, and the
  glob warning it carried had an example, `*.csv` beside `**/`, that loses
  no asterisks in CommonMark or here.
- **Indentation inside a paragraph is kept verbatim.** The container is
  `white-space: pre-wrap`, and the most common thing in a bug report is a
  pasted traceback, YAML or log whose shape IS the information — flattening
  it would make markdown a downgrade from the plain text it replaced. The
  consequence is that there are no four-space indented code blocks: an
  indented line is prose that happens to be indented. A fenced block is the
  only code block.
- **A link's destination goes through an allowlist.** `http`, `https` and
  `mailto` build an anchor; a relative path or a fragment does too, since it
  stays inside the instance. Anything else — `javascript:`, `data:`,
  `vbscript:`, a protocol-relative `//host` — yields no anchor at all and
  the source text stands where the link would have been, so the reader can
  see exactly what was written. A comment body is written by whoever can
  reach the customer's tracker, which is what makes this a contract term and
  not an implementation detail.
- **An inline construct is chased at most 1 000 characters.** A link whose
  label or destination runs past that, or emphasis spanning more than a
  thousand characters, renders as its own source text. CommonMark caps a
  link label at 999 for the same reason: without the bound, a body of
  nothing but opening delimiters is quadratic, and a body arriving from a
  tracker is not bounded by the reply box's 8 000-character cap.
- **Nesting is capped at 8 levels**, lists and blockquotes sharing the
  budget, because the parser recurses per level and a comment from an
  external tracker is not bounded by the reply box's 8 000-character cap.
  Past the cap the deeper lines render as the text they are.

## What must not happen

- **No `innerHTML`, ever.** The renderer parses to an AST of plain objects
  and builds nodes with `createElement`, so there is no HTML string and no
  sanitizer blocklist that could be incomplete. This is not a style
  preference: the chat sanitizer in this same product admitted a SMIL
  bypass, and this page's input is the worst in it — a comment synced from a
  customer's own tracker, written by whoever can reach it.
  `tests/test_issue_markdown_rendering.py` asserts the string never appears.
- **No second renderer and no second dialect.** Both halves of the thread —
  the reporter's report, the reporter's comment, the agent's reply — go
  through one file. Rendering only support's replies would leave one thread
  disagreeing with itself about what its own words mean.
- **Every scan stays bounded.** A body arriving from a tracker is not
  bounded by the reply box's cap, and three separate constructs here have
  already been quadratic or cubic on input someone else chose.
