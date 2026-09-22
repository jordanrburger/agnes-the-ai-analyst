# The issue comment box — a rich view over a markdown document

What a reporter (and a support agent, on the admin queue) is given to write a
formatted reply with, on `/me/issues` and `/admin/issues`.

**Scope.** The read side — which constructs render, and how — is the dialect
`app/web/static/js/issue_markdown.js` implements, and this document does not
widen it by a single row. Attachments are a separate piece again: there is no
path to upload one from this box today.

**Merge order.** The toolbar offers Quote, and the editor hides a heading's
`#` and a quote's `>` while the caret is elsewhere. Those constructs become
renderer tier 1 only when the renderer change lands — before it, a reply
typed with the Quote button reads correctly to the writer and arrives at the
reporter as a line beginning with a greater-than sign. **The renderer change
merges first.**

## The shape

**A rich view over a markdown document, not a rich document serialised to
markdown.** The text in the box **is** the string that `POST
/api/issues/{id}/comments` receives. The editor styles it in place: bold
renders bold, a heading renders larger, code renders monospaced, and the
markers are hidden while the caret is somewhere else. They are still in the
document — a reporter who has never seen markdown never meets them, and one
who has can put the caret in and edit them directly.

There is no second schema and no serialiser, which is what makes this
compatible with the one-dialect rule rather than an exception to it. Nothing
here has to be kept in step with the renderer, because there is nothing here
that holds an opinion about what a construct means.

It also keeps the page's security posture. A rich-text `contenteditable`
would put HTML back on the one page built to have none: paste is HTML, and
the only way to make that paste safe is the sanitizer blocklist this feature
deliberately abandoned. CodeMirror's editing surface is a `contenteditable`
too, and that is not the same thing — it holds plain text, reads
`text/plain` off the clipboard itself, and never produces an HTML string for
anything.

## CodeMirror 6, committed as a prebuilt artifact

`@codemirror/lang-markdown` — on its **GFM** base, not plain CommonMark;
`markdown()` defaults to the latter, under which `~~struck~~` is ordinary
text, so the box would show tildes for a construct the thread renders as
strikethrough — plus a decoration plugin that hides the markers when the
caret leaves the span. CodeMirror 5 was the alternative and was
rejected: its markdown mode can style the delimiters but not remove them,
and it is a feature-frozen 2021 library to put a new customer-facing surface
on.

**This does not introduce a build step, and the distinction matters.**
`static/vendor/LICENSES.md` says those files are committed verbatim with no
build step "so the cloud-chat web UI works on a fresh deployment without an
offline asset pipeline", and a committed bundle satisfies that in full: no
`package.json` in the repo, nothing to install on deploy, nothing in CI,
nothing for an on-prem host to run. The bundler runs once, on the machine of
whoever upgrades CodeMirror. What changes is one line of provenance — a
reproducible command (`scripts/vendor/codemirror/build.sh`) in place of a
CDN URL — and a test asserting the committed bundle is what that command
produces, so the recipe cannot rot.

Vendored, **never CDN-loaded**: `on-prem-deployment.md` supports hosts with
no egress.

**Lazy-loaded**, like `mermaid.min.js` and `html-to-image.min.js` before it.
The bundle is ~490 KB and the two pages it serves load none of it to show a
list of reports; the script is injected the first time a drawer with a reply
box opens. A reader who never opens one never downloads it.

## The toolbar

Bold, italic, inline code, link, bullet list, numbered list, quote, code
block. Icons come from the vendored Lucide sprite (`src/chat_icons.py` is the
canonical name list; the six new ones are chrome, so they join
`CHROME_ICON_NAMES` and are never offered to the model). Each button wraps
the selection or drops in a sample and selects it; `Cmd/Ctrl+B`, `I` and `K`
do the same.

**No heading button and no table button.** A reporter writing a support reply
needs neither, the renderer accepting a construct is not a reason to offer
it, and eight buttons is already a toolbar rather than a hint.

The editing rules are pure functions over the document string, which is what
makes them testable in node on a machine with no browser — this repo carries
no jsdom and CodeMirror needs a real one, so anything that can only be
exercised through a live `EditorView` is untestable here. Keeping the rules
out of the view leaves almost nothing in that category.

## Two things it must not lose

- **The length cap.** The textarea carries `maxlength="8000"` and an editor
  does not honour it, so the cap is read off that attribute — one number, in
  one place — and enforced by a transaction filter, with a visible counter
  beside the toolbar. A transaction that would take the document past the cap
  is cancelled whole rather than clamped: a paste that silently loses its
  tail is worse than one that is refused, and the counter flashes so the
  refusal is something the reporter can see and act on.
- **The degraded path.** `issue_pages.js` already falls back to plain text
  when `issue_markdown.js` is missing. The editor takes the same posture: if
  the bundle 404s, or answers 200 with something that defines no global, or
  the mount throws, the plain textarea and its hint stay exactly as they are
  and the toolbar is never built. Because the toolbar is built by the editor
  rather than by the template, that is structural rather than a branch
  someone has to remember. A reply is never blocked by a decoration.

## The seam with `issue_pages.js`

The textarea stays the model. CodeMirror mounts next to it and mirrors every
keystroke back into `textarea.value` — but the submit path does **not** trust
that mirror. Reading, writing and focusing all go through the bridge
(`commentValue` / `setCommentValue` / `focusCommentBox`); the report-id
pinning, the generation guard and the reply-count bump are untouched.

**Reading went through the mirror in the first version of this and that was
wrong.** It made one update listener the only thing between what the reporter
typed and what the tracker received: if it threw or mis-gated `docChanged`,
the box showed the reply on screen and posted whatever the hidden textarea
last held, silently. Progressive enhancement does not cover that, because it
covers the bundle failing to MOUNT, not a mounted editor whose listener is
broken. `getValue` reads `view.state`, so a stale mirror costs a wrong
character counter instead of a comment.

The invariant worth stating is the rule rather than the symptom: nothing
outside those three touches that element's `.value`.

Clearing the box on a drawer open replaces the whole editor **state**, not
just the document. The view outlives the drawer and the drawer is reopened
for a different report, so a plain change transaction left the previous
report's draft one `Cmd/Ctrl+Z` away inside the next report's reply box — and
one click from being posted to it. Resetting the state resets the undo
history with it, which makes "a new report is a new editing session"
structural rather than remembered.

The mount is built the same way round, and for the same reason: the
`EditorView` is constructed into a detached node and the textarea is hidden
only once it exists. Hidden first, a constructor that threw would leave a
toolbar of dead buttons over a reply box that was no longer there — the exact
opposite of what the degraded path promises.
