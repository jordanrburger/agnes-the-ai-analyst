---
title: Artifacts
summary: Publish a report, dashboard or write-up as a document with a stable link, share it with the right people, and collect comments on it.
section: Building with {{ brand }}
order: 30
requires: artifacts
---

## What an artifact is

An artifact is a self-contained HTML or Markdown document — a report, a
one-pager, a dashboard, a diagram — published at a **stable link**. You keep
improving it and publishing new versions; the link stays the same, so
everyone you sent it to always sees the current version.

Artifacts are served from their own address, separate from the rest of
{{ brand }}. Each one has:

- **Versions.** Every publish is a new numbered version; older versions stay
  available. If someone published a newer version since you started your
  edit, your publish is refused instead of overwriting their change.
- **Sharing.** Groups and individual people get a role; the link can be
  limited to them, open to everyone signed in, or public.
- **Comments.** Readers can comment on a passage or on the whole document.
- **Optional live data.** An artifact can carry queries that refresh, so a
  dashboard shows current numbers rather than a pasted snapshot.

All your artifacts, and the ones shared with you, are listed at
[Artifacts](/artifacts).

## Creating one

There are four ways in (five where your administrator has turned on the browser editor, see
[Writing and editing in the browser](#writing-and-editing-in-the-browser)):

- **From a chat.** Ask {{ brand }} to write the result as an HTML or
  Markdown file ("put this analysis in a one-page HTML report"). An `.html`
  or `.md` file in the chat has a **Publish** action: give it a title, pick
  who can open the link and, optionally, a design system.
- **From your Library.** An HTML or Markdown file in your [Library](/library)
  has the same **Publish** action.
- **Directly.** At [Artifacts](/artifacts), choose **New** → **New artifact**
  and upload an HTML or Markdown file, or paste Markdown.

- **A new report.** At [Artifacts](/artifacts), choose **New** → **New report**. {{ brand }}
  opens a chat and builds a decision report from your organization's starter:
  the recommended design system and document type, and a skeleton whose numbers
  say "not configured" until {{ brand }} connects them to your data. A decision report brings together a decision, the numbers supporting it, and the next action. The chat first looks at the catalog entries you can read, suggests decisions from them and names the metric behind each suggestion.

A **design system** gives an artifact your organization's colours, fonts and
components. Browse the available ones at
[Systems](/artifacts?view=systems), under **Design systems**. Each card shows the
system's colours and a type sample. Select one to see its details beside the list, a prompt to give your agent, **Use in new artifact**
and its style guide. A new version keeps the design
system of the version it was based on; change it, or remove it, only when
you publish the version that should differ.

Fonts in an artifact are local: they are served by {{ brand }} itself, never by
Google Fonts or another font provider, so opening an artifact sends no reader's
IP address to a third party. Link the bundled stylesheet with
`<link rel="stylesheet" href="/_static/fonts/fonts.css">` and use a family by
its name, for example `font-family: 'Inter', sans-serif`. Archivo, Crimson Pro,
IBM Plex Mono, IBM Plex Sans, Inter, JetBrains Mono, Manrope, Nunito and Source
Serif 4 are always there; where the browser editor is on, DM Sans, Lato, Lora,
Merriweather, Montserrat, Open Sans, Playfair Display, Poppins, Raleway, Roboto,
Source Sans 3 and Work Sans are too. Any other font goes into the document as a
`data:` URI in an `@font-face` rule. A link to an external font stylesheet does
not load, and a design system that lists one is refused when it is saved.

A document has three independent axes: a **document type** says how it is
composed (sections, their order, the question each answers, how long each may
be, a checklist), a **writing style** says how its sentences are written
(length limits, rules, words to avoid), and a **design system** says how it
looks. Document types and writing styles are the two kinds of **content
system**. Several document types come with {{ brand }} (a design proposal, a
data report, a decision report, a findings report, a strategy brief, a living register, a
runbook, a company strategy, a product feature, an end-to-end test plan and
more), and so do several writing styles (plain language, simple technical
English, concise executive and others). Colleagues can publish their own to
the [Library](/library).

The writing style **Written to be heard** is for a document people will listen
to rather than read. A listener cannot glance back up the page, does not see
headings and hears a table as a string of numbers, so {{ brand }} writes an
opening that says what the piece covers and in what order, starts each section
with a sentence that links it to the one before, keeps sentences short and free
of parentheses, symbols and "see above", introduces every table in words with
its key numbers in the text, and ends with a short recap. It works with any
document type.

A decision report ends in a recommendation: it states each KPI's status against
its target, the likely cause of each problem, and one action per problem chosen
only from a closed list of actions that the author or the company declares.

Ask for one by name in a chat ("write this as a findings report, in plain
language") or pick it under **Document type** and **Writing style** when you
choose **New artifact**. The artifact records which ones it follows; a new
version keeps them unless you change or remove them. Choose a writing style by
the reader and the language: a style lists the languages it covers, and its
limits are meant for that reader. A document type and a writing style only
shape the writing; neither lets {{ brand }} do anything else, such as share or
publish on its own. Where they disagree on wording, the writing style wins, but
a style never removes a section, relaxes a length budget or changes a fact.

Before publishing, {{ brand }} can check a draft. Against a document type it
reports missing or empty sections, sections out of order, sections over their
length and banned phrases. Against a writing style it reports sentences over
the limit, paragraphs with too many sentences and words from the style's avoid
list, each with the line, the number observed and a suggested replacement.
Passive voice and similar advisory checks run only for a language the style
covers; pass the document's language, or they are skipped and the result says
so. A clean check means the limits hold, not that the writing is good. From the
command line:

```bash
agnes content-system list --kind style           # what you can use
agnes content-system show agnes/plain-language@1 # read its rules
agnes content-system check agnes/plain-language@1 --markdown report.md --language en
agnes artifact create --markdown report.md --content-system agnes/data-report@2 --writing-style agnes/plain-language@1
```

Browse them all under [Systems](/artifacts?view=systems), a
tab of the Artifacts page, in the **Document types** and **Writing
styles** groups below the design systems. The ⓘ beside the title explains how the three choices fit together.
Each card says when to use it. Select one to see its details beside the list:
what it is for, what it is a good fit and not a fit for, a document type's
outline or a writing style's limits, **Copy chat prompt** to ask your agent for
it, and **Use in new artifact**, which opens **New artifact** with it already
picked. **Open the full guide and example** on a document type shows
the full guide, its outline with optional sections marked, and a worked example,
a fictional company written in that document type, which you can also copy as
Markdown. **Open the full guide** on a writing style shows its rules, the words to avoid
and what to use instead, before-and-after examples and its checklist, and for a
built-in style the same article written in that style. When an administrator has
imported the worked examples, a document type's page also links **Open the
example artifact**, and a style's page links the showcase article opened on that
style. Administrators add them with **Add examples › Add worked examples** on the
Systems tab; importing never overwrites an example someone changed.

To add your own, choose **Add content system**. A content system is best
written with an AI agent (Claude Code, Codex or the {{ brand }} chat): describe
whether you want a document type or a writing style and who reads the result, and the agent drafts it following the
`artifact-content-systems` skill, checks it, and publishes it to the Store. The
panel has a ready prompt to copy. Likewise, **New › New design system** on the
[Systems](/artifacts?view=systems) tab leads with a prompt for
building one with an agent, and still offers an empty design system if you
prefer to start from scratch. A design system's short name for links uses
lower-case letters, digits and hyphens; `resolve` is reserved and refused,
whether you create a design system or fork one.

For agents and CLI users, `agnes design-system register <starter.json>` and
`design_system_create` with a bundle create the design system and its first
version together. A refused bundle or failed storage write leaves no empty
design system holding the short name. Against an older server, the CLI and
MCP tool use two calls instead; if the upload fails, inspect it with
`agnes design-system show <slug>` before retrying. Upgrade the server for
atomic registration.

### Embedding a video, a design or a Google file

Where your administrator has turned on embeds, an HTML page can show a video,
a design or a Google file. Mark an ordinary link with `data-agnes-embed` and
write the title you want readers to see as its text:

```html
<a href="https://www.youtube.com/watch?v=dQw4w9WgXcQ" data-agnes-embed>How the budget works</a>
```

What a reader sees depends on the link:

- **YouTube, Vimeo, Loom and Figma** show as a card with the provider's name
  and your title. Pressing **Play** opens the video in a separate window (a new
  tab on a phone). Inside {{ brand }}, for example in the preview, a compare or
  a chat, it opens in a dialog instead; unless the reader has just clicked inside the
  page itself, the dialog first shows a **Play** button and loads nothing from
  the provider until the reader presses it. **Open on** the provider's site is always on the
  card. Unlisted Vimeo links keep their hash, Figma links keep their frame
  (`node-id`).
- **Google Sheets and Google Docs** links (`.../spreadsheets/d/ID`,
  `.../document/d/ID`, with `/edit`, `/view` or `/preview`) show inside the
  page, with an **Open on Google Sheets** link below. This works only on a page
  that has no live data and no form responses; on any other page, and in the
  small previews on the Artifacts page, the reader gets the link and a note.
  When you publish such a page the response says so (`embeds_google_hidden`).
- Anything else with the marker, and every link when embeds are off, in a
  program that does not run the page's scripts, or when an agent reads the
  page, stays an ordinary link that works.

Limits and what to expect:

- Up to 50 marked links are processed on a page and up to 10 Google files are
  shown inline; the rest stay links. Links your own script adds after the page
  loaded are not picked up.
- Google, YouTube and the others follow their own sharing rules. A file
  restricted to your organisation asks a reader who is signed in to another
  Google account to sign in, and some browsers block that inside a page; the
  link below the frame always works. Embedding a file does not share it, and
  taking someone's access to the artifact away does not take back a link they
  copied.
- YouTube plays from its privacy-enhanced address, which limits what YouTube
  stores but is not a promise of no tracking. A video its owner has not allowed
  to be embedded shows YouTube's own message; use **Open on YouTube**.
- Google Forms, Slides, Drive, published-to-web links and Looker are not
  supported and stay links.

#### In a Markdown page and in the web editor

In Markdown, write `{embed}` right after the link, with no space between:

```markdown
[How the budget works](https://www.youtube.com/watch?v=dQw4w9WgXcQ){embed}
```

A reference link works the same way (`[How the budget works][video]{embed}`).
The link then behaves exactly like a marked link in an HTML page, with the
same limits. On a link that is not an `http` or `https` address, such as a
link to one of your pages or to a file stored with the artifact, `{embed}` is
removed and has no effect. A bare web address never becomes an embed on its
own.

`{embed}` right after a link is always read as this marker and removed from
the text, even where embeds are off. To keep the text `{embed}` after a link,
for example in a page that explains this syntax, write `\{embed}`. A page that
already had `{embed}` right after a link loses that text the next time it is
published.

In the web editor, select a link and open the link dialog. For an address
{{ brand }} can embed it offers **Show as embed** or **Keep as link**; a new
link starts as a link. A link shown as an embed carries a small "embed" label
in the editor, while the page itself shows the card or the Google file only
once it is published or previewed. Changing the address to one {{ brand }}
cannot embed turns the embed back into a link. Where embeds are off, the
choice is not offered and a link that is already marked keeps its marker.
When you publish from the editor and a Google file will only show as a link,
the publish dialog says so.

## Writing and editing in the browser

Where your administrator has turned on the browser editor, you can write a
Markdown document, or edit one you published, without leaving {{ brand }}. At
[Artifacts](/artifacts), choose **New** → **New artifact**, then **Write it myself**. On the page
of an artifact, choose **Edit**; you need to be an Editor of it. **Edit** opens the
editor when the page can be edited by hand, and becomes **Edit with {{ brand }}** otherwise (an HTML page, or
Markdown the editor cannot keep safely, such as text with HTML inside it). The document
menu of a draft shows the same **Edit** to an Editor.
On a page of a document with pages, the document menu shows **Edit** to an Editor while you read the latest version of that page; an older version of the page has no **Edit**. It opens the page, not the homepage, in the editor.

On the [Artifacts](/artifacts) page, the **...** menu of a draft you can edit has **Edit**
right after **Open in new tab**; it opens the editor the same way. Hold **Shift** while
you click an artifact to open the editor, or **Alt** (**Option** on a Mac) to open its
settings. **Ctrl**, **Cmd** and the middle button still open it in a new tab. If the page
cannot be edited by hand (an HTML page, for example), **Edit** takes you to the same place as **Edit** on its page, which offers **Edit with {{ brand }}**.

What you type lives in a **working copy**: your private text, visible to nobody
else. It is saved as you type and the header of the editor says where it stands: *Saving*,
*Saved privately*, *Offline, kept on this device* or *Save failed*. Closing the
tab loses nothing; the next time you open the working copy, {{ brand }} offers to restore what
this browser still held. **N unpublished** in the toolbar of [Artifacts](/artifacts)
lists your working copies, where you can open or discard them. Each says when it was last saved: *Unpublished changes* for an
edit of a published artifact, *New artifact, never published* for a new document.
A new document can have several pages before it is first published. Choose
**Pages** in the editor to see the **Homepage** and its pages, and **New page**
to add a draft page; nothing is published until you publish the document, and **Publish**
from any page publishes the document and all its pages together. The comments button next to it
opens the **Comments** tab of the same side panel; each button opens its own tab and closes
the panel when that tab is already showing. The side panel stays
open on the tab you chose when you move between pages. If some pages cannot be published,
the document is published anyway and the dialog lists those pages with the reason and a
way to try again. Discarding the document also discards its draft pages.
Links between the pages of one artifact keep working when the share link changes. A link to
a page that was deleted or is not published yet shows as plain text.
Which pages link to a page is described in [Page links and backlinks](/documentation/artifact-page-links).
While {{ brand }} is updating or restarting, the editor does not give up. Your text stays
in the editor, the header says {{ brand }} is updating (or that it cannot be reached), and
the editor tries again by itself, waiting as long as the server asks. Your changes are saved
as soon as {{ brand }} answers. If it stays unreachable for about two minutes, the header
asks you to keep the tab open; your changes are also kept in this browser. **Publish** and
the assistant do not retry on their own; they ask you to try again in a minute. When the
update brought a new version of the page, a quiet note offers **Reload**; it saves your
text first and never reloads with unsaved changes.

Where your administrator has turned on editing on the page, a Markdown document you can
edit by hand is edited right on its page. Click into the text and start typing: the page
becomes your private copy, and the bar says **Unpublished changes** with where your typing
stands (*Saving*, *Saved privately*), **Discard** and **Publish vN**. Undo, redo, rename,
**Preview** and download move to the **...** menu. Select text to ask {{ brand }} to rewrite,
shorten or make it formal; while {{ brand }} changes the page you can't type, and the words it
changed are tinted for a moment. The **Comments** tab works on the text you are editing, and
**Classic assistant** at the bottom of the {{ brand }} tab opens the older assistant
(diagrams, slides, summary). Choosing an older version or comparing versions keeps your
copy as it is; **Back to unpublished changes** returns to it. A document with draft pages, a
page of a document and a new document still open in the editor. On an HTML page, an
Editor can click a short piece of plain text, type the new words and press **Enter**
(**Escape** puts the old words back); the change goes into the private copy and a
**Changed · Undo** note lets you take it back. When the same words appear more than once,
ask {{ brand }} to change them instead. Selecting text on an HTML page also offers
**Rewrite**, **Shorten** and **Make formal**.

An artifact you have unpublished changes in also shows the status
**Unpublished changes** in the list, to you only; nobody else sees it, and it
goes away when you publish or discard the working copy.

- **Links to pages.** In the link dialog, **Link to a page** lists the homepage and the
  pages of this artifact, including draft pages. Pick one to link the selected text to it;
  hovering the link shows which page it goes to, or that the page was not found.
- **Formatting.** Use the toolbar for headings, bold, italic, links, lists,
  checklists, tables, images, quotes, code and dividers. Select text to get the
  short formatting menu. **Insert** (+) adds a table, image, divider, code block,
  checklist or quote. An image is stored inside the document and shrunk if it is
  large; pictures from other websites are not shown. Click an image and drag the
  round handle at its corner to resize it; the size is kept as a share of the
  page width, so it scales down on a phone. In a saved artifact on an instance with knowledge
  spaces and the Space reader on, the Insert menu item and its dialog also take MP4 or WebM
  video and MP3 or OGG audio (**Image, video or audio**); they are uploaded with the artifact,
  show as a link while you edit and as a player after you publish. In a document that is not saved yet only images can be added.
- **Slides.** Switch **Document** to **Slides** to turn the document into a deck.
  Every divider becomes a *page break* and starts a new slide.
- **Ask {{ brand }}.** In the browser editor, select
  text inside one paragraph, or whole paragraphs, and choose the sparkle button in the
  short menu. The **{{ brand }}** tab opens next to the document. Choose **Rewrite**,
  **Shorten** or **Make formal**, or describe what you want and send it. The proposal
  appears beside the text, with the old text struck through. **Accept** replaces the
  text as one step that **Undo** brings back; **Reject** drops it. Under a proposal, **Shorter**, **Rewrite** and **More formal**, or a message, ask
  {{ brand }} to refine that proposal; the earlier turns of the conversation are sent to
  the AI model with the request. If a follow-up fails or you cancel the wait, the previous
  proposal stays and can still be accepted. A request keeps running when you click
  elsewhere, select other text or switch tabs; only **Cancel** next to "{{ brand }} is working on it" stops it, and the answer waits
  in the conversation until you accept or reject it. Follow-ups on a proposal end when you select
  other text, edit the document, accept, reject or close the tab. Nothing changes until you
  accept. If you edit the text a proposal was for, the proposal stays with **Ask again**, which
  sends the same request on the text as it is now; if you delete that text, **Insert instead**
  adds the proposal where it was. A message you type while a proposal is open is read by {{ brand }} in
  that context: "even shorter" refines the proposal, while "add a checklist below this" adds new text and
  counts as rejecting the open proposal, which stays in the conversation. **Shorter**, **Rewrite** and
  **More formal** always refine it. It does
  not work on images, tables, code or locked blocks. Each person has a daily spending
  limit; when it is used up the tab says when it resets. The selected text and a little
  of the text around it are sent to the AI model your administrator configured.
  To act on a comment, open the **Comments** tab and choose **Ask {{ brand }} to fix this**
  under an open comment. {{ brand }} revises the commented passage and shows the comment
  text it was given (cut to 2,000 characters) above the proposal. For a comment on the
  whole document, select the passage first, then choose the button. Accepting never
  changes the comment's status: mark it **Addressed** on the published page when you are happy.
  To turn a whole document into a deck, open the **{{ brand }}** tab and choose
  **Split into slides**. {{ brand }} reads the type and the first words of each block
  (never images or locked blocks) and marks where each slide would start (as proposed page breaks); nothing is
  rewritten. **Accept** adds page breaks as one step and switches the page to Slides.
  **Undo** removes the page breaks only: the page stays in Slides, and the **Document / Slides**
  toggle switches it back. Very long documents are refused, and the request counts against
  the same daily limit.
  To put a summary at the top of a document, open the **{{ brand }}** tab and choose
  **Add a summary at the top**. {{ brand }} reads the whole document and shows a short
  summary at the top, under the first heading if the document starts with one, of any
  level (on the first slide in Slides).
  The whole text is sent to the AI model your administrator configured, except code,
  images, web addresses and embedded blocks, which are left out (tables are sent as plain text). Ask for
  a change in the box below the summary, such as "shorter", "as three bullet points" or
  "in English". **Accept** adds the summary as one step and **Undo** removes it. Documents over about 16,000 characters are refused: select a
  part and use the selection actions instead. The request counts against the same daily limit.
  To add a drawing, open the **{{ brand }}** tab and choose **Diagram**. Describe what to draw in the box, for
  example "diagram of a steam engine", or select text first to turn it into a diagram. {{ brand }}
  shows the drawing with a caption; **Accept** inserts it as one step after the paragraph, list or table you were in (at the
  end of the document if you had no cursor in the text) and **Undo** removes it. Your selection is never replaced.
  Your request, the selected text and up to 2,000 characters of the text around the insertion point
  are sent to the AI model your administrator configured, and the request counts against the same daily limit.
  {{ brand }} draws what you ask for, in the style you ask for: a plain diagram, a colourful illustration with gradients, patterns, soft
  shadows or textures, whatever the request describes. She refuses only what could harm a reader of the page: a drawing
  cannot contain scripts, animation or event handlers, and cannot load anything from outside itself, so no external images,
  links or fonts inside a drawing; a drawing that is too large or too heavy to display (too many elements or very
  expensive effects) is refused too.
  A drawing in the editor is shown as a picture; to change it, delete it and ask again.
  The box in the **{{ brand }}** tab sends whatever you type, with or without selected text. {{ brand }} decides what you meant:
  she answers a question about the document, rewrites the selected text, adds new text, or
  draws a diagram (a selected heading is drawn from, not rewritten). New text shows where it
  will go, for example "after the paragraph you were in" or "at the end of the document";
  **Accept** adds it as one step and **Undo** removes it, and it needs fresh text if you edit
  that paragraph meanwhile. Asking about text that is already written ("explain this
  paragraph", "what does the table say?") gets an answer in the chat; asking to explain, describe or
  write up a topic that is not written yet, including one that only a heading names, adds text to the
  document, and nothing is added until you accept it. Your message, the selected text and the whole document as text
  are sent to the AI model your administrator configured, and the request counts against the same daily limit. The
  document is sent block by block as Markdown, so the model also sees the addresses of your links
  and images (before this change they were left out; if an address carries a secret such as a
  signed token, the model and the provider can see it). Drawings, embedded blocks and images
  stored inside the document are sent as a short label only. A
  diagram counts as two requests, except when you plainly ask for a drawing ("draw a diagram of ..."), which counts as one and is faster. If a drawing comes back invalid, {{ brand }} draws it once more, and that second attempt counts as one more request. The box empties when you send; if the request is refused, your text comes back into the box.
  {{ brand }} can also move, delete or change any part of the document: "put the drawing under the first
  heading", "delete the second paragraph" or "fix the typos everywhere". She proposes the changes
  and the tab lists every one of them: a changed paragraph opens to show the old and the new words
  side by side, a deleted block shows what goes away, a moved block shows where it was and where it
  goes, and the affected blocks are marked in the document (choose **Show in the document** on a change to
  scroll to it). **Accept all N changes** applies all of them as one step that **Undo** reverts at once;
  **Dismiss** changes nothing. You cannot accept some of them and not others: if one change is
  unusable, or the document or the Document / Slides mode changed while {{ brand }} worked, nothing is
  applied and the tab asks you to ask again. A diagram, an embedded block, a horizontal rule and any
  block that holds a picture stored inside the document can be moved or deleted but not rewritten; they
  are never changed by a rewrite. Documents over about 16,000 characters of text cannot be edited
  this way: select the part you want changed and ask again. When a rewrite
  would change the structure of the selected text, **Insert below the selection** adds it
  under the selection and **Copy text** copies it. A selection inside one paragraph is
  replaced by one paragraph; to get a list or a table, ask {{ brand }} to add it as new text.
  {{ brand }} writes what you ask for: a rewrite in any tone, a translation, headings,
  lists, tables, code blocks, and links or images at addresses you give it or the document
  already uses. It refuses a few things, always with nothing changed (the request still
  counts against your daily limit): raw HTML, front matter, footnotes and diagram blocks,
  which the editor cannot keep safely; a link or image address you did not write and the
  document does not already use, so text read from the document can never send your readers
  somewhere you did not choose; links that are not web or mail addresses; hidden control and
  text-direction characters, which can make text say something other than what it shows; and
  a horizontal rule on a Slides page, where it would start a new slide. An answer of more than
  about 20,000 characters is refused as too long.
  The **{{ brand }}** tab keeps the conversation. What you asked and what {{ brand }}
  answered stays in the tab when you send the next message, select other text, dismiss an
  answer or close and reopen the editor. It is saved with your working copy, only you can see it, and
  it is erased when you publish the working copy or discard it. A proposal that was still open when
  you left is shown as history, marked as not applied, with **Ask again**, which sends the same
  request again. Each message also carries the last few turns of the conversation, with the
  proposals and whether you accepted or dismissed them, so "make it blue" or "shorter than the
  last one" works; they go to the AI model your administrator configured, like the rest of the
  request. The conversation keeps the last 50 turns, and a drawing is saved as its caption, not
  as the picture. **New conversation** in the tab erases it after you confirm; your document is
  not changed. An answer that arrives after you started a new conversation, or after you
  published, is dropped and the tab says so.
- **Page.** **Page** sets how the document looks when it is read: the font of the
  headings and of the body text and the width of the page (**Normal**, **Wide**
  or **Full**). Each font menu offers **Default** (it names the font it resolves to:
  the design system's font, otherwise Inter) and 21 bundled families grouped as Sans
  and Serif, such as Roboto, Lato, Open Sans, Playfair Display and Lora; type in the
  menu to find one. Each family is shown in its own typeface. Headings are set in a semibold weight, which Lato does not have,
  so its headings appear bold. The choice
  is kept in the header of the document, so it travels with the text; change it
  back the same way, it is not part of Undo. A published version keeps the fonts
  it was published with, so it looks the same on every device and never changes
  later. When the browser editor is on, every new Markdown version is shown in
  Inter unless you choose another font here; versions published earlier are not
  changed.
- **Design system.** Under **Page**, **Design system** gives the document the
  colours of one of your organization's design systems, and its fonts when they
  are among the fonts {{ brand }} bundles (otherwise Markdown pages use Inter, and a font
  stylesheet linked from another website is not loaded; a font you pick under
  **Page** always wins). The picker pins the version it
  shows, so the look does not change when the design system is updated; when a
  newer version exists it says "v3 pinned, v4 available" and **Use v4** switches.
  A design system without a dark look is shown light, even on a dark screen.
  Opened in {{ brand }}, a page with a dark look follows your {{ brand }} theme (light, dark,
  or your screen's when you chose System), in the reading view, on its Pages and when
  you compare versions; a change of theme shows the next time you open it.
  **None** removes it. **Preview** and the published page use exactly this look.
  If you publish through the CLI or an agent, they can name a different design
  system than the header: {{ brand }} refuses that (`design_system_conflict`) instead of
  guessing, so change one of the two.
- **Preview.** **Preview** shows the saved text exactly as a reader would see
  it. Nothing is published.
- **Publish.** **Publish** makes a new version of the artifact, or, for a new
  document, a new artifact. You can add a short note on what changed and
  keywords; they start from the previous version's. If someone published a newer
  version while you were editing, you are shown what differs and choose how to
  go on (see below). Your working copy is never lost.
- **Comments.** On an existing artifact, the comments button lists its open
  comments. **Show in text** highlights the passage a comment is about, or says
  the text has changed since.
- **If a newer version exists.** When someone, or an agent, published a newer
  version after you started (or the version you started from was deleted), the
  editor shows both side by side: a **Visual** view with the paragraphs, headings
  and tables only one side has marked, and a **Code** view with the Markdown
  lines that differ. You choose one of three ways on:
  **Switch to the new version** discards your changes and starts again from the
  newest version; **Take parts of it** lets you pick, change by change, whether to
  keep your text or take the newest version's, and puts the result in the editor
  so you can keep editing; **Publish mine on top** keeps your text as it is and
  publishes it as the next version, and the newer version stays in the history.
  You can download your text first, or decide later and keep editing.
- **If it changed somewhere else.** If the same working copy was saved from
  another tab, you choose between the other version and yours. You can download
  your text first.

### Formulas

Write a formula inline between single dollar signs, `$E=mc^2$` (or `\(E=mc^2\)`),
and as its own block between double dollar signs or `\[ ... \]`. Published pages
and previews typeset it; the formula source stays in the text you export or
download. An opening dollar sign must be followed directly by the formula and a
closing one must follow it directly, so amounts such as `$5 and $10` stay plain
text, and a backslash before a dollar sign (`\$`) keeps it as text. A formula
that cannot be typeset is shown as its source. Three limits to know:

- Shell-like text such as `$HOME/${USER}` outside a code span can be read as a
  formula, so put it in code.
- In a table cell a `|` inside a formula splits the cell; write `\mid` or
  `\vert` instead.
- Text with two dollar signs such as `($millions) / cost ($millions)` is read as a
  formula; write the dollar sign as `\$`.

### Editing the pages of an artifact

Where Artifact Pages are enabled, the editor edits one page of an artifact at a time:
the homepage, or one of its Markdown pages. Open the **Pages** tab of the side panel to see
them. A page where you already have a draft says **Draft**. Choosing another page saves your
current text first and only then opens the other page; if the save does not go through, you stay
where you are and the header says why. A page written in HTML is listed but not opened here;
open it with {{ brand }}. On the page of an artifact, a Markdown page offers **Edit in editor**
as the main action, and **Edit as text** keeps the plain form for any page the editor cannot open.

**New page** asks for a title and publishes the page as soon as you choose **Create and
publish page**, so readers see it right away. It is created once; if the connection drops,
check the page list before you try again. If the page was created but its draft would not open
(for example because you have reached the limit of working copies), choose **Open it again**.
Rename a page by editing its first heading and publishing. Moving a page to the bin, restoring
it and changing the order stay on the artifact page.

Where page trees are turned on, the **Pages** tab and the Pages section of the artifact page show
nested pages indented under their parent. In the editor, **Move** on a page lets you choose the
page it sits under (or the top level) and its position among that page's subpages, and **New page**
asks which page the new one goes under. Readers see the same tree on the reader's page list, and a
page nested under others shows its trail of parent pages above it. With page trees off, the list
stays flat.

A new document can have pages before it is first published. Choose **New page** in the **Pages**
tab of the editor and the page is kept as a draft beside the document, not published. **Publish**
then publishes the document and its pages together. If some pages could not be published, the
document is live and the others stay as drafts: publish again to finish them. Discarding the
document discards the pages that were not published; pages already published stay.

Publishing a page publishes a new version of that page only, with its own summary and
keywords; there is no cover or presentation setting, and the comments button is not shown. When it is done, **Open
the page** takes you to the page itself. If Pages are switched off, the page is in the bin or
you lose access, the draft stays in the editor, read-only, with the reason in a note and nothing is
saved; you can still read, download or delete it. When the cause is gone (**Check again**
refreshes it), the kept changes are saved again and you carry on. **Open in the
editor, not published** lists a page draft with the page title and the artifact it belongs to.

When the artifact is a Space, the **Space** tab lists the members you can
open. **Open** goes to the member (its reader link where the reader is on). **Edit** is offered
only where you may edit the member, and opens its homepage in the editor. *Some members are
hidden from you* means other members exist that you cannot see. An artifact that belongs to
spaces lists them under **Part of**. The editor does not change who is in a space. If
the space shows a generated index as its homepage and the space reader is on, a note
says readers see that index instead of the text you are editing.

Some documents cannot be edited here without risking changes you did not make:
documents with HTML written inside the text, footnotes, or special-character
codes such as `&copy;`. {{ brand }} says so before you can change anything, and you
can edit them with {{ brand }} instead. Diagrams (` ```mermaid `) and whole HTML blocks are
shown as locked blocks and kept exactly as written. Where focused artifact
settings are enabled, a **Final** artifact remains editable and updates retain
its Final status. Otherwise, reopen it as Draft before editing.

## Publishing from a scheduled agent

An agent whose run nobody watches, such as a schedule, cannot publish with `agnes artifact
create` or `agnes artifact update` in a shell command: a shell command always waits for an
approval card nobody answers. It publishes with the `artifact_create_from_file` and
`artifact_update_from_file` tools instead. The agent writes the page to a file in its
sandbox and passes the path, so a large report never has to fit in a tool argument; the file is
read inside the sandbox. The tools call the same routes as the command line, so the same rules hold: an
agent can only add versions to artifacts it can edit, an artifact starts private unless the agent
asks for wider reach, and making it visible to everyone still waits for a person. List the tools
when you ask for the schedule and they are approved for its unattended runs when it is saved.

## Let an agent edit content

As an artifact's owner, you can explicitly let an agent edit its content.
The agent still needs ordinary read access. This permission gives it no
authority to change sharing or settings. You can list or revoke these grants
with `agnes artifact agent-access list` and `revoke`; use `grant` to add one.
This capability must be enabled on your instance.

## Artifact Pages

When enabled on your instance, an artifact can have additional pages written
in Markdown or self-contained HTML. An HTML page has a Markdown companion for
agents, so its visual presentation does not replace the readable source.
Each page has its own versions and belongs to that artifact. Everyone who can
read the artifact can read its pages; Editors can create, update, move pages
to the bin and restore them. Pages have no separate sharing controls. They are additional pages inside
one artifact, not the independent documents linked by a Space.
An empty Pages section is secondary to the space organization.

Every page version can carry a short summary and keywords, as the homepage
does. Add them in the Publish dialog of the editor, with `--summary` and
`--keywords` on `agnes artifact page create` and `page update`, or through the
`summary` and `keywords` fields of the page tools and routes. They show in the
page list, travel in an export and, where section search is turned on, are searched
with that page's sections. Leaving
keywords out keeps the previous version's; an empty list clears them.

Publishing checks that your edit starts from the current page version, so it
cannot overwrite someone else's newer edit. Moving a page to the bin keeps
its history. With the published space reader enabled, open a page at its
own reader link instead of reading it in a management dialog. The reader menu
lists the artifact's pages and offers the selected page's versions and
Markdown export. A numbered page link keeps that page version; it does not
select a version of the artifact's homepage. The Markdown export from the reader
turns links to other pages into their reader links; the page source and the raw
view stay exactly as written.

Choose Markdown for a text page or HTML for a designed page, including inline
styles, scripts, SVG and images. Supply the HTML together with its Markdown
companion. Pages use the same sandbox as an artifact's authored content.
They do not inherit the homepage's live-query or form-response helper.

To link one page to another, in Markdown or in HTML, see [Page links and backlinks](/documentation/artifact-page-links#writing-a-link-to-another-page).

## Spaces

When your instance enables Spaces, an artifact can serve as a
homepage linking several other artifacts. It keeps its own introduction,
versions and comments. The same artifact can belong to more than one Space. A Library Collection, which contains Documents, is a separate
concept.

You need access to each linked artifact separately. Opening a space does
not grant access to its members' contents, and an ordinary membership list can say that some parts
are unavailable without revealing them. Links open the source artifacts;
their live content is not embedded in the homepage.

An Editor of the homepage can organize members they can read. To give someone
missing source access, open that source's sharing controls or request access
from its owner. Only the source owner or an admin can grant it. Removing a
member from a space does not delete it or change anyone's access.

### Finding your way with the space map

When Space map is enabled on your instance, open it while reading to see
the space's structure and where you are. Expand the tree to find nested
spaces, their Artifacts and the Pages inside each Artifact. You can also
open the full-screen visual map. Small maps open with an overview on a wide
screen. Large maps and narrow screens start at your current document or Page.
Your current location stays highlighted; your role appears beside items you
can read. Use Fit View to return to the overview after zooming or panning.

The map follows the space you came through. If you open an ordinary
Artifact directly and it belongs to several spaces you can open, choose
which space to explore. This does not change the document's sharing.

A locked item shows its title and the appropriate next step, such as signing
in, unlocking it or requesting access. Its children stay hidden. Everyone who
can open a space's map can see its direct member titles, even when they
cannot read those documents. This also applies to a public space's
audience; adding a document to that space makes its title discoverable.
Authored HTML scripts can also read the navigation names, roles and structure,
even if their author cannot open the space. The map does not give those
scripts document contents or additional access to live data.

The author can choose whether the map starts open, but you can always open or
close it yourself. That choice is separate from the navigation header and
document menu. Your content keeps its own design. The map has no move or edit
controls; owners can follow its link to the space's settings.

Large branches have links to explore more in the full-screen map. The current
view says when more items remain. Ordinary links between loaded Artifacts can
be shown separately and start hidden. This view uses the existing Artifact
reference index; it does not claim to include links written inside Pages.

### Spaces in the Artifacts list

Spaces appear first in the default [Artifacts](/artifacts) list. A
space's cover shows a small stack of the first artifacts in it, each with its
own cover when it has one you may see, and its row says how many of its
artifacts you can open. An artifact's row names the
spaces it sits in.

Pick **Kind: Space** in the filter to see only spaces, or **In space** to see
what one space holds. To change which spaces an artifact is in, choose
**Add to space…** from its row's menu, or tick several rows and use the
selection bar. The dialog lists the spaces you can edit. The ones it is already
in come first, ticked: tick a space to add it, untick one to remove it. When
several artifacts are selected, a space that holds only some of them shows a
dash; click it to put all of them in, again to take them all out. Each row
says what saving will do, the button names the change, and the confirmation
offers **Undo**. **New space** at the bottom names a new space; it is made
when you save. Adding or removing never changes who can open an artifact.

### Publishing a space homepage

Where the Space reader is enabled, choose an authored homepage
or an automatic overview. The overview presents the current documents as
cards, compact cards or a list, with groups and order you control. Readers see only the
documents they can open. An authored homepage keeps your document, design
system and content system; changing modes keeps that document and its history.

The overview filter matches names, summaries and groups across the whole
space, including documents on later pages. Clear the filter to return
to the complete available overview. It does not search inside the documents.

You can start with an ordinary artifact and later use it as a space.
Its link, content, versions and sharing stay the same. Add independently
shared artifacts as members when you are ready. A space can itself be a
member of another space. Breadcrumbs follow the route through those
spaces, so a document reached through different spaces can have
different return paths without acquiring a permanent parent.

Open the published space link to read the space. Following a member
opens its full document with its space path. A copied
contextual link keeps the return path; the document's ordinary direct link
opens it independently. Ordinary artifact links in an authored homepage gain
this context automatically. Custom JavaScript navigation is separate from
ordinary links. The reader navigation and document menu identify the current
space. Ancestor breadcrumbs open that level; the current page is a label,
not a link back to itself. **Copy link**, **Copy for an AI assistant** and **Manage document**
retain the validated space context. They do not copy unsent form answers
from the URL. The management header distinguishes opening a space
homepage from managing its settings.

Choose whether the space shows its navigation header. The first
space in the current route controls the header for the whole journey;
opening a nested space directly uses its own setting. The header takes
space above the document rather than covering its content. When the document's
reader menu is enabled, its button lives in that header. With navigation
hidden, the same menu remains available as a floating button. A directly opened
Page inside a space uses that space's navigation choice. A Page in
an ordinary artifact without space context follows its artifact's
reader-menu choice. Required access
tracking notices remain visible independently of these choices.

When HTML Page editing is disabled, existing HTML Pages retain their visual
source and remain readable as Markdown in management. An admin must enable
HTML Page editing before you can change them. Markdown Pages remain editable.

The automatic overview reflects current membership, rather than a frozen
document version. Numbered document versions and source exports keep their
authored content. Agents can read the effective space overview as
Markdown without changing those source versions.

Use the single member list to open, manage, remove and organize documents.
The add picker searches accessible artifacts on the server and offers
continuation instead of silently stopping at the first page of results.
Save or discard pending organization changes before adding or removing a
member; the picker must not discard your unsaved groups or order.

Save the mode, groups and order together. If someone changes the space
before you save, reload its current organization and reconcile the changes.
If you cannot read every member, bulk organization is unavailable until the
missing access is resolved; it cannot silently remove hidden members.

## Sharing

### The Share dialog

Where your administrator has turned on the Share dialog, **Share** at the top of
an artifact you own opens one dialog, the way a shared document does elsewhere.
**Share…** in an artifact's ⋯ menu on the [Artifacts](/artifacts) list opens the
same dialog:

- **People who ask for access** are listed first. Pick a role for each and
  choose **Share**, or **Decline**.
- **Add people and groups** finds people by name or email and groups by name.
  Someone you add starts as Reader.
- **People with access** lists you as the owner and everyone else with a role.
  Change a role, or choose **Remove access**.
- **General access** decides who can open the link: **Private** (only the
  people and groups listed), **Everyone** signed in to {{ brand }}, or a
  **Public link** that opens without signing in.
- **Copy link** copies the saved link and confirms who can open it today, from
  the saved sharing, naming the owner unless that is you: access whose end date
  has passed is left out, a public link with a password says the password is
  needed, and when your admin has turned public links off it names only the
  people and groups listed. While you have unsaved changes it adds that they are
  not saved yet. **Save** keeps your changes; **Done** closes the dialog when
  nothing changed. **More options** opens the full sharing section for passwords
  and access end dates.

When the artifact's live data runs under a service account, the **Share** dialog
and the inline **Sharing** section also say who will get the numbers:

- Beside a person you pick: **Will see the data**, **Needs data approval** or
  why they cannot be added. A person marked **Needs data approval** is someone
  the service account may not serve. Their groups are never shown.
- Above the list, once: what blocks the data for everyone, such as a group, the
  public link or a person with access the account may not serve. Until that
  changes nobody sees the data, also the people you add now. Where your admin
  has turned on **Live data decided per person**, a person is not in this list:
  only that person does not see the data, and everyone else keeps it.
- In **Share**, an admin can then choose **Allow data…** for the people who need data approval,
  and who of them when there are several. The dialog lists every table and view the service account reads for this
  artifact; they see everything it reads from them, also when a view behind the
  same name changes later. **Share and allow data** saves it, with an end date if
  you set one. Beside the person it then says who allowed the data and until
  when, and an admin can **Revoke data…** it.
- An approved person sees the numbers only in their own browser. Their agents,
  the CLI and other tools do not get them. The approval lasts as long as the
  share. It stops when the artifact reads another table, its service account or
  its owner changes, or it goes to the bin; undoing that does not bring it back,
  an admin allows the data again.
- **Save** adds everyone it can. People who need data approval are left out,
  keep the access they had and stay listed with what to do: an admin
  allows them the data in **Share**, where **Live data decided per person** is
  on, or adds them to a group the account may serve. A group or Everyone the account may
  not serve is still refused, and then nothing is saved. When nothing could be
  saved, **Save** is disabled and says why. If the check fails, choose **Try
  again** or save: saving checks it too.
- A person whose account was deactivated is marked as unable to open it. Remove
  an email that has no active account to save the rest.
- The check covers the saved link settings, and saving checks everything again.
  If someone else changes the sharing meanwhile, nothing is overwritten: the
  list shows what is saved now with your changes kept, and you save again.

Where focused artifact settings are enabled, **Share** takes you to the inline
**Sharing** section. Choose who can open the document, add people or groups,
and set their roles. **Save sharing** saves the requested changes; **Cancel**
discards your edits. Adding a person or group keeps the audience and everyone
already listed. Changing the audience requires selecting a different option.
Removing a direct role does not remove access through a group or a broader
audience.

While you edit, the access summary shows saved access and **After saving**
describes your proposed changes. Copying a link uses saved access, including
when edits are pending. If saving partly fails, check the refreshed current
access before retrying. Collaboration permissions remain available beside the
sharing controls; they do not change who can open the document.

Open the artifact from [Artifacts](/artifacts) and use **Share** (the
**People & access** section). Give groups — or, as the owner, individual
people — one of three roles. One **Save** at the bottom of the dialog saves
everything in it: people, groups, who can open the link, and comment rules. If a
setting is invalid, such as a link password that is too short, nothing is saved
and the dialog shows what to fix:

These roles are for people and groups in {{ brand }}:

| Role | Can |
|---|---|
| **Reader** | Read it, and comment while commenting is open to everyone who can open it |
| **Commenter** | Read and comment, always |
| **Editor** | Publish new versions, change settings and handle comments |

Then choose **who can open the link**:

- **Only the people and groups above**
- **Everyone signed in** to {{ brand }}
- **Public link** — anyone who has the link, including people outside your
  organization. As the owner you can protect a public link with a
  **password**: tick **Require a password to open the link** under this
  choice, type a password of at least 8 characters and save. Untick it to
  remove the password.
  Your admins may have turned public links off for the whole
  instance. When they have, this choice is not offered, and an artifact that
  already had a public link opens only for the signed-in people it is shared
  with until public links are turned back on. Pick another option to change
  who can open it.

An artifact open to **everyone signed in** shows as workspace-wide when you
check its sharing, even if you also added groups or people. A **public link**
is not workspace-wide access: it stays behind its password and your admins'
external-access setting, so sharing reports it as a public link instead. An
artifact in the bin can be opened only by its owner and admins, whatever its
settings say.

### Access end dates

Any way into an artifact can stop on a date: the **public link**, **Everyone
signed in**, one **group** or one **person**. Where focused artifact settings are enabled, open the **Sharing** section and
pick a day under **Access ends** next to that choice or row. The **People &
access** section shows an end date of the link read-only. Access lasts through the
whole of that day and stops at midnight in your time zone; the row shows the
resolved moment, for example "Access ends Dec 31, 2026, 11:59 PM CET". Choose a
different day to change it, or **Clear** to remove it, then save. A date
that was not touched is left as it is when you save, including one set from the
command line to a time of day.

After the date, that way into the artifact opens for nobody, on every path
(the web, the API, the agent and anonymous readers of a public link). It shows
as **Ended on** the date and stays listed until you remove it or set a new
date. Someone who also has access another way, through another group, a direct
role, Everyone or the public link, keeps it, and you are never affected. A page
someone already opened, a file they downloaded, a notification already sent and
a cover image cached up to five minutes earlier are not taken back.

The date needs access to end, so share with the group or person first. The
owner and admins can set, change and clear dates; an Editor cannot change who
Everyone reaches while it has a date. The date is separate from **Valid until**,
which says how long the document's content stays valid and does not remove anyone's access.

An artifact shared with everyone does not reach service accounts: share it
with the service account's own group or with the account directly.

People outside {{ brand }} who open a public link can read it but cannot comment. Where your admins
have turned on artifact guests, an Editor can also invite a person outside {{ brand }} by email as a
guest of one artifact; guests have their own rules, described in
[Guests on an artifact](/documentation/artifact-guests).
Only the owner can share, make the link public, set a password or
**rotate the link** (issue a new address and retire the old one). People you
add directly can be notified — by email, or in their linked Slack or
Telegram, or in Google Chat — when your instance has those set up.

### The readable link

Once an artifact has its first published version, it also gets a **readable
link** on {{ brand }}'s own address, made of four random English words, for
example `https://<your {{ brand }} address>/a/brisk-otter-lunar-plaza`. The
words have nothing to do with the title, so the address says nothing about
what is inside; a renamed artifact keeps its words. The address you already
know, `https://<reader address>/p/<share id>`, keeps working.

- Someone signed in who can open the artifact lands in the artifact viewer.
- Anyone else continues to the reader link, where the usual checks decide:
  sign-in, a request for access, a guest invitation or the password.
- Typing matters: capital letters are fine, any other change (a typo, a space,
  another kind of dash, a missing word) shows "This link does not exist", and
  {{ brand }} never suggests a near match.
- The `agnes artifact` commands and the artifact tools an agent uses take the
  whole link or just its four words (`brisk-otter-lunar-plaza`).
- A link opened very often from one address or one account slows down: after
  100 opens, one more every two seconds, and a burst beyond that gets "Try again
  in a moment".
- Add `?lang=en` (any language code) to the readable link or the reader link to
  open a document written in two languages in that language.
- A reader link ends in a letter or a digit, never in `_` or `-`, because chat
  apps and editors often leave a trailing `_` or `-` out of a link they make
  clickable. Older links can still end in one: if a pasted
  link says it opens nothing for you, or the app says you can't open the
  artifact, compare its end with the original.

Share messages (email, Slack, Telegram, Google Chat), watch digests and webhooks
send the readable link. **Copy link** in the artifact viewer, the Artifacts
list and the Share dialog copies it together with the title: pasted into a
calendar invite, a document, an email, Slack or Notion it shows as the title
linked to the address, and where only plain text fits (an address bar,
WhatsApp, a terminal) the bare address is pasted. Copy link in the reader's
menu copies the address. Before the first published version Copy link copies
the reader link.
Links to a page, a version, a comment or a passage keep the reader link. The
command line and agents print it as the artifact's link (`share_url`); agents
also get it with the title as a Markdown link.

**Rotate the link** gives the artifact new words together with a new reader
link: the old words show "This link does not exist" from then on and are never
given to any artifact again. An artifact in the bin answers "does not exist"
on both links; restoring it brings its words back. Deleting it for good
retires them. Handing an artifact over to a new owner keeps its words, and an
imported artifact gets words of its own.

### Cover image and link previews

Every artifact has a **cover image**. When you share a public link in
Facebook, LinkedIn, Slack or Teams, that image, the title and the summary are
what the link shows. The cover comes from one of four places, in this order:

1. **author** — an image an Editor uploaded.
2. **extracted** — the image the document itself names for link previews
   (an embedded `og:image`). Other pictures in the document are never used.
   A version published before {{ brand }} stopped using other pictures keeps
   the cover it had until you publish a new version or upload a cover. When
   the document names none and you publish from the web editor, {{ brand }}
   uses a picture of the top of your document, laid out on a narrow page so the
   text stays readable at link-preview size; a document whose top part holds a
   table with more than six columns gets no such picture.
3. **rendered** — a screenshot {{ brand }} takes in the background, usually
   within a minute of publishing, of a version that has neither of the above.
   It is never taken when readers see their own data (`viewer`), when the
   artifact reads live data from tools, shared data from a table whose access
   rule depends on the time, or has a password; setting a password
   or switching to `viewer` later deletes these screenshots. Someone who may
   not see the artifact's shared data sees the generated card instead, and a
   public link shows the screenshot of shared data only when you allowed a
   public data snapshot. Until a new version's screenshot is ready the card
   keeps the previous one, unless the new version changed its queries.
4. **generated** — a card {{ brand }} draws from the title, summary, owner and
   instance name, so a link never shows a blank box.

Every cover is shown at 1200 by 630 pixels; a screenshot {{ brand }} took is 1200 by
900 (4:3), the shape of a card. Upload PNG, JPEG, WebP or GIF
files of about 2 MB at most. Setting or clearing a cover does not publish a new
version. Library tiles show the same image.

Set one when you publish, or later, from the command line:

```bash
agnes artifact create --html report.html --cover cover.png
agnes artifact cover set <id> cover.png
agnes artifact cover clear <id>
```

The editor's picture is taken when you press Publish and is skipped, without
stopping the publish, when the document starts with an HTML or diagram block,
an {{ brand }} suggestion is open or the picture takes too long. Each version has its
own: a new version published without one shows the generated card, and an
uploaded cover always wins. The picture shows the text at the top of the
document, so check it before you make a link public.

Or ask your agent: "use this image as the cover of my artifact". Clearing an
uploaded cover hands over to the extracted or generated one.

Cards in the Artifacts grid and on a space's home show a small copy of the
cover, made when the cover changes. A blurred preview shows first and the
picture follows. The grid fetches pictures only for the cards on your screen
and the next row, and the rest as you scroll. Reloading the page reuses the pictures your browser already
has, so the grid fills in faster. An artifact without an uploaded or extracted
cover keeps its page sheet. Older artifacts get their small copies in the
background over the next minutes after an update.

Only a public link without a password shows a preview. A link that needs
sign-in or a password shows none. The readable link shows the same preview for
such a public artifact; for every other artifact, and for a public link that
has ended or an instance that does not allow outside access, it shows a plain
{{ brand }} card that says "Open in {{ brand }}", without the title, the summary
or the owner. A preview that Facebook, Slack, LinkedIn or
another service has already copied cannot be retracted by {{ brand }}; those
services refresh it on their own schedule, so choose the cover before you make
a link public.

### Requesting access

If you open an artifact's link and {{ brand }} tells you that you do not have
access, you can ask the owner for it. Sign in, then use the request page at
[/artifacts-access](/artifacts-access) that the link sends you to, add a short
message if you like (up to 1000 characters) and send it. The owner is told
by their usual channels, and you see on the same page when the request is
decided. You ask only to read it; the owner chooses your role when sharing
(**Reader** unless they pick another). A declined request cannot be sent
again for seven days. You can only ask while you are signed in and hold the
current link; a link that was rotated no longer works for this.

An admin can open the page of an artifact that is not shared with them to
manage it, but cannot read its content. The artifact page, the quick look and
the version comparison (**Side by side**) then say it isn't shared with you and offer
**Request access**, which opens the same request page.

When your administrator has turned on the Request access context, the page also
shows who owns the artifact, who your request goes to and when the artifact was
last updated. If the owner cannot take requests, the request goes to the
instance administrators, who see it in {{ brand }} but are not notified
automatically. The owner's email is never shown.

### Answering access requests

As the owner you see pending requests in the **Access requests** section of the
artifact's page, which opens directly from the notification. Each row shows who
asked, their message and when. **Approve as Reader** gives them Reader access;
**Decline** closes the request.

Where the Share dialog is turned on, you choose the role instead: Reader,
Commenter or Editor, then **Share**. You can also answer straight from the
request email: **Share as Reader**, **Decline**, and the **Commenter** and
**Editor** links under them each open the request in {{ brand }} with that choice
made, and one more click shares or declines. Nothing changes until you click, so a link
that someone else opens, or a mail scanner follows, does nothing. If the
request closes while you are answering it, {{ brand }} refreshes its status
and removes the decision buttons. If the live-data account may not serve the requester, **Approve** is disabled with the reason and the request stays open; you can still decline it. If something blocks the live data for everyone, you can approve, and a warning says the person can open the artifact without the data. Approving someone whose earlier access ended opens the artifact again in the role you choose. The Inbox disables **Approve** the same way. If you change the artifact's sharing so the
person can already open it, the request closes by itself. Opening the artifact
to everyone or making it public counts too: a request email you received
earlier then opens a page saying the person already had access. Admins see and can
answer the requests of artifacts whose owner has been deactivated.
To check or share from a terminal, use `agnes artifact share ARTIFACT --user EMAIL --check` (nothing is saved) and `--skip-uncovered` (save everyone the live data may serve and list the others).
From a terminal, use `agnes artifact access-requests` (`approve --role commenter` gives a role other than Reader).

To hand an artifact you own to someone else, offer it to them; it changes hands only when they accept
and you stay an Editor. See [Handing an artifact to someone else](/documentation/artifact-ownership-offers).

Two more switches control comments: whether anyone who can open the
artifact may comment, and whether everyone sees all comments or each person
sees only their own.

## Comments and versions

The idea is simple: **the author publishes versions, everyone else
comments.**

- **Passage comment** — select text on the document and comment on it. Where your administrator has turned on Spaces, selecting text in the document you are reading shows a small **Comment** button next to the selection; it opens the review page of the version you are reading with the composer already holding that passage. The button does not appear when the document menu is hidden or switched off, or when you may not comment. If the passage is not in that version, {{ brand }} says so instead of guessing. Nothing is sent until you press **Comment** in the composer.
- **Passage link** — select text in the document you are reading and choose **Copy link** next to the selection. The link opens the version you were reading scrolled to that passage, highlighted for a few seconds, so it keeps pointing at the same text after the author publishes a new version. A link to a document that keeps its own place in the address (a tab, a view) keeps that place too. The link gives nobody access: whoever opens it still needs to be able to read the document. If the passage is not in that version, or appears there more than once, the document says so and stays where it is. Every reader gets the button, except while presenting or viewing as another person; in the classic reader it needs the document menu, and it is not offered when the author hides **Copy link** under *Menu shortcuts*. If your browser blocks the clipboard, the link is shown for you to copy. A passage link you already have still works with the menu off, and still lands on the passage when you first have to sign in or enter the document's password.
- **Document comment** — a longer note about the whole version, for example
  a full suggested rewrite. This is also what a reader's own AI assistant
  posts.

A page of a document with pages can be commented on too, through the API, the
`agnes artifact comment --page` command or your assistant: a comment names the
page and the revision of that page it is about, and the list of comments shows
one page at a time (the home page unless you name another). A decision can name
a page the same way. Comments and decisions on pages travel with an artifact
export and import.

Comments and replies are written in Markdown — headings, lists, bold,
`code`, quotes and links show formatted on the review page.

**Images in a comment.** Where your administrator has turned on Spaces, you can
add a picture to a comment or a reply: paste a screenshot into the comment box,
drop an image file onto it, or use **Add image** to pick one. PNG, JPEG, GIF and
WebP images up to 10 MB work (your administrator can change the limit). While
the image uploads, the box shows a placeholder; then it holds a line like
`![chart](agnes-asset:…)`, which shows as the picture once you post. Everyone
who can see your comment sees the image, and no one else can open it. Deleting
the comment removes its images. You need to be signed in: an anonymous visitor
of a public link cannot add images.

When you ask {{ brand }} in a [chat](/documentation/chats) to comment,
reply or publish a version for you, it first asks for your approval;
nothing lands until you allow it. When it uses its built-in artifact tools,
the card names the document and shows the text it is about to post; when it
runs the `agnes artifact` command instead, you approve that command as
shown. The result carries a link to the comment or version:
in a conversation opened from the artifact, {{ brand }} answers with it; in
any other chat you find it in the tool's result in the conversation.

On the review page, where you comment, links in the document open in a new
tab so you keep your place and any comment you are writing. Links to a
section of the same document still scroll to it.

The side panel lists comments newest first, so a comment you just posted
appears right below the box you wrote it in.

Write a comment and press **Post**; under a comment, **Reply** opens the reply
box and **Post** sends it. Under a comment you can also give a Reaction (thumbs
up, thumbs down or a heart), in the Comments section of the artifact's page and
in the editor's comments as well as in the viewer; see below. Every time on the
artifact's pages reads the same way: "just now", "12 min ago", the clock for
today, "Yesterday 23:10", "6 days ago", then the date. Hover a time to see the
exact date and time with its time zone.

The side panel shows comments of every status until you pick one. The
**Filter and sort comments** button, marked with a dot while it hides
something, opens a small menu: choose **Open**, **Addressed** or
**Dismissed** under *Status* to see only those. While a status is chosen, the
others are hidden along with their highlights in the document, the comment
count reads "3 of 12 comments", and a **Status: …** label under the button
names the choice; its × or **Clear filters** shows everything again. Your
choice is remembered in this browser. A comment you post is always shown, even
when the chosen status would hide it. The highlights in the document always match the comments the
list shows. Under *Order*, switch to **Oldest first** to read the comments in
the order they were written; a comment you post then lands at the end of the
list and the panel scrolls to it. A link to one comment always shows that
comment, whatever its status. Your status and order choices are remembered in
your browser for every artifact you review.

Click a passage comment in the side panel to scroll the document to the
quoted passage; its highlight flashes briefly so you can spot it. In a
document that carries two languages and shows one at a time, a comment made
on the hidden language highlights the same passage in the language you are
reading. In the artifact viewer the comment's card also says which version it
was made on, for example *on the English version*.

When the list has comments from at least two people, the **Filter and
sort comments** menu has a *People* field; click into it and the list of
people drops down. Pick
one or more people to see only the comments
they wrote or replied to (a mention does not count), search the list by name,
or choose **Me** for your own comments. You can combine it with the status
filter. Clicking an author's name in a comment or reply filters to that person
too. The comments that match stay whole, with the matching replies marked, and
the highlights in the document follow the filter. Remove a person with the
chip above the list, or use **Clear filters**.

On a phone the document fills the screen with a bar at the bottom. Tap the
comment count to read the comments full screen, and **Comment** to write
one on the whole document; with text selected in the document, **Comment**
writes one on that passage instead. Tapping a comment that quotes a passage takes you
back to the document at that passage, and **Back to comment** returns you to the
comment. A comment you have not sent yet is kept when you close the dialog.

When the comment flow is on, **Cmd/Ctrl+C** copies the selected passage while
your cursor stays in the comment field, and a copy button sits next to the
quoted passage. Selecting other text while a comment is half written keeps that
comment on its passage and offers to move it. **Cmd/Ctrl+Enter** sends the
comment or reply, and **Esc** closes an empty comment box. The passage lock is
on a computer, not on a phone. The document menu button shows how
many Open comments you can see, and its **Comment** entry reads **Open comments (N)**.
The count is on the document itself, not on its pages, and is left out when the
author hid the **Comment** shortcut or turned the menu off.

If {{ brand }} is restarting for an update when you send a comment or reply,
the review page says so, keeps your text and sends it on its own as soon as
{{ brand }} is back (it keeps trying for about three minutes).

As the author, read the open comments, publish a new version that takes
them into account, and mark each comment **Addressed** in that version (or
**Dismiss** it with a note). Readers of the link see the **current version**:
the newest one, unless an Editor chose **Make current version** on an older
one in **Version history**; going back to the newest is the same choice. **Compare
with current version** shows what changed between any version and the current
one.

A comparison can show the two versions side by side, as they look: the
blocks of text that changed are highlighted (green in the newer version, red
in the older one) and a small counter steps between them. Both versions
scroll together while **Scroll both versions together** is ticked; untick it
to scroll each one on its own. This works the same in the compare dialog on
the artifact's page and on the visual diff page of the artifact's link.

### Collecting answers from a form in the document

A document can contain its own form, for example a feedback form or a short
questionnaire. The author turns on **Readers may send answers from the
document** in the artifact's sharing settings; it is off until then.

A reader fills in the form and presses its send button. A small
{{ brand }} window opens showing who they are signed in as and exactly what
will be sent. Nothing is saved until they press **Send** there, and closing
the window sends nothing. A saved answer appears as a comment marked as a
form answer, so the author reads it with the other comments. Someone who is
not signed in yet is asked to sign in, and then presses the form's send
button again.

You can fill in and send the form from the review page too. While the form holds
answers you have not sent, the review page does not replace the document with a
newer version; it offers the newer version instead, so nothing you typed is lost.

The form's send button can be an ordinary submit button. Only pressing the
button sends the answers: pressing Enter in a field of the form sends nothing.

If the same person answers twice, their latest answer is the current one and
the earlier ones stay as history. The form does not show a previous answer
back. To keep answers private, turn off **Comments are visible to everyone who
can open it**: each person then sees only their own answer, and Editors see
all. Ask your assistant to build the form and to summarise the answers.

### Mentioning people and linking to a comment

Type `@` in a comment or reply on the review page and pick a name to
**mention** that person. They get an email and a notice in {{ brand }} with a
link to your comment; if they have Artifact updates, that notice can
come from their agent instead (see [Agents](/documentation/agents)). You can only mention people who can read that comment:
if comments are visible to everyone who can open the artifact, that is
everyone with access; otherwise only Editors and the person who started the
thread. The suggestions list offers an {{ brand }} administrator only when they have access of their own (owner, shared with them or one of their groups, and for a private thread, at Editor level); an administrator you type in by hand is still accepted. To bring in someone else, share the artifact with them first.

When someone replies in a comment thread you started or replied in, you may
also get an email with their reply and a link to it, if your administrator has
turned reply emails on. You never get an email about your own reply, and a reply
that mentions you sends you only the mention email. In **Settings →
Notifications**, under **Artifact comments**, choose what emails you: mentions
and replies (the default), mentions only, or nothing. Nothing also stops mention
emails; mentions still reach you in {{ brand }}.

Every comment and every reply has **Copy link**. The link opens the review
page on that comment; it does not give anyone access they do not already have.

**Commenting on a Page.** When Spaces are on, a Page of a Space has its own
review page, reached from **Comment** in the Page's menu. It looks and works
like the artifact's review page: select a passage to comment on it, reply, and
change a comment's status. Comments you make there belong to that Page and to
the version of the Page you are looking at, and the **Copy link** of such a
comment opens that Page's review page. Each passage comment keeps the quote
it was made on. Viewing a different version of the Page shows, for every
comment, whether its quote is still there, appears more than once, or is gone.

### Letting {{ brand }} fold a comment in

An Editor sees **Incorporate into a new version** on every open comment of
an artifact that still takes versions (not Final, not in the trash). It opens
a chat with {{ brand }} about that artifact, pre-filled with a request to
work exactly that comment into a new version and mark it addressed there.
The request is **never sent by itself** — read it, change it if you like,
and send it when you are ready; you can also type something else instead.
The comment's title is shown beside the chat's *Discussing:* line so you can
see which one the request is about.

{{ brand }} then reads the comment, edits the current source and asks for
your **approval** before it publishes the new version and again before it
marks the comment addressed — nothing is published or closed until you
confirm each step. The version's live queries are kept as they were. If the
link is **pinned** to an older version, {{ brand }} tells you that the new
version is published but the link still shows the pinned one, and moves the
pin only if you ask. If a comment cannot be opened (for example, it was
withdrawn meanwhile), the chat simply opens with its usual starter question.

When the content is ready for use, **Final** records that a creation phase is
complete. **Draft** means work in progress; neither status controls who can
read it. Sharing, comments and live-data permissions are separate.

Where redesigned artifact settings are enabled, the management page has three views:

- **Overview**: public summary and tags, comments, versions, decisions and readership analytics.
- **Connections**: knowledge links, Pages and Spaces. Space membership does not grant access to independent members; Pages inherit the parent artifact's access.
- **Settings**: sharing and comment permissions, reader experience, publication and validity, live data, Ask {{ brand }}, webhooks and ownership.

The right column shows saved access, named recipients where you may see them, owner, your role, live data and the content and design systems of the published version. Your private labels and watching options stay under **For you**. Collapsed sections summarize saved outcomes: **Spaces** names the spaces the artifact is in ("In 2 spaces: Sales, Q4", "Not in any space") or says it is a space and how much it holds, and **Sharing** adds the collaboration rules you changed from a new artifact's ("Comments private · Asks for answers"). Switching views or collapsing sections keeps unfinished settings; leaving the artifact asks before discarding them.

**Publication & review** saves **Draft** or **Final** with its validity settings. A reminder may use the instance default, be off or have a custom lead time; an administrator's enforced lead time cannot be overridden. Final remains editable and does not change sharing or live-data access.

**Reader experience** offers document only, a document
with presentation available from its menu, or presentation first. Reader-menu
actions and **Ask {{ brand }}** have their own labelled settings and save
actions. Hiding a shortcut changes its visibility, never its permissions.

Discussion, decisions, versions and readership are in **Overview**. Webhooks keep their receiver authentication header and separate signing-secret verification guide in **Settings**. Existing links to a
section still open that section. The right column holds owner and personal
context; personal labels and watches do not configure the document for other
people.

**Publication & review** contains the published phase, **Valid until** and
reminders. Owners choose a **Reminder agent** from the agents they can run;
an existing assignment is preserved when it is not in the available list.
When validity ends, the page flags the content for checking while
the reader link stays available. This does not change sharing or stop live
data. A space keeps each member's independent access permissions.

**Mark as final** applies to the current published version, not an unpublished
working copy. It remains a living artifact: you can edit it, publish updates
and organize its Pages or space members without reopening it as Draft.
The status stays Final unless you explicitly change it. Without this feature,
the existing Final content protection remains in effect.

**Sourced for the Brain.** When the Brain is on, marking an artifact Final can also make it a source for the Brain, a **Brain Artifact**. Every place that marks Final (the artifact page, the list, the status bar in the reader and the bulk bar) opens the same small window. It shows who can read the artifact, a **Sourced for the Brain** box that is ticked, and the artifact's **Summary**, which you can edit. Conversations check it before other artifacts, only for people who can open it, and read the summary to decide whether to open one; search and the Brain page show it next to the artifact. It is the artifact's own summary, so a change here shows everywhere. {{ brand }} picks the domain; you do not. Untick the box for a plain Final. Only the owner or an admin can source it; an editor sees **Ask the owner to source it for the Brain.** and the artifact is still marked Final. In a bulk action the box applies to all selected artifacts you own, and the summaries stay as they are.

A Brain Artifact shows a **Brain Artifact** badge with its domain and a **Remove** button for the owner, an admin or a Domain Owner of that domain. Removing it leaves the artifact Final and keeps an admin's batch from adding it again. Moving it back to Draft or to the trash takes it out of the Brain. Brain Artifacts are listed on their Brain's page and found first in search; nothing is pushed into conversations.

From the command line, `agnes artifact settings <id> --status final` adds it to the Brain unless you pass `--no-brain`; `--description "..."` sets the description. `agnes artifact brain add <id>` and `agnes artifact brain remove <id>` change it later. `agnes artifact list --in-brain "<words>"` searches only Brain Artifacts, and the `artifact_list` tool takes `in_brain`. The `artifact_settings` tool takes `brain` and `brain_description` with `status` final.

Under **Webhooks**, **Marked as final** can notify a receiver when Draft first
becomes Final. The notification names the version at that moment. Saving the
same status again does not repeat it; choose **New version** too if the receiver
should react to later updates. This is an integration hook, not automatic
publication to the Library or an external catalog.

### When your instance does not use Draft/Final

An administrator can turn off **Draft/Final status and valid-until dates**
for the whole instance (Instance settings, Integrations, Artifacts). While it is off:

- Readers see no Draft badge or bar, no expiry notice and no status or
  **Valid until** line in the reader menu or on guest pages.
- Authors see no status, **Valid until** or reminder settings, no **Mark as
  final** or **Reopen** actions and no status filter in the artifacts list.
  A Final artifact can be edited like any other.
- Setting a status, a valid-until date or a reminder from the API, the CLI,
  an agent or an older page is refused with `409 artifact_status_disabled`
  and nothing is saved. The same answer comes back for a list filter on
  Draft or Final and for a webhook or watch on **Final** or **Expiry**.
- No expiry reminders are sent, existing expiry items in your Inbox are
  hidden and webhooks or watches already set to **Final** or **Expiry** stay
  silent. Reminders and messages sent before the change are not recalled.

Nothing stored is deleted. When an administrator turns it back on, every
artifact shows its saved status, date and reminders again, and an artifact
whose date passed in the meantime gets one "expired" reminder. Moving an
artifact to the bin and restoring it still works and, as before, brings it
back as Draft without a date. Access end dates for people, groups or a
public link are a separate setting and keep working.

## Changing an HTML artifact from the command line

An Editor can publish a new version of an HTML artifact, not only of a Markdown
one. A designed page is usually published together with a Markdown companion,
the text agents read. `agnes artifact read --source` gives you that companion,
and republishing it as Markdown would lose the design, so read the page itself
with `--html`. An agent acting for you can do the same while it has Editor
access; an agent content editing grant lets it publish but not read the stored page.

1. Find the newest version with `agnes artifact versions <id>`. Use that number,
   here `12`, in every step, so the page and its companion come from the same
   version.
2. Read the page and its companion into files:

   ```bash
   agnes artifact read <id> --html --version 12 --all --raw > page.html
   agnes artifact read <id> --source --version 12 --all --raw > page.md
   ```

   A page over five million characters needs `--max-chars` as well. The second
   command prints `This is not the HTML page` when it found a companion. If it
   prints nothing, the version has none and `page.md` holds the HTML again:
   replace it with text you write yourself. Agents read that text, so it should
   say what the page says.
3. Change both files, so the page and its companion stay in agreement.
4. Publish them, repeating the summary, which a new version does not inherit:

   ```bash
   agnes artifact update <id> --base-version 12 --html page.html --markdown-source page.md --summary "What this document says" --note "What changed"
   ```

Tags, the design system, the content system and live-data queries carry over
when you leave them out. The cover does not: a new version takes the picture the
page itself names, or shows the generated card, and an uploaded cover stays. The
publish is refused with `base_not_head` if someone else published in the
meantime; start again from step 1 so you do not overwrite their change.

The rules for a page you publish are the same as for its owner. Live data for
each reader waits for the security check of the new version, and is shown only
if you are an approved live-data author. A Reader or Commenter cannot read the
stored page this way or publish; they can suggest the change in a comment.

Before you edit, ask how the document is made. If its owner generates it from
their own files, the next generated version replaces your edit, so a comment is
the better way to reach them.

`--html` needs the Space reader, which your administrator turns on. Without it
the command answers `404`.

### Changing only the text of an HTML artifact

When your administrator has turned on artifact edits, an Editor, or an agent the owner allowed to edit the
artifact's content, can change chosen text in a version of an HTML artifact without republishing the page.
Only the text you name changes; markup, styles and scripts stay as they are. How the page looks is not
checked, so look at the new version, for example with `agnes render <id> --version 13`: longer words can
wrap or overflow, and a script that reads the text can behave differently. The answer ends with a summary
line such as `v13 from v12: 1 text change, markup unchanged; the look was not checked.`

```bash
agnes artifact edit <id> --base-version 12 --old "Q3 revenue" --new "Q4 revenue"
```

Repeat `--old` and `--new` to change several places at once, or put the operations in a JSON file and pass
`--ops-file`. Your assistant does the same with its edit tool.

To see what can be changed, list the text of a version with `agnes artifact outline <id> --version 12`
(without `--version` it lists the version readers see). Each line starts with a span id you can pass
instead of the text: `--span <id> --span-new "Q4 revenue"`. Under it you see where the text sits: the
enclosing elements, the nearest heading and, when the same words appear more than once, which occurrence
it is and the text just before and after it. Anyone who can read the artifact can list it. Where knowledge
spaces are turned on and you may read the source (Editors, and assistants with a content grant), each text
also names the section of the page it belongs to, which you can read on its own with
`agnes artifact page section <id> home <section>`. It is left out when the page's headings do not match its
Markdown companion exactly.

- `--base-version` is the newest version; it makes sure nobody published in the meantime.
- `--from-version` picks the version whose page you edit. Leave it out to edit the newest one. To bring back
  the look of an older version with today's numbers, name that version: `--base-version 31
  --from-version 30` publishes version 32 built from version 30's page.
- Write the text exactly as a reader sees it, with the same capital letters, spaces and punctuation:
  `Tom & Jerry`, not the `Tom &amp; Jerry` of the page source.
- It must appear exactly once. When it appears more often you are shown the places, so you can add some
  of the words around it.
- It must sit inside one element. Text split by formatting, such as a bold word in the middle, has to be
  changed piece by piece.
- Text inside scripts, styles, comments, the page title, form fields, charts drawn as SVG and attributes
  such as alt text cannot be changed this way.
- A page with a Markdown companion gets the same change in its companion. When the companion cannot take
  exactly the same change in its plain text, nothing is published, so the two never disagree.
- The answer is a receipt from {{ brand }}: the version it published, which version it started from,
  fingerprints of the page before and after, whether the markup stayed exactly the same, and how many
  texts changed. When readers are pinned to an older version, it tells you they still see that one.
- The new version gets its own security review, like any other version.
- If the answer was lost, repeat the command with the same idempotency key. You get the first receipt
  instead of a second version.

The same edit can also change the title, summary or keywords, in the same new version, with or without a text
change. What you leave out keeps the newest version's value, also when `--from-version` names an older page.
An empty summary or keyword list clears it; a title cannot be empty. Where automatic summaries are on, {{ brand }} may write a new summary for a version whose summary you cleared, and keywords with it if the version has none; keywords you clear while the version keeps its summary stay cleared. Changing the title needs Editor access.
The receipt names what changed, for example `v14 from v13: 0 text changes, markup unchanged, metadata changed:
title, keywords; the look was not checked.` Access, data, mode and design are never changed this way.

```bash
agnes artifact edit <id> --base-version 13 --title "Q4 revenue review" --keywords "revenue, emea"
```

### Editing into a working copy

When your administrator has turned on the {{ brand }} panel, `agnes artifact edit <id> --base-version 12 --old "Q3"
--new "Q4" --to working-copy` changes a private working copy instead of publishing. Only you see it, readers
keep seeing the published version, and every change is kept as a revision. Use `agnes artifact outline <id>
--working-copy` to list its text, and `agnes artifact working-copy show <id>` to see its revision, the version
it started from and whether a newer version exists. `agnes artifact working-copy publish <id>
--expected-revision 3` makes it a new version and removes the copy; if someone published in the meantime it is
refused unless you add `--overwrite`. `restore --revision 2 --expected-revision 3` brings an earlier revision
back, and `discard` drops the copy. A working copy needs manage access to the artifact. On a Markdown artifact the working copy is your draft in the web editor (it needs the web editor turned on): {{ brand }} changes it one line of text at a time, you can undo each change, and publishing it, or opening it in the editor to catch up with a newer version, works as for any draft. Add `--working-copy-id`
(the id `working-copy show --json` prints) to `publish` so a retry after a success reports the same version.

### Composed artifacts: words, numbers and look kept apart

With the same switch on, an HTML artifact can also be published as a **composed artifact**: instead of one
page, you or your assistant send its parts, and {{ brand }} builds the page from them for each new version.

- **Content** is the text with simple tags: sections, headings, paragraphs, lists, tables, images, links and
  charts such as `<agnes-chart data="phases" type="bar" x="phase" y="weeks">`. It holds no scripts, no
  styles and no `style="..."`; {{ brand }} refuses those and says where they belong. Every block gets an id
  (`b1`, `b2`, ... or your own `id`).
- **Data** is named JSON tables (static datasets). Charts draw from them, and {{ brand }} adds a readable
  table under each chart. Everyone who can open the artifact can read its datasets, like its text.
- **Design** is the CSS, optionally on top of a design system pinned as `ds_<id>@<n>`.
- **Behaviour** is the page's own script, if it needs one. It reads a dataset with
  `Agnes.dataset("phases")`.

```bash
agnes artifact create --parts parts.json --title "Delivery plan"
agnes artifact outline <id> --version 1        # blocks, datasets and part fingerprints
agnes artifact part <id> --version 1 --part data --name phases
```

Changes are small operations on one part, sent with `agnes artifact edit --ops-file ops.json` or by your
assistant: change the text of one block, add, replace or remove a block, change one number in a dataset,
replace a dataset, or change a piece of the CSS or the script. To keep today's text with an older look, take
the design (and the script) from that version: `--take-design 30 --take-behaviour 30`. {{ brand }} refuses
it when the older look relies on blocks or datasets today's text no longer has.

The receipt lists every part with its fingerprint before and after and says whether the design, the script
and the structure of the text stayed the same, and which datasets changed. It speaks about the parts, not
about how the page looks: open the new version to see it.

**Lock the look.** The owner can lock the design and the script of the version readers see with
`agnes artifact lock <id>` (`--unlock` to remove it). While it is locked, anything that would change them is
refused, from anyone and any tool, including a whole new page or showing readers an older version with another
look; text and numbers can still change. The lock
does not freeze how the page looks: longer text or new numbers can still change it.

## Seeing a page in a browser

This is available when your administrator has turned on content and design separation for artifacts.

### What a render is

A **render** opens one artifact version, or one web address, in a headless
browser on the {{ brand }} server and gives back:

- a screenshot (PNG) for each screen size you asked for: `desktop`
  (1280×800), `tablet` (768×1024), `phone` (390×844) or your own `WIDTHxHEIGHT`,
  up to three;
- the errors the page logged to its console and the scripts that failed;
- requests that failed or answered with an error;
- whether the page finished loading or ran out of time, the address it ended
  on, and whether it is wider than the screen;
- for an artifact with live data, whether its numbers loaded. The render waits
  for the data the page shows, within its time limit, and lists each query as
  loaded, refused, failed, still running or not asked for by the page. A render
  whose data did not load counts as having errors, so "no errors" never hides a
  card that says Unavailable.

An artifact render is tied to the exact version and its content hash, so you
know which version the screenshots show.

A render helps you find defects. It does not prove a page looks right: one
browser at a few sizes can miss layouts, interactions and slow content.

### Asking for one

- **Agents** use the `artifact_render` tool and see the screenshots directly.
  An agent that built or changed an artifact should render it, look at the
  screenshots and quote the findings before it says the work is done.
- **From the command line**: `agnes render <artifact id or link> --viewport
  desktop --viewport phone`, or `agnes render https://example.com --url`. The
  screenshots are saved to the current folder (`--out` to choose another).

### Who can see what

- An artifact version opens with **your own** read access. When an agent
  asks, it opens with the agent's access, never more than the person it works
  for. If you lose access while a render runs, the page does not open.
- Live data in a render reads with the same access: your own rows when the
  artifact shows each reader their own data, and never more. An agent's render
  shows shared data the agent may read; data that belongs to each reader is
  reported as refused for an agent. If you sign out or revoke the token you
  asked with while a render runs, its data stops. A render of an older version
  whose queries differ from the current ones reports its data as refused.
- A web address opens with **no {{ brand }} sign-in at all**, and only where your
  instance lets agent sandboxes reach: addresses inside your network and
  cloud metadata services are always refused. When sandbox internet access is
  off, only artifacts can be rendered.
- Results and screenshots are visible only to the person or agent that asked,
  and they are deleted after a while (an hour by default).

### When a render does not run

A render that could not run says so with `status: failed` and a reason, for
example `timeout` or `runner_unavailable`; a request while too many renders
wait is refused with `render_queue_full`. That says nothing about the page
itself. A failed render is not retried by itself; ask again.

## Decisions

Comments say what people think; **decisions** record what was decided. Open
the **Decisions** card on the artifact's page to see them, newest first: each
has an outcome (accepted, rejected or deferred), who decided and when, the
version it belongs to and, when an Editor linked them, the comments it came
from. Expand a row for the full statement and rationale. Everyone who can
open the artifact sees decisions.

An Editor records them with **Record a decision**, edits or deletes them in
the expanded row, and can do so even after the artifact is Final, because a
decision is a record beside the document and never changes it. To replace an
earlier accepted decision, record the new one and pick the old one under
*Replaces*: the old one stays on the page, marked **superseded**.

A decision can cite the comments it came from. If you cannot see one of those
comments (comments are private to their authors on some artifacts), the
decision itself is still readable and that source shows as unavailable.

**Suggest from a version** asks {{ brand }} to draft decisions from what
changed in a version, its note and the comments resolved in it. The drafts are
only suggestions: nothing is saved until an Editor chooses **Review and accept**,
which opens the draft as an editable form, and then **Save decision**. A card's **Based on N
comments** expands to the comments the draft came from, and the same comments
can be read in the form's *Comments it came from* list. Decisions already recorded on the artifact are not proposed again. The button is greyed out when the instance has no
server-side model configured.

## Imported artifacts

An artifact can arrive from another {{ brand }} instance's export. Its
comments, replies, decisions and versions then show **Originally Alice, 3 Oct 2026**
next to the name of the person who imported them. The name and date are the
original author and time the export carried in. They are a claim from the
archive, not a local account, so {{ brand }} does not link them to anyone here.
The person named first (the local author or recorder) is whoever imported the
artifact. While an import is running, or after it failed, the artifact is not
visible anywhere, not even to its owner.

## Connecting Confluence for a knowledge import

Where your administrator has turned on the Confluence import, an admin finds **Import knowledge**
in the **⋯** menu of the [Artifacts](/artifacts) page header. It opens a panel that connects
Confluence Cloud, shows what it holds and imports one Space, in four steps: **Connect**,
**Inventory**, **Report** and **Import**.

- **Connect with Atlassian.** You are sent to Atlassian to approve read-only access, then
  returned to the page. The panel shows who is connected and to which site. It needs the
  Confluence OAuth client id in Instance settings under Integrations, the client secret (saved from the panel) and
  the public URL; the panel names whichever is missing.
- **API token.** The fallback, under **Use an API token instead**: the site, the email of the Atlassian account
  and an API token. It is checked with one read before it is stored.
- **One site only.** An instance connects only to the site named in Instance settings under Integrations, as
  **Allowed Confluence site**; with it empty every connection is refused.
- **Inventory.** **Start the inventory** reads the structure of Confluence and counts it:
  spaces (also archived ones), pages, folders, whiteboards and databases that have pages under them, and attachments. Page
  restrictions are read later, in the permissions step, for the spaces you select. It copies no page content. It can take a while on a large
  site, shows how far it is, can be cancelled, and picks up where it stopped when you start
  it again. If Atlassian asks it to slow down it waits and continues by itself.
- **Report.** What the inventory found, as the connected account sees it: totals, a table of
  spaces with their pages, attachments and who can read them, how old the
  pages are, the largest files, and groups an administrator asked to flag. Anything it could not
  read (a space or page Atlassian refused, or a part the Atlassian approval does not cover) is
  listed under **Coverage** and marks the report incomplete. If the connection to Atlassian drops, the inventory waits a minute and tries again; it stops only after ten failures in a row.
- **Import.** Pick one Space from the list (with its pages, files and size) and choose **Check the plan**.
  {{ brand }} reads the Space and shows what it would create: how many Spaces, artifacts and pages, what is left out,
  and the tree of Spaces with their sizes. Nothing is created until you choose **Confirm and start the import**;
  if the Space changed in Confluence in between, the import stops and you check the plan again. The Confluence
  Space becomes a Space in Artifacts, with its home page as the Space's own artifact. Each page under it with up
  to 100 pages in all becomes one artifact with a page tree; a page with more pages under it becomes a nested
  Space (up to three levels), and a folder is grouped the same way. Everything is owner-only, with every
  version of every page, the comments and replies, the original authors and dates, the files with their own
  names, and Confluence as its Origin. A Space only groups artifacts for reading and lists what is inside it; it
  does not share them, and sharing is a later step. The panel shows
  "Importing artifact 3 of 12" and, when it ends, links to the top Space and the artifacts and a list of what was left out and why.
  A page or folder with a restriction in Confluence, and everything under it, is never imported; neither is
  anything whose restrictions could not be read. A page whose content Confluence returns too large to read even one
  version at a time makes its whole artifact fail, with the reason in the list; the other artifacts still import.
  When something was left out, text that Confluence builds from
  other pages (page lists, includes, Jira) is replaced by a link to the page. A Child pages list becomes a list of links to the child pages imported into the same artifact, wherever it was in the page. A mention of a person becomes
  the text @ and their name (or @user: and their account id when the name cannot be read), a link to a known
  Confluence screen with nothing to open in {{ brand }} (a profile, a label, create page, search, a Space overview)
  keeps its text without the link, and links in comments are rewritten like links in pages. A link by page title
  (/display/) or to a blog post points to that page or post. A Confluence interface icon becomes its alt text;
  without one, expand and collapse arrows are left out and any other icon becomes its file name in brackets, such
  as [accept], which **Verify** lists as a difference. Any other link to Confluence stays a link.
  Stop the import at any time; run it again for the same Space to retry what failed:
  what is already imported is skipped. A slow or failed Confluence request is tried again a few times. If
  Confluence still cannot be reached, the import or a **Verify** check waits a minute and continues; after ten
  such outages in a row with no artifact or page finished in between, it stops with the reason unreachable
  (Confluence did not answer) or upstream_error (Confluence answered with a server error). A link between imported pages opens the imported page in {{ brand }}, also
  across Spaces and when the target Space is imported later; a page that was not imported shows a short notice
  with a link to the original while the allowed site is set. When every artifact imported from a Space is in the
  trash, **Import again** imports the Space as new artifacts. A new import of a Space whose earlier imported
  artifacts are in the trash stops before it creates anything: restore them, or delete them from the trash for
  good, and run the import again. With Sheets turned on, a Confluence database becomes
  a Sheet in the same Space: one header row with the column names, then one row per entry, people by name and
  numbers as numbers. Its page in the imported artifact links to the Sheet, and links to the database from other
  pages open that page. A Confluence link inside a cell becomes a link to the imported page in {{ brand }}. Files and
  links to other entries in a cell cannot be kept and are shown as their id. A database with more cells than a Sheet
  can hold, one Confluence will not list, or one imported with Sheets turned off stays a page that only links to
  Confluence, and the import reports it. Personal Spaces are not imported. It needs knowledge spaces and the Space
  reader turned on.
- **Verify.** Once a Space has been imported, **Verify** checks that nothing was lost before you switch
  Confluence off. It reads the Space in Confluence again, independently of the import, and compares it with what
  {{ brand }} stored: every page, every version (title, date, author and version message), the visible text, numbers,
  links, images, tables and code blocks of each version, every file version byte for byte, every comment and reply
  with its author, date and resolution, and every link between pages. It changes nothing. The verdict is
  **Nothing lost** only when Confluence returned every list completely and every item matches; anything it could
  not check counts against the verdict. A database converted into a Sheet is read again and compared cell by cell
  with the Sheet readers see; one that was not converted, a cell with a file or an entry link, a link in a cell to
  a page that is not imported, and a database page that does not link to its Sheet count against the verdict. Blog posts, whiteboards,
  embeds and comments on files are not imported, so a Space that has them is never ready. A content change made in Confluence after the import is
  marked as such, also when it happens while the check runs: before the verdict {{ brand }} reads every page's comments
  and files again and rereads what it stored. Only links to Confluence itself count against the verdict; links
  to Jira or Service Desk on the same site do not. A link to a page in another Space that is not imported yet is
  listed under its own heading with that Space's key; a link to a page that no longer exists in Confluence is
  missing. The panel lists what needs attention by kind (up to 200 of each) and
  offers the full check results as a download. A check is shown only for the Space's latest import; after a new
  import, verify again. Folders, whiteboards, databases and embeds are also looked up through Confluence's search of
  the Space; when the search fails, that part counts as not read completely. The check covers only the content the
  connected Confluence account can see, and a Space that keeps changing during the check should be frozen in
  Confluence first.
- **End import.** Disconnects Confluence and wipes the stored credentials for good. An import also closes by itself
  14 days after it was connected, whatever happened in between, so a forgotten connection
  does not keep access.

Stored credentials are never shown again, not even to admins.


## Exporting an artifact

An Editor (or an admin) can download a whole artifact as one ZIP file. Unzip it
and open the folder as a vault in Obsidian, or read it in any Markdown editor:
`Home.md` and one file per Page show what each Page displayed when you exported,
and a `README.md` explains the rest. Images, video, audio and files you uploaded to the
artifact travel in the `assets` folder, and the reading files point at them, so images show
in Obsidian; `--scope current` takes only the files the displayed versions use. When the artifact has comments or decisions,
`Comments.md` and `Decisions.md` list them for reading; they are copies like the rest. The same file carries every version still
kept, the trashed Pages, all comments, replies and form responses, decisions,
related links, the cover image and the artifact's settings, so another
{{ brand }} instance can import it. Run `agnes artifact export <id>`; the file
is named `<id>.zip` unless you pass `-o`, and the command prints its size and
how many versions, Pages, comments and decisions it holds. `--scope current`
exports only what each Page displays now, without the older versions and the
trash; the default `--scope history` keeps everything. This is available when
your instance has knowledge spaces turned on.

The reading files are copies: the import restores from the hidden `.agnes`
folder, never from them. If you edit, delete, rename or add a file next to
`Home.md` and import the ZIP again, the import is refused and names the files,
because your edits would be lost; export again or put the files back. Zipping the
folder again with your system's zip tool is fine as long as nothing inside was
edited. In the
reading files, a link to another Page points at that Page's file, so the links
work in Obsidian; a link to a trashed or unknown Page stays as written and the
README lists it. The kept versions under `.agnes` are never rewritten, and links
to a Page by an id from an earlier export keep working after you export and
import again. A ZIP exported this way cannot be imported by an older {{ brand }}
release. Archives exported
before the Space rename (format schema 2) still import. Archives in the oldest format
(schema 1) are not imported: export the artifact again from the instance that holds it.

Only names appear for people: the file holds no accounts, emails, groups,
sharing, reader link, password, webhooks or live-data settings, so it is safe
to keep as a record of the artifact but is not a backup of who may open it.
The archive is built from one consistent read and checked before you get it;
if a stored file is missing the export stops with an error instead of handing
you an incomplete ZIP. One export counts as one of your hourly ZIP exports, across all
artifacts.

## Importing an artifact

`agnes artifact import q3-review.zip` turns a ZIP made by `agnes artifact export` into a
new artifact that you own, with every version, Page, comment, reply, form response and
decision it held. The file is checked first and a damaged or oversized one is refused
before anything is stored; then the import runs in the background and the command prints
what it did. Until it finishes the new artifact is invisible to everyone, including you
in the list. Run `agnes artifact import-status <id>` to follow one you started with
`--no-wait`.

Importing the same file again returns the artifact the first run made instead of making
a second one, so a retry after a dropped connection is safe. Use `--as-copy` when you
really want another copy. You can run one import at a time.

What comes across, and what does not:

- Uploaded images, video, audio and files come across with the versions that use them and
  count against the new artifact's asset limits; an archive that would pass them is refused
  before anything is stored.
- Versions keep their exact content and their numbers, so a link to `/v/5` still opens
  version 5; a version the source had deleted stays a gap, including deleted last versions
  (a file exported by an older {{ brand }} continues after the newest version it holds). The pinned version, if
  there was one, stays pinned. Comments, decisions and their links to versions are carried
  over. A reference to a version the source had deleted is listed in the report.
- Names and dates of the original authors are shown as "Originally Alice, 3 Oct 2026"
  next to your own name: they are what the file says, not accounts on this instance.
- Reactions on comments are not exported or imported: a Reaction belongs to a person's
  account here, and the file carries only names, so an imported comment starts with none.
- Sharing, the reader link, passwords, webhooks and live-data settings are not imported
  and live data is switched off. Queries in the file are kept but inactive and listed in
  the report; publish a new version with them to run them here.
- A design system, content system or writing style is attached only if you can use the
  same one here; otherwise the report lists it as detached. A document whose HTML links a
  design system missing here is shown in a default look, with a bar that says so and links
  its Markdown version (in the viewer, a "Default look" mark next to its status), until you
  import or create that design system and publish again.
- Links inside the content that point at the source instance are left as they are and
  listed in the report.
- A version built from parts (a composed artifact) keeps its parts, so you can go on
  editing its text, data and design. If a version's parts cannot be kept (for example a
  version published before 17 Nov 2026 whose design listed its tokens out of order, or an
  instance that does not store parts), the version is imported as a plain page with the
  same look, and the report lists it under "kept as a page without their composed parts".

This is available when your instance has knowledge spaces turned on.

## Live data

An artifact can include named queries that run against the data in
{{ brand }} and fill charts and tables inside the document. There are two
ways they can run:

- **Shared** — the queries run once for everyone, under an account your
  admin manages, and every reader sees the same numbers. Good for a team
  dashboard. That account has to be able to read every table your queries
  use. The account picker on the artifact's Data panel marks an account
  that cannot, and switching to shared (or publishing a new version) with
  it is refused and names the tables; an admin has to give the account
  access to them. The account may serve only the groups an admin chose for
  it. Where **Live data decided per person** is on, a reader it may not serve
  reads the document without the numbers while the others keep them; through
  an agent, a team channel, monitoring or an app, everyone who can see the
  answer has to be in one of those groups.
- **Per reader** — each query runs as the person reading, so everyone sees
  only the rows they are allowed to see. Good for a "my accounts" report.
  Publishing per-reader data needs an admin to approve you as a live-data
  author, and each version is security-checked before its data is shown.
  The queries that run are always the current version's, so an older
  version shows per-reader data only while the current version's author is
  approved and its check has passed too.

The **Data** section header reflects the saved settings: **No live data**
when live data is off, **Same for everyone** with the refresh status for
shared data, or **Each reader sees their own** with data held or released
for per-reader data. Selecting another mode does not change the saved
settings until you choose **Save data settings**.

When a password is set or changed on the link, pages that are already open
stop getting live data at once, except for the owner and Editors; readers
reload the page and enter the password to continue.

To see whether each query of a report loaded and how long it took, run
`agnes artifact data-status ARTIFACT` or ask an assistant. It lists every
query with its state, its row count, when it last ran, how long the run
behind the numbers shown took and how the latest attempt went, a failed one
included. It never runs a query. Numbers each reader computes for
themselves appear only in that person's own browser, so a personal access
token or an assistant sees that they cannot be observed, not that nothing ran.

Live data is easiest to set up with an assistant: ask it to add live
queries to your artifact, or use the `agnes artifact data-settings` command.
A query over a warehouse table that is queried live can be published in one
step when you create the artifact: `agnes artifact create ... --queries q.json
--mode viewer --remote`. Live data for each reader (`viewer`) needs an author an
admin approved; if you are not one, nothing is published.

Each query returns at most as many rows as your admin allows per live-data
query (5,000 unless they changed it). A query can ask for fewer with its own
`max_rows`; one that names none gets the full allowance, including after an
admin raises it. Queries published before October 2026 had 5,000 written
in for them and keep that limit until you publish them again without
`max_rows`.

A query whose result would have more rows than that shows an error and no
numbers, never the first part of its rows: "query 'orders' returns more than
5000 rows; live data is never shown in part". The other queries of the report
keep working. A query that returns exactly the allowance is complete. To fix
it, sum or group the rows in the query, add a date the reader picks (a date
parameter), keep a top list to `ORDER BY … LIMIT 20`, or build a hosted data
App for a report that needs every row. An admin can also raise the allowance,
up to 50,000.

With shared data, publishing a report or a new version of it runs each new or
changed query once first. If one returns more rows than its allowance, the
publish is refused with that message and nothing is published. If the check
cannot run in time or the data source does not answer, the report is
published anyway and the publish answer warns that the query was not checked
(`agnes artifact create` and `update` print the warning). With per-reader
data nothing is checked at publish, because every reader's rows differ. When
a later refresh of shared data turns a query into this error, the report's
owner gets one notification in the inbox.

A report with shared data can only use tables that are in the catalog.
Publishing one whose query reads a table that is not, such as a local copy
nobody registered, is refused with the table named and marked "not in the
table catalog". Ask an admin to register the table, then publish again.

Per-reader data is the recommended mode, and a new report uses it unless you
name an account for shared data that covers everyone the report is shared
with. A report starts with live data off, so its numbers appear once its
queries are published and a mode is chosen. Per-reader numbers are computed
when a reader first opens the report: nothing runs when you publish. If the
version's security check is still running, the page shows the data as held and
loads the numbers by itself when the check passes. If your administrator has
turned on keeping readers on the last approved version, readers instead keep
seeing the newest version whose check passed, with its numbers, until the new
one passes; you and other Editors see the new version and a line saying which
version readers see and why (still being checked, flagged, waiting for an
admin, or its author is not approved). The version history marks that version
"readers see this version". The check is queued ahead of the
instance's background work, so it does not wait for that work to drain. A report built only from
{{ brand }}'s report components (`<agnes-kpi>`, `<agnes-table>`, `<agnes-chart>`, the
filters) passes the check at once; a report with scripts of its own waits for
the check to read them. For shared data, the first
run is queued as soon as the queries and settings are valid. A new version
with unchanged queries keeps its numbers; with changed queries the numbers are
computed again on the next open (per reader) or queued when you publish
(shared).

The author sets how often the data may be refreshed, no more often than the
floor an admin sets for the instance (every 60 seconds by default); a shorter
interval is refused. Until the next refresh
is allowed, *Refresh data* in the document menu stays greyed out and says, in
your local time, when it becomes available again; it turns back on by itself
at that time. While a refresh is running, *Refresh data* says *Refreshing
data…* and stays off until it finishes. When the data runs as each reader,
each number appears as soon as it is ready instead of after the whole
refresh; if you close the tab, the refresh starts no further queries. A
reload or a second tab that has no
numbers yet waits for that refresh instead of starting another one; a tab
that already has numbers shows those and does not wait. If the refresh runs
longer than the waiting limit (three minutes unless an admin changed the
query time limit), the waiting tab stops and shows the numbers it has so far;
refresh it again once the first refresh is done.

**Numbers an agent reads.** When your admin has turned on the faster
live-data opening, an agent, `agnes artifact query` or an MCP client reading a
report where each reader sees their own data computes the numbers fresh for
you every time it asks, the same way the page does, and keeps nothing. Each
read counts as one opening of the report against your daily limit for it, so a
repeated read or a retry counts again; filtering or picking your own dates
counts against your filter limits. Too many reads at once are refused with a
note to try again in a moment, and a spent daily limit says when it resets.
`agnes artifact data` lists such a report's queries as *computed on read*, and
*Refresh data* there stays for reports with shared data only. Reports that
read data from connected tools still answer an agent from the numbers last
computed for you, as before.

**Verified numbers.** A query can name an approved metric instead of
carrying SQL of its own. {{ brand }} then writes the SQL from the metric's
approved definition, and each number is marked *verified* only while the
approval still stands, the data behind it can be traced and it is fresh
enough. A number from your own SQL is never verified; if the approval is
revoked or the metric changes, its rows are withheld until you publish a new
version. A withheld number's tile says why it is empty, for example that the
certified query changed after it was certified. Readers open *Check numbers* in the document menu to see, on a page
the document's author cannot change, who approved the metric, how old the data
is and when it expires. This works the same in shared and per-reader reports:
a number is verified because of how it is computed, not because of who looks.
In a per-reader report each reader sees their own latest numbers on that
page, and a number that has not been computed yet is shown as pending; open
the document to run it. When a reader's access limits the rows or columns a
calculation could read, the number is marked *Verified calculation · your
data* (*Verified calculation · shared data* in a shared report): the right
approved calculation ran, but it covers only the data that access permits.
Numbers stored before this state existed need one refresh before they can
show it. A number that reads a remote table stays unverified. An approved metric is needed to publish one; ask the
metric's owner in the metric catalog. The owner can also let reports refresh
that metric's numbers when someone opens a report (**Refresh when a reader opens
a report** on the metric's page). The owner or an admin of a certified query
can do the same on the certified query's page. Only numbers from approved
metrics and from certified queries that are due are refreshed, a certified query
only while its certification is current and its daily check is healthy, or once
after it was certified again, and never numbers from your own SQL.

**Filters for readers.** An entry that uses an approved metric can let readers
narrow its numbers: list the dimensions in `reader_filters` (and set
`reader_time_range` to let them change the dates) in `queries.json`. The
metric's owner decides which of its approved dimensions readers may really
filter by, on the metric's page, and can switch that off at any time. A
reader's filter narrows what the entry already shows and can never widen it;
a filter that matches nothing returns no rows. A filtered number is verified
like any other and can be inspected in *Check numbers* while it is kept; the
filter a reader chose is shown separately from any limit their access puts on
the data. On a report where each reader sees their own data and that opens
all its numbers in one request (your admin's faster live-data opening), a
filtered number shows the same verification chip it would show otherwise, even
though it is computed for you at once and not kept; *Check numbers* stays
hidden on such a report, and a saved link to it explains that the report
computes your numbers when you open it instead of showing older ones. From the command line use `agnes artifact query <id> <name>
--filter region=EMEA --from 2026-01-01 --to 2026-04-01`.

**A date range readers pick.** When your admin has turned on reader
parameters, a query in your own SQL can let readers choose the period: it
declares `from` and `to` dates with a default and the earliest date allowed,
and the report's period control gets a *Custom range* with From and To (inclusive) dates
next to presets such as *Last 30 days*. The report opens on the default
period; each period a reader picks runs the query again, as that reader in a
report that uses each reader's own access, so what they may see still
applies. Numbers from your own SQL stay marked *Not verified*. A period
someone already picked is answered from a short-lived cache, and each new one
counts against the report's hourly limit. From the command line use `agnes
artifact query <id> <name> --param from=2026-01-01 --param to=2026-03-31`; a
relative date is written `--param from=date:months_ago:12`. One query
declares at most 20 parameters unless your admin raised the limit (up to
100); a lower limit set later never stops an artifact you already published. A
read-only report with a period control is an artifact; an app is for readers
who need to type free-form input or change data.

**Other choices readers pick.** The same SQL can declare other parameters,
such as a region or a list of accounts, and the report offers them with a
filter: `<agnes-filter param="region">` drives the parameter of that name on
the components listed in `for`, or with `scope="report"` on every component
whose query declares it. Without `multiple` the reader picks one value from a
list; with `multiple` (list parameters only) they tick several and choose
*Apply*. A text parameter that holds a month can add `"format": "year_month"`,
so only a month written `2026-01` (month 01 to 12) is accepted: a default,
an option or a reader's choice such as `2026-13` or `2026-1` is refused with
"must be a year and month YYYY-MM". The choices come from
`options="EMEA,US"` or from another query of the report with
`options-query` and `options-column`, and a search box appears when there
are more than six. A list parameter is declared as
`string[]` or `int[]` and goes in the SQL as `account IN ($accounts)`; order
and repeats do not matter, and a reader can pick up to 100 values. An empty
choice matches nothing unless the query guards for it with
`($accounts IS NULL OR account IN ($accounts))`; only then does the filter
offer *All*. The report opens on the published default, and each choice runs
the query again with the same access, cache and hourly limit as a period.
From the command line repeat the name for a list, `--param accounts=A
--param accounts=B`, or send an empty list with `--param accounts=list:`.

**Click a bar or a row to filter.** A bar chart or a table can set a
parameter itself: `<agnes-chart type="bar" drill="accounts">` or
`<agnes-table drill="accounts">` filters every other number whose query
declares `accounts` when a reader clicks a bar or a row (`drill-for="id,id"`
limits it to those components, `drill-column` names the column the value
comes from). The chart or table itself keeps all its bars and rows and
marks the picked ones; a line above it says what is selected and offers
*Reset*, which returns to the published default. A second click on the
picked value also clears it, and Ctrl or Cmd-click adds or removes one
value of a list. On a chart, *Choose values* lists every bar as a button
for keyboard and phone readers (200 at a time, then *Show more*). For a path such as account, campaign, ad
group, add `drill-clears="campaigns"` to the account chart so picking
another account also clears the campaign choice. Each click runs the
affected queries again with the same access, cache and hourly limit as any
other filter. A signed-out reader of a public snapshot sees the published
numbers with every filter, period picker and clickable chart or table
turned off and a note to sign in to filter them.

A query can also name a certified query by its slug, with fixed parameters.
It needs a current certification to publish. After that the report follows the
query: when the query is changed and certified again, the report shows the new
version at its next refresh, and nobody has to publish again. Until the new
version has run, or while the changed query is not certified yet, its numbers
are hidden, and so are they when the parameters stored in the report no longer
fit (the error names the parameter). While an admin has metric governance turned
off, the report does not take over a new certification. You get one Inbox
notification when a query your reports use is certified again: who certified it,
what changed and which of your reports use it. You do not have to do anything.

A date parameter can move with the day instead of staying on the publish day.
Write it as `"today"`, `{"days_ago": N}`, `{"months_ago": N}` (the first day of
the month N months ago, `0` is this month), `{"month_end_ago": N}` (the last day
of that month, `1` is the end of last month) or `{"year_start": N}` (1 January N
years ago). A negative N looks forward: `{"months_ago": -1}` is the first day of
next month. Dates are counted in UTC and worked out again at every refresh, so a
"current pipeline" with `"as_of": "today"` or "the last 12 closed months" with
`"date_from": {"months_ago": 12}, "date_to": {"months_ago": 0}` stays current
without publishing again. When a new UTC day changes the resolved dates, the
numbers of the earlier dates are hidden and the entry is refreshed when the
report is opened; while an admin has metric governance turned off they can stay
hidden until it is turned on again. A certified query that reads MCP inputs in
a report that shows each reader their own data is the exception while your
admin keeps last numbers (72 hours by default, off when set to zero): your
numbers from the earlier day stay visible, labelled with when they were
fetched, until the new day's numbers arrive or that time runs out. A refusal,
or a change to the query, its certification or your connection, hides them
sooner (see below).

To keep a report on the version that is certified today, use **Lock version** next
to the query in the report's **Data** settings (owners and Editors). The report then keeps that
SQL, parameters and inputs when the query changes; its numbers stay visible but
are no longer marked *verified* once a newer version exists, and they are hidden
if the locked certification is revoked. **Unlock version** makes the report follow the
newest version again: the numbers of an earlier version disappear until the newest certified
version has run, and stay hidden while the query is not certified or metric governance is
off. You cannot lock back to an earlier version. This is not the same as locking the look of an
artifact.

A number from a certified query is marked
*verified* only while that certification stands and its daily check passes.
When your admin has turned on MCP inputs for certified queries, a query that
reads inputs from MCP tools works in a report that uses each reader's own
access: {{ brand }} fetches those rows with the reader's own sign-in, and a reader
who is not signed in to the source sees a link to connect instead of numbers.
Such a query cannot be used with shared data.
On a report that opens all its numbers in one request (your admin's faster
live-data opening), such a query is fetched in that request too and nothing is
kept for the reader on the server: an input that fails shows that query's
problem instead of the reader's earlier numbers, and these numbers show the
same verification chip as after a refresh.
When a column the query reads is missing in every row the source returned to a
reader, that reader still sees the number, but it is *Not verified* and the
report names the column, for example `sales.amount`. Another reader with a full
answer is not affected, and the next refresh with a full answer clears it.
It does not matter which account runs it: a reader's own result need not equal
the certified reference answer.

When you open such a report again, or any report that uses each reader's own
access, it shows your own last numbers at once and fetches newer ones behind
them; the numbers update when the newer ones arrive. When those numbers are
older than one refresh period, are from an earlier day, or the last update
failed, the status bar and the artifact viewer's data menu say **Numbers as
of** *time* (the time the oldest number on the page was fetched), add **The
last update failed.** when it did, and name the numbers that are not shown or
not computed yet. Numbers from an earlier day keep the period they were
computed for: a report set to *today* shows yesterday's figures for yesterday
until the new ones arrive, and their verification says the dates moved. If
fetching newer numbers fails for a passing reason (the tool timed out, was
busy or over its limit, or returned only part of its answer), you keep seeing
your last numbers with a note about the failed attempt. Your last numbers are
kept for you alone, for at most 72 hours by default, and are checked against
your current access every time you open the report: losing access, a changed
query or a new certification hides them at once. Numbers from a table with a
row filter for you, or from a report that asks the warehouse with your own
account, are kept only for two refresh periods. When your admin has turned
keeping last numbers off, numbers from an earlier day are not kept: they are
computed again when you open the report. Numbers that need your own sign-in to
a tool are then not kept after a failed update; other numbers stay for up to
two refresh periods, as before.

**Report components.** When an assistant builds a report for you, it can use
ready-made elements for live numbers: a KPI card with a target, a table, a
chart and a provenance block. A KPI shows two separate things. *On track*,
*At risk* or *Off track* is the author's own assessment of the number against
a target the author chose. *Verified number*, *Not verified* or *Lapsed* is
{{ brand }}'s statement about where the number comes from (*Verified
calculation · your data* when the reader's access limits what it covered). A number is shown
as *Unknown* rather than green whenever the data cannot support a status.
Open *Check numbers* in the document menu to see the proof. For a number that
is not verified, that page says why (the data is too old, it reads a remote
table, it comes from the author's own SQL, or its approval was withdrawn) and
what to do next: refresh the numbers, ask the author to change the report, or,
when certification would help, choose **Request certification**. That opens a
short form where you choose what the number should come from, an existing
metric, a certified query or a new metric you describe. The report you came
from is recorded with the request, and if someone already asked for the same
thing your request is added to theirs as a vote.

In a report built from the starter, key numbers sit in a grid that wraps on a
narrow screen, and the kit keeps cards, tables and charts inside their
container; a design system can restyle the grid and card sizes.

A report can also offer filters, such as a region or a period. Choosing one
re-runs the numbers it covers and shows what was applied; while it runs the
cards say so instead of showing old numbers. A long period can take a few
minutes: the cards then say it is still running and fill in when the numbers
are ready, so there is no need to pick it again. A card the filter does not
apply to says which restriction stops it: the metric's owner has switched that
filter off, the number does not support that dimension, or the report does not
offer that filter for it. A target that ignores the filter says so. *Reset*
clears only that filter's choice: a filter on a choice from the author's own
SQL goes back to its published default, any other filter to the report as
published, and the other filters stay. *Check numbers* opens the proof of
exactly the filtered result.

**For authors: binding charts to their data.** For **Pick** and **Region**
to hand {{ brand }} the numbers behind an element, the element must say
which live query fed it. Put `data-agnes-query="<query name>"` on a chart
container, a card or a table, and `data-agnes-key="<row key>"` on anything
that shows one row — or call `Agnes.bind(element, name, key)` from the
document's script. A Chart.js or ECharts chart names the clicked bar by
itself; a hand-drawn SVG needs the key on each bar's group.

**Checking a number on screen.** KPI cards and tables built from the
report components also say which result, row and column each number comes
from. When you **Pick** such a number, {{ brand }} reads that cell again
itself, as you, and says whether the number on screen matches it
(*verified*) or not (*mismatch*); a number whose source it cannot read for
you stays unverified. On a report that opens all its numbers in one request,
{{ brand }} computes that query again for you when you ask, in a conversation
only you can read, and says when:
*mismatch* then means the current data differs from the page, which may be
because the data changed since the page loaded. Such a number is checked
only by its key or when the query returns a single row, and a number from a
query readers can filter or run with their own values, or one on a page of an
older version, stays unverified. If
the computation fails, the answer says so and never falls back to older
numbers. In your own markup, add the column with
`Agnes.bind(element, name, key, {field: "revenue", key_field: "region"})`.
An agent checking a report can do the same for every number on the page with
a render that asks for a trace.

### Numbers from your connected tools

When your admin has turned this on, a report can also take its numbers from
a tool you are signed in to, such as Linear or GitHub: open issues by
status, pull requests merged this month. The report asks the tool as you,
with your own sign-in, so you see only what that tool lets you see, and
nobody else sees your numbers. This works only in a report that shows each
reader their own data, and only with tools your admin has approved as
read-only. Anyone opening the report through a public link sees no numbers.

While the report is asking your tools, its status bar shows how far it has
got, for example **Fetching numbers from Linear and GitHub: 1 of 2 sources
done, 9 pages received**, then **Computing numbers…** while it works out
the figures. The line goes away when the numbers arrive.

The report's status bar tells you when something stands in the way, whether
or not the report shows its document menu:

- **Connect** *tool* **to see these numbers.** (with the tool's name, such
  as github). You have not connected that tool yet, or your connection
  expired. The **Connect** link next to it opens
  [Connections](/settings/connections) for that tool in a new tab; connect,
  come back and reload the report.
- **No access to** *tool* **for these numbers.** The tool, your access to
  it, or the report's permission to use it was turned off. Connecting again
  does not help; ask the report's author or your admin.
- **Numbers may be incomplete.** The tool returned more results than the
  report reads, or said itself that its answer was incomplete. The numbers
  shown are real but may undercount.
- **Daily limit reached for these numbers.** The report has used up its
  calls to the tool for today (the day is counted in UTC). It keeps showing
  the numbers from its last refresh, with their date, until they expire,
  which is at most two refresh periods after that refresh (for a certified
  query, the time your admin keeps your last numbers, 72 hours by default).

The **Connect** link shows once per tool, however many numbers on the report
need it. When several numbers hit the daily limit, the artifact viewer dates
that notice from the oldest of them.

When a tool answers that it has too many requests and says how long to wait,
the refresh waits that long and asks again, as long as the wait ends within
the refresh's time limit, so the numbers can take a few seconds longer to
appear instead of failing.

When the last refresh failed for a passing reason, such as the tool being
slow or busy, the report keeps showing the last numbers it had, with their
date; the document menu says they are from an earlier refresh.

When your admin changes something on the {{ brand }} side (turns the feature
or the tool off, removes your access, or you disconnect the tool), the report
stops showing those numbers the next time it is opened. Signing in to the
tool again also computes your numbers afresh; the automatic renewal of your
sign-in does not. A change made inside the tool itself, such as being
removed from a Linear team, shows up only when the report next asks the
tool, which is at most two refresh periods later.

Asking a tool page by page is not an exact snapshot: an item that changes
while the report reads can be repeated or missed. Use these reports
for an up-to-date view, not as a record you need to reconcile to the last
item.

### Keep my numbers ready

A report where everyone sees their own numbers computes them for you when you
open it, which can take half a minute when {{ brand }} has nothing kept for
you, for example after it restarted. Where your administrator turned this on,
the report's data menu offers **Keep my numbers ready**, and after a slow open
it asks *These numbers took 34 s. Keep them ready?*

When you switch it on, {{ brand }} keeps your numbers for this report encrypted
and computes them again each working-day morning with your own sign-in, also
while you are away. It hands them only to you, in your own browser: no
colleague, author, admin or agent can read them. When you open the report you
see them at once, labelled *Prepared for you today 6:12 · only you can see
this*, and the usual refresh then replaces them with fresh numbers.

- Kept numbers are valid for at most 72 hours after they were computed.
- Morning preparation pauses when you have not opened the report for three
  working days (weekends do not count), after three failures in a row, or when
  the report's daily limit is used up; your next open resumes it.
- When the author changes the report's queries, its data mode, or you sign in
  to the tool again, nothing is prepared until you confirm: the report says
  *This report changed. Keep your numbers ready?*
- When your sign-in to the tool expires, the report asks you to reconnect.
- **Stop keeping my numbers ready** deletes your kept numbers at once.
  Disconnecting the tool on the connections page does the same for every
  report.

**Reports kept ready with this sign-in** (`/me/prepared-numbers`) lists the
reports {{ brand }} keeps ready for you, with **Stop keeping ready** for one and **Stop for all
reports**.

### Actions in a report

When your administrator has turned report actions on, an author can publish
**actions** with a version: each one pins an agent you are allowed to run
(for example one that files a task in your tracker) and a task written in
the author's words with `{alias}` placeholders for numbers from the report's
queries. Save them in an `actions.json` list of `id`, `label`, `agent_id`,
`task` and `inputs` (which maps each alias to a query name of the same
version) and publish with `agnes artifact update <id> --actions actions.json`
or the `actions` field of the API and the `artifact_update` tool. A doubled brace writes a literal
brace. Each placeholder is replaced by the numbers as plain text: a single value
as itself, one row as `column: value` pairs, and several rows as a header line of
column names followed by one line per row with the values separated by ` | `. A
note says how many rows are shown when the result was cut, and `no rows` appears
when the query returned none.

A reader opens an action from the report: the author puts
`<agnes-action action="file-issue" label="File an issue"></agnes-action>` in
the document, which draws a button that opens {{ brand }}'s own action page in a
new tab (`/artifacts/<id>/actions/<action id>`). The button only opens that
page; it shows no status and carries no numbers. To use a particular
result of a filtered table or chart, the author can add
`results="revenue=<result id>"`, which hands over only that result's opaque id.
The page names the agent and shows nothing else until the reader prepares the
action.

A reader **prepares** an action first. {{ brand }} takes the numbers from
that reader's own results on the server, never from the page, and shows the
task as the author wrote it with those numbers in it, how many rows each input
has, whether it was cut short, whether the numbers are verified and when they
were computed. The result is a private preview that only that reader can open,
valid for ten minutes; preparing again replaces it. If the report was
republished while the page was open, preparing is refused and you open the
action again on the current version. Nothing is recomputed between the preview
and the chat.

**Open in chat** starts an ordinary conversation with the pinned agent and
puts the task in the message box, under a line saying it is a task proposed by
the report author. Nothing is sent: you can read and edit it, and it goes only
when you press Send. After that it behaves like any other chat, with your own
permissions and the usual approval for anything that changes a connected
system. Opening is refused when the preview expired or was replaced, the report
was republished, you no longer have access to the numbers or the agent, or the
link also names a conversation, comment, question or agent.

Publishing a new version without `actions` keeps the previous version's
declarations, also while an administrator has report actions turned off, so
nothing is lost while the feature is dark.

Actions need an agent the reader may run. Read what a version declares with
`agnes artifact actions <id>`.

## The Artifacts page

### Views

Tabs above the list are views of your artifacts: **All**, **Mine**
(what you own), **Shared with me** (what was sent to you or one of your groups),
**Watching**, **Recent** (what you opened lately), and for admins **All on
instance** (while super admin mode is on, only a super admin can open it). Each
starts from its own, empty set of filters. **Shared with me** leaves out what
everyone on {{ brand }} can open; those are in **All**. Search sits in the page
header, and the tab row stays at the top of the page while you scroll.

Artifacts opens on the view you used last, among **All**, **Mine**, **Shared
with me**, **Recent** and **All on instance**. A link that names a view, such as
**All artifacts** on Home, opens that view instead. The choice is kept in this
browser only.

An admin's extra reach over other people's artifacts belongs to the browser and
to a full-surface personal token, such as the one-hour one `agnes auth elevate`
adds. A chat agent, an MCP connector and the token
`agnes auth login` stores see artifacts as any other person would, so someone
else's private artifact is not found there and **All on instance** is refused. A
chat cannot be opened about an artifact that is not shared with you, even from
the browser, because its agent could not read it.

The **⋯** menu next to **New** opens **Systems** and **Trash**. **Design systems** lists the design systems your
artifacts can use, with a link to each one's style guide; **New design system**
creates one there, and admins can add the starter set that ships with
{{ brand }}. **Content systems** lists the document types (the outline a
document follows) and writing styles (how its sentences read) you can use,
built in and from the Store, each with a link to its guide.
**Trash** holds what you moved to the trash.

The public design-system gallery on the reader host shows the most recently
updated systems first, up to 200 at a time. Select **Next page** to browse
older systems. A system edited while you browse moves to the first page;
start again from the gallery if you need to see those changes. If a later
page has no more systems, select **Back to the gallery** to start again.

#### Saving a view

The filters you apply sit together in one bar under the search box. When you
want to come back to them, select **Save as view** at the end of that bar (or
**+** after the tabs). The bar becomes the new view: a name and an optional
description, then **Create view**. Under the description a note says which tab
the view starts from and any sort, grouping or hidden fields it will keep.
Below that sit the view's filters as chips: select a chip to change it, its
**×** to remove it, and **+** (**Add filter** while there are none) to add
another. The icon at the end of that row is **Display**, for the view's
order, grouping and fields.
While you create or edit a view, the search box and toolbar step aside. A view
keeps the tab it starts from, its filters, its sort and its grouping and fields.
The List or Grid layout is not part of a view: it is one choice for every tab.
It does not keep a search; if one is active, the note says so. Each view needs its own name. The view becomes a tab of its
own, named on the page with its description; when there are more views than
fit, the rest wait under **more** after the tabs. Systems and Trash cannot
be saved as views.

Change a saved view's filters, sort or display and **Reset**, **Save as new
view** and **Save view** appear in the filter bar: put it back as it was, keep
the changes as a second view, or update this one. If you move to another tab
first, the changes wait for you, and a dot on the view's tab marks it as
changed until you save or reset it. Point at the open view's tab
and a small pencil appears: it opens the same bar to rename the view, change
its description or filters and **Save view**, or **Delete view**; **Undo** in
the message brings a deleted view back. When tabs do not fit,
the rest wait in the **more** menu after them, built-in tabs included; when
the open view is in there, the menu is highlighted and offers to edit it.
On a phone, one menu holds every view, Systems and Trash.
Grouping and fields on the built-in tabs belong to each tab, so grouping Mine
does not regroup All. A link to a saved view opened in a browser
that does not have it shows its filters and says so. Saved views
are yours alone and, for now, stay in the browser you made them in.

### Search, filters and sort

Type in the search box to search titles, summaries, owners and the text of the
documents; the list updates as you type. When a search matches inside a
document, the matching passage is shown under the title.

**Filter** (or press F) works like the filter on the [Library](/library). It
lists the things you can filter by: **My labels** (your own, private; they
can be put on apps too, see [data apps](/documentation/data-apps)),
**Kind** (artifact, space, report or app; space only when your instance has
Spaces on, report only when it has metric governance on), **In space** (the
spaces an artifact sits in), **Status** (draft or final), **Data** (live or static), **Owner**, **Agent**,
**Tags** (the public tags an artifact carries, the same for everyone, unlike
your labels; where the web editor is on, clicking a tag on an artifact's page
or in the list filters the list by it, and clicking it in the list again
removes that filter), **Access** (private, selected
people, everyone or a public link), **Edited** (today, the last 7 days, the
last 30 days, or older than 30 days) and **Comments** (has open comments or
not). Where Confluence import is on, **Origin** narrows the list to what people made, what agents made, or what was
imported from Confluence or Notion; it lists only the origins your artifacts have, and its counts ignore your own
Origin choice so you can switch between them. Pick one to see its values and how many artifacts each would show with
your other filters. Status, Data, Access, Edited and Comments always list all
their values, so the menu reads the same every time: a value with nothing in
it right now shows 0, muted, and you can still pick it, for example for a
saved view that should catch artifacts with open comments when they come.
My labels, Owner, Agent and Tags list only the values your artifacts carry.
**Edited** takes one range at a time, since a shorter range sits inside the
longer ones; select the chosen one again to clear it. Elsewhere, tick as many
as you like. Several values of one filter show artifacts
that match any of them; several filters show only artifacts that match all of
them. **My labels** and **Tags** can also ask for all of the ticked values: a
switch at the top of their list chooses between **Any** and **All**. My labels
start on **All**, Tags on **Any**, and the chip says which, such as "My labels,
all of: board, q3". **Clear all** removes every filter at once, and **Undo** in the
message that follows brings them back. Each filter you use appears as a chip under
the search box, such as "Owner: You, Priya Raman" or "My labels, all of: board,
q3". Select a chip to change its values, its × to remove it, or **Clear
all**.

The list loads 200 artifacts at a time, in the current order, and loads the
next ones as you scroll to the end (or select **Load more**). The line under the
list says how many of how many are loaded. A search, a single tag and a label
look through everything; the other filters look at the loaded artifacts, and a
count with a + means more may match further down.

**Display** first chooses the **Layout**: **Grid**, the default, where each
artifact is a card that shows its cover image, or a sheet with its title and
summary when it has none, or **List** (a table). The layout you pick applies on
every tab and is remembered in this browser. An admin can turn off the
`artifact_static_previews` switch to show a live, read-only preview of each
artifact instead; a live preview loads once its card comes on screen and is let
go when it scrolls away, and live data and the reader menu load only when you
open the artifact itself. Select a card or a row, anywhere outside its checkbox and buttons,
to open the artifact in a new tab; its **…** menu has **Open settings** for its page.
A trashed artifact cannot be opened, so its card or row opens its details
page instead. Each card has a checkbox
in the corner of its preview, shown on hover and on every card once you have
ticked one, for the same actions on several artifacts as in the list. Once
you have ticked one, selecting another card or row ticks or unticks it
instead of opening it. When an artifact has an uploaded or extracted
[cover image](#cover-image-and-link-previews), the card shows it instead of the live preview. A card shows a plain
placeholder when there is nothing to preview, for example in the trash.
With the web editor on, a card also shows the artifact's tags by default; untick **Tags** in Display to hide them. Summary, my labels and marks stay off cards until you tick them.

Display then sets the order under **Ordering**: last edited, created, title or
most opened, and best match while you search. When the order is not the default, Display
carries a dot and the bar above the list says so (for example "Sorted by
title"). Display also groups the list by status,
owner, agent, label, access or when it was last edited, each group with a count
that you can fold away, and chooses what each artifact shows: its status,
tags, my labels, summary, marks (new, live data, open comments, link warnings), who made
it, who can open it, how often it was opened (on artifacts you manage with
readership on; off by default — or on every artifact you can see, unless your
administrator has turned off open counts), and when it was created or last edited. An artifact with
several labels appears under each of them, and labels are ordered as in your
**My labels** list, most used first. {{ brand }} remembers your display
choices in this browser, and **Reset to default** brings back the usual view.
**New page** opens a dialog to upload an HTML or Markdown file or paste
Markdown, with who can open the link, a document type, a writing style and a
design system. Publishing opens the new artifact. On the Systems tab,
**New › New design system** creates a design system instead.

**What can you make here?** (the ⓘ button) lists what you can ask for, under
**Pages** (Report, Deck, Living page, Live dashboard) and **Apps** (Team tool,
Form). Pointing at one shows a short animation of the result and the prompt;
**Ask {{ brand }}** opens a new chat with that prompt filled in, and the copy button
copies it. Where Apps are off it's called **What can artifacts do?** and lists
the pages only. When All or Mine is empty, the same choices show
in full, with **New page**.
**My watches**, in the **⋯** menu next to **New**, opens your [watches page](/me/artifact-watches), where
you choose where notifications go.

If nothing matches, the page says which filter to remove to get results back.

The address of the page holds the whole view, so you can bookmark a filtered
view or send its link to a colleague, and it survives a refresh.

### What a row tells you

Each row starts with a coloured dot for its status: green for final, grey for
a draft. Then come the title, its tags and a one-line summary, who made it
(an agent shows with its own mark, and whose agent it is), who can open it,
and how long ago it was last edited; hover a date to see the exact time. Small
marks appear only when they apply: **New** (shared with you and not opened
yet), live data, the number of open comments, and for your own artifacts a
password or a public link that expires soon.

When your instance has metric governance on, a page whose current version has
at least one query bound to an approved metric or a certified query is a
**report**, and its row says "Report · 3 verifiable numbers". The count is the
number of bound queries, so two on one metric count twice. It tells you the
page can show verified numbers, not that they are verified right now: that is
judged each time the page is opened. Pick **Kind: Report** in the filter to
see only reports (pages still include them); a page that only uses its own SQL is not one.

The eye at the end of a row watches the artifact, your own included: you hear
about new versions and comments on your default notification channel, which
you choose on your [watches page](/me/artifact-watches). The first time you
watch something without a channel, a dialog asks where changes should go: one
of your channels, or a new one (your agent, or a URL of yours). Your first
channel becomes your default, so the next watch is one click; watching through
another channel leaves the default as it is, and **Make default** on your
watches page changes it. On everything you
watch the eye sits on a filled background; select it again to stop.

Your agent's answer reaches you in your Inbox, or in Telegram, Slack or Google
Chat once {{ brand }} can reach you there; a choice you can't pick yet says what
to do. A channel that keeps failing pauses itself, and the watches page shows
the last error, such as the HTTP status a URL answered; a redirect counts as a
failure.

A channel that posts to a URL of yours can send one extra request header with
every delivery, for a receiver that wants an API key (`Authorization` or an
`X-…` header). The watches page shows the header's name, never its value. You
set it in the dialog or on the watches page by filling **Auth header name** and
**Auth header value** when you choose a URL; leave both empty for no header. To
replace or remove it later, use the command line (`agnes artifact channel add`
and `agnes artifact channel update`, with `--header-stdin` so the value stays
out of your shell history) or ask your agent.

When your admin has turned on channel editing, **Edit** in a channel's ⋯ menu
on the watches page changes its name, how often it sends, its auth header and, for a
URL channel, the receiver URL; for an agent channel, what the agent does and
where its answer goes. Every artifact that uses the channel follows the change,
so a new URL needs no re-watching, and the signing secret stays the same. The
auth header is tied to the URL it was set for, so when you change the URL of a
channel that has one, enter the header again or remove it. After a URL change,
**Send test** checks the new receiver. On the command line:
`agnes artifact channel update NAME --url URL`.

When a watch hands a change to your agent, the run works from titles and text other people wrote. It can read with your access and tell you about the change, but it cannot use your approvals in advance, change settings, write memory, use web access or tools of outside servers, or hand work to another agent.

On your own artifact's page, the **Webhooks** section says while closed how
many webhooks and watches it holds ("2 webhooks", "0 webhooks"); on an
artifact someone shared with you, **Watch this artifact** says "Watching" or
"Not watching". The **Webhooks** section sends a signed notice to a
URL of yours when a version is published, someone comments or reads, the
artifact is about to expire, a measured visit ends, or a certified query it uses
is certified again (off unless you pick **Certified query certified again**). Enter the receiver URL, pick the events and select
**Add webhook**; **Send test** tries the URL first. When Artifact updates
are on, the form is for URLs only, because that agent already follows your
own artifacts; webhooks that point to your agent from before stay listed and can
be removed. A receiver that needs its own key takes the same optional **Auth
header** (name and value) as a channel: it is stored encrypted and never shown
again, and the table lists only its name. The value is sent with the test too.
While the artifact's owner is deactivated its webhooks send no notices; they send
again once the account is active or the artifact has a new owner. **Send test**
still sends.

To reuse a channel you already set up on your watches page, your agent or a URL,
select **Use a saved watch channel** in the same section instead of pasting the URL
again. The dialog starts on a channel this artifact doesn't use yet; channels
already on it are marked and can't be picked twice.

When your admin has turned it on, a watch on an artifact you own or edit can
also tell you about **Read** and **Expiry** through one of your saved channels,
so you don't paste the same URL into every artifact's webhooks. The watch
dialog offers the two only on artifacts you can manage. If someone removes
your Editor role, that watch keeps telling you about new versions and comments
and stops telling you about reads and expiry.

### Time and scroll

With **Access analytics** on, {{ brand }} also measures how people open the artifact:
readers of a public link anonymously, signed-in readers by name. For each load of the document you see
when it started, its label, the Page, the **active time** and the **scroll
depth**. Readers see the notice "Reads, time and scroll depth are recorded".

- **Active time** counts seconds while the tab is visible and the last input is
  under a minute old. **Scroll depth** is the furthest position reached, not
  proof of reading; "not measurable" means the document has several scrolling
  blocks or ran as a presentation.
- A **UTM label** names a channel, such as `utm_content=acme-jana`. Anyone can
  change it and a forwarded link carries the same label, so two people can share
  one label. Do not put an email address in it. Build a link with
  `agnes artifact utm-link <id> --content acme-jana`, or ask your agent. In the
  web, use **Tracked links** in Access analytics.
- A visit is one load: a reload or another Page is another visit, and the label
  follows links to the same artifact's Pages.
- A visit ends 15 minutes after the last report. A load with no input, such as a
  mail scanner, is hidden from the list unless you ask for it
  (`agnes artifact visits <id> --include-uninteracted`).
- Subscribe a webhook to **engagement** to receive the label and numbers when a
  visit ends. It carries no document content and no name, only whether the reader was signed in.
- These numbers come from the reader's browser, so they are a signal, not proof.
  To try your own artifact as an anonymous reader, use a private window with a
  public link; your own opens while signed in are recorded under your name.
- Everyone who opens the artifact is measured while Access analytics is on, not
  only readers of a public link. A signed-in reader is recorded by name and shows
  in the **Reader** column; a public-link reader shows as Anonymous. An admin's
  view-as open is not recorded. Readers see "recorded under your name" in the
  notice and the reader menu. A webhook delivery says only whether the reader was
  signed in, never who.

Visits are kept for a year by default, and a ZIP transfer does not carry them.

### An artifact's details page

Select **Open settings** (or **Open details**, if you cannot edit the
artifact) in a row's or card's **…** menu to open the artifact's own
page, in the same tab. There you share it, set it as draft or final, watch it,
read and answer comments, see its versions and, if you can edit it, change its
settings. The page's **⋯** menu has **Rename…** (if you can edit it), and the
**My labels** section lists the private labels you put on it. Add a label by
typing it and pressing Enter, and remove one with its ×. A label is at most
40 characters. Only you see your labels, and selecting one opens the list
filtered by it.

The **Summary and tags** section shows the artifact's **tags**: public words
that everyone who can open it sees in the page header and can filter the list
by. If you can edit the artifact, **Edit tags** changes them at once, as a
comma-separated list of at most 20 tags of at most 40 characters, without
publishing a new version. A new version keeps the current tags unless you send
its own; send an empty list to remove them all. The **Artifacts** link at the top of the page brings you back
to the same list.

The **Systems** box in the side panel shows the **Content system** and the
**Design system** the current version was written with, by name and version
(for example "Product proposal v3"). Each links to its page under
[Systems](/artifacts?view=systems). When the system no longer exists or you
cannot see it, the row shows its reference without a link; a version written
without one has no row.

The **⋯** menu on a row also has **Edit my labels…**, which opens the page at **My
labels**, and **Share…**, which opens it at **People & access**. **Add my label…** on
the bar for ticked rows adds a label to all of them. While you filter by labels,
those labels are shown first on every row.

### The artifact viewer

Where an admin has turned on the new artifact viewer, selecting an artifact
on the Artifacts page opens it in {{ brand }} on the whole screen, with live
data and forms working as on its own link. A slim bar on top has Back, the
title, its status, the version picker (pick an older version to read it in
place), **Ask {{ brand }}**, **Present** (full screen, Escape to leave),
**Share**, a **⋯** menu with the links to copy, **Watch…**, **Settings…**,
**Rename…**, the link and password actions and the trash, and the panel
button at the far right. Where the web editor is on, an Editor also sees a
pencil: it opens the editor, or editing with {{ brand }} when the page has
content the editor can't keep, and on a Final artifact it opens Settings so
you can reopen it as a draft first. One notice under the bar tells you what changed
since you last looked, that you are on an older version, that someone asked
for access, or that the artifact is in the trash. The panel button opens the
panel on the right, next to the artifact (on a smaller screen the left menu
folds while it is open), with four tabs: **Comments** (narrow them with the filter
button), **Versions** (with **Compare**), **Decisions** and **Details**
(summary, related artifacts, facts and your tags). In **Comments** the box
for a new comment sits at the top. While the tab is open, selecting text in
the artifact puts it straight into that box; if you have already started
writing, your comment stays on its passage and **Move it there** moves it to
the new selection. The filter button narrows comments by status and by the
people taking part, and the display button orders them. The default is
document order: comments on the whole page first, then passage comments in the
order their highlights appear, then comments whose passage isn't on the version
you're reading. Newest first and oldest first are the other choices. Clicking a
highlight in the artifact scrolls the panel to its comment, and **Reply** works
on resolved and dismissed comments too. **Settings…** opens one
sheet for who sees it, comment rules, lifecycle, readers, Ask {{ brand }},
live data, who opened it and notifications; each change applies as soon as
you make it, with no Save button.

Under every comment and every reply you can give a Reaction: thumbs up, thumbs
down or a heart. All three always show under every comment and reply: a
Reaction nobody gave is a faint grey icon, and once someone gives it, it turns
amber (the thumbs) or red (the heart) with its count, and yours is also shown
pressed. You give one Reaction per comment; click it again to take it back, or
click another to switch. Rest the pointer on a count
to see who reacted. Anyone who may reply can react, on open and resolved
comments alike, but never to their own comment, where they only show.
Nobody is notified of a Reaction, and deleting a comment removes its Reactions.
You can always take back a Reaction you gave, even after comments close. Only
you, in your own browser, can react: a token, the command line or an assistant
acting for you cannot.

A reader opens the version readers see; an Editor reads the current version,
and the version picker says which version readers see when it is another one.
When a new version is published while you read, the page stays where it is and
a notice says so, with **Show it** to load the new version. A draft carries a
Draft mark, and a Final artifact shows a warning shortly before it expires and
once it has expired. A link to a heading in the document
(`#section`) opens the viewer at that heading. A video embedded in the document
plays in a window over the page; when the page asks for it without your click,
the window waits for **Play**. A password-protected public link asks for its password
inside the viewer: **Enter password** opens the password page, and once it is
unlocked you are back in the viewer.

On a phone or tablet the whole page scrolls with the artifact, so the browser's
toolbar can hide while you read, as it does on other sites. This works for
artifacts with a simple layout. An artifact whose layout depends on the screen
height, that has parts pinned in place while the rest scrolls, that sets the
height of its page or uses percentage heights, that has a box which clips or
scrolls its own content, or that has collapsible sections or dialogs keeps
scrolling inside its own frame instead, so none of its content is cut off; so
does any artifact while a side panel is open beside it on a tablet, and while
it is presented.

An artifact with live data shows when its data was last updated next to the
**Live data** mark; that menu has **Refresh data**, or says when the next
refresh may run when the author limits how often it refreshes, how a refresh
is going, and whether numbers may be incomplete or older, or a query returns
more rows than live data allows.
The notice under the bar says when a source needs connecting (**Connect …**
opens Settings → Connections in a new tab), when you have no access to a
source, when the daily limit was reached, and when a refresh did not start or
failed. While a version's live data
is held for a check, a note says so with **Contact the author**, and it stays
on screen while presenting. **Present** shows the same page full screen: the
arrow keys move between slides and Escape leaves; an artifact the author set
to open as a presentation starts presenting by itself, and a link ending in
`#present=3` starts on slide 3. Pages can be presented too. **Opens in** in the
artifact's settings picks how members open it: **{{ brand }}** (the default) in the
normal viewer, or **Full page**, the standalone viewer that gives the artifact
the whole window. Use Full page for HTML app prototypes
and mockups; a change applies the next time someone opens it. `agnes artifact settings <id> --open-as viewer|full-page` and the
`artifact_settings` tool's `open_as` (`viewer` or `full_page`) set it. When live cursors
are on, the bar shows who is reading now, and the first time you are asked
whether to show your cursor and name to others; you can change it from the
same menu at any time. A link inside the document to another page or version
of an artifact opens it in the viewer when you click it; where the browser
can't tell it was your click, you are asked first. In the **⋯** menu, **Copy
link** copies the page and version you are reading, **Print…** opens the
document on its own in a new tab to print it, **Open in {{ brand }} chat**
starts a chat about it when Ask {{ brand }} is not offered, and **About
artifacts** explains artifacts; an author can hide the copy link, chat and
About items from readers. A comment's author and an Editor can delete it, and
**Copy link** on a comment copies a link straight to that thread. When a space
turns its navigation off, readers do not see the space trail or the space's
contents.
**Open in new tab** (the expand button in the bar, also in the **⋯** menu) opens
the page or version you are reading full screen in a new tab, with only the
artifact's own bar above it. In a space, **Open map** under **Contents** shows the map of
the space over the page; click a document on it to open it.
Drag the edge of **Contents** or of
the side panel to make it wider or narrower (or focus the edge and use the arrow
keys); the width is remembered, and a double click puts it back. The document
always keeps at least 360 pixels, so with the side panel open on a smaller
screen **Contents** stops widening sooner; close the side panel or narrow it to
make room. While {{ brand }}
is restarting, the open document stays as it is, with anything you typed into it;
a note says {{ brand }} is restarting or cannot be reached and goes away when it is back.

On the
Artifacts page, Space (or the expand button on a row) opens a **Quick look**
of the artifact, and ← and → step through the list.

### Working on several at once

Tick the boxes at the start of the rows, or the box in the header to tick
every row shown. A bar above the list then marks them final or reopens them as
drafts, adds a label, watches them or moves them to the trash; in **Trash** it
restores them. Actions that need edit rights appear only when you can edit at
least one of the ticked artifacts, and an action that cannot apply to any of
them is greyed out. Artifacts you are not allowed to change are skipped, and
the message afterwards says how many.

### Keyboard

Press / to jump to the search box and F to open Filter. Inside Filter, the
arrow keys move between the filters, the right arrow opens one, the up and
down arrows move between its values, Space ticks a value, the left arrow goes
back, and Escape closes the menu. Pointing at a filter with the mouse opens it
too. Tab moves through the rows, and Enter opens the artifact of the row you are
on.

### In the macOS app

The Agnes app for macOS has its own Artifacts page with the same four views —
**All I can see**, **My work**, **Sent to me** and **Watching** — a search, a
Draft/Final filter and a sort by last update, creation or title. Each artifact
is a card with its title, summary, owner, who can open it, status, last update,
open comments and tags; **Load more** brings the next cards.

Click a card to see the artifact's details:

- its versions, with the current one marked;
- its comments and their replies, where you can add a comment or reply when
  you are allowed to comment;
- **Watch**, which sends you its new versions and comments the same way a
  watch from the web list does. If you have not chosen where watched changes
  go yet, the app sends you to [My watches](/me/artifact-watches) to set it up
  once;
- **Read as text**, a plain-text view of the document for a quick read. Charts,
  layout and live data appear only in the real document;
- **Open**, which opens the artifact in your browser at its usual link.

Creating, editing, sharing and settings stay on the web: **New artifact** in
the app opens [Artifacts](/artifacts) in your browser. The app needs a current
Agnes CLI; with an older one, its Artifacts entry opens the web page instead.

## Finding artifacts and linking them

The search box at [Artifacts](/artifacts) looks inside the documents, not only
at titles: it matches the text of the current version, the summary, the
keywords, the decisions recorded on it, the owner and your own labels, puts the best match first (a new search starts on *Best match*; **Display**'s
ordering still lets you pick another) and shows a short excerpt, centred on your
words and highlighted, in place of the summary. A match inside a decision shows that decision's text. You only ever find artifacts you
can open.

Where better search is on (your admin can change it), a search with several words finds
artifacts that contain any of them, not only those with every word, so a
question in your own words still finds the document; the best match comes
first. Put words in quotes to search for an exact phrase, and put a minus in
front of a word (`-draft`) to leave out artifacts that contain it; a search with
a minus still needs every other word.

When better search is on, search understands what you
mean (with the model built into the image, or the one your admin connected), not only the words you typed: an artifact that answers your question in
other words still comes up, and the part of it that matched best is named under
the result (in `agnes artifact list`, as `section:`). The artifact's Pages are
searched too: when the best match is on a Page, the result names that Page (in
`agnes artifact list`, as `page:`). A search ranked this way
shows at most 200 results. For about two minutes its next pages normally keep the
order of the first one, so results do not move between pages. By meaning it considers the passages closest to your
question across the instance, so in a narrow view, such as your own artifacts,
an artifact with no passage among them and none of your words may not be
listed. An artifact edited or added moments ago can for a while be found by its
words only. If the search model is not reachable, the search
falls back to matching words and still answers. `agnes artifact list` says which
way the search ran in a `search:` line above `source: server`, and `--json --envelope`
carries it as `search_mode`, `reranked` and `partial`.

For the first five results a second AI model, where your admin has connected one,
re-reads up to eight matching passages of each artifact and names the one that
answers best; the order of the artifacts stays the same. Where Pages are turned on,
the matched section also carries its section address: `agnes artifact list` prints
it on the `section:` line as `[sec_… @ revision N]`, and you or your assistant can
open exactly that section of that revision with
`agnes artifact page section <artifact> <page> <section-id> --version N` (page
`home` for the home document). You get the address only where you may read the
section's source: on the home document that takes Editor access, an admin's reach,
or, for an agent, an explicit content grant from the owner. Otherwise the line says why there is none: `no_markdown`
(no Markdown source), `too_many_sections`, `not_a_section` (the match is in the
decision log or a Page description), `no_source_access`, `stale` (the search
index is behind the document; it is reindexed and the address comes back on a later
search; a match from an older version of the document is not shown at all) or `unavailable` (Pages are turned off, the search ran out of time,
or the section cannot be addressed for now). The address points to
that revision; it does not give access, and a replacement still checks the
section's hash against the newest revision.

On the web list, a search ranked this way says so above the results: **Ranked by
meaning**, with what the search did beside it (how many vectors it compared and how
fast, left out on an instance with fewer than 100 sections, and how many top results a
second AI model re-read) and **How it worked** for the
steps, or, when the search fell back to matching words, **Ranked by words
only** with a note that this search did not use meaning ranking. A result whose
best match is inside the document names the section under the title (with the
Page's name first when the match is on a Page), followed by the start of that
section in plain words, up to two lines. A result without a matching section
shows the words that matched, highlighted. When Pages can be opened on their
own, opening a result that matched on a Page opens that Page. Only the first
five results are shown, and **Show N more results** reveals the rest of the
results that are loaded.

Artifacts can point at each other. The **Knowledge map** card on an artifact's
page shows those relations two ways, switched with the **Map | List** control
(Map is the default, and your last choice is remembered in this browser). The
List view has three lists:

- **Related** — artifacts an Editor linked by hand. Editors can search for an
  artifact they can open and add it, or remove a link; it shows on both
  artifacts.
- **References** — artifacts this document links to. {{ brand }} finds them by
  itself whenever a new version is published.
- **Referenced by** — artifacts whose documents link here.

You only see links to artifacts you can open; the others are left out
entirely.

The Map view draws the same connections, plus the artifact's decisions. It shows this artifact in the middle with the artifacts it is connected to
around it: thin solid lines are related links, solid arrows are references, dotted
lines are decisions and dashed arrows mean one decision supersedes another. This artifact is the larger blue square, a final artifact a green circle and a draft an amber circle. A legend under the map names every colour and line style it uses. The side panel shows the selected node
(this artifact at first) and its connections grouped by type. Each
artifact in the panel is a link to that artifact's page, and a decision opens in
the Decisions card; hover or focus a row to highlight its node, and use the
coloured dot to select it instead. Click an artifact on the map to select it, which keeps its neighbours in
focus and fades the rest, click the empty background to go back to this artifact,
and double-click to open one. Zoom with the zoom buttons or Ctrl/Cmd and scroll, so
the page keeps scrolling normally. *Force* and *Rings* switch between a free layout
and rings around the centre; large maps start as rings until you choose, and your choice is remembered in this browser. Decisions recorded on the artifact
appear as diamonds coloured by outcome (purple accepted, red rejected, orange deferred, grey once superseded), linked to the
artifact; selecting one offers *Show in Decisions*; a selected artifact other than this one offers *Open artifact*. With no connections the
card says so.

The **Links to share** card lists where the artifact can be opened: the reader
link, the review link, the presentation link and the raw link, each with a
copy and an open button. The arrow beside **Copy link** in the page header
copies any of the four. In the command line the Knowledge map is
`agnes artifact connections`.

## Following and presenting

- {{ brand }} can **follow** artifacts for you, once your administrator has
  switched Artifact updates on for you (it can be limited to some
  groups). You follow an artifact by creating
  or publishing it, commenting or replying on it, being mentioned in it or
  having it shared with you; just opening one follows it for 14 days. In your
  first follow {{ brand }} also looks back 30 days at what you already took
  part in. A follow is private to you and different from a watch: it decides
  which changes concern you, a watch decides where updates are delivered.
  Unfollow an artifact and nothing you do on it follows it again until you
  follow it by hand. Turn automatic following off for yourself with
  `agnes artifact follow settings --auto-follow off`; read what you follow with
  `agnes artifact follow list` and the changes with `agnes artifact events`.
- Once you follow something, {{ brand }} turns on **Artifact updates** for you (see
  [Agents](/documentation/agents#artifact-updates)). It reads the changes on what you follow and
  sends you a message in {{ brand }} only when one matters to you; an
  important one also reaches Slack or Telegram if you have linked them, and
  Google Chat where your instance has set it up. A
  mention or a share reaches you once: through your agent's message, or the
  usual notice when the agent has not written about it within about five
  minutes. It can
  read only what you can read and can never change an artifact. Pause it with
  `agnes artifact follow settings --pause` and resume with `--resume`; its
  settings also show when it paused itself because this month's allowance for
  it was used up. See what it did with `agnes artifact updates runs`.
  Once a day it also sends a digest of what it parked and how many changes it
  left alone; read it in your conversation with the agent or at
  [Artifact updates](/me/artifact-updates), where you can also report a
  change it should have told you about. A digest posted in the conversation is
  checked for access when it is posted and stays there afterwards.
- **Watch** an artifact someone shared with you — the *Watch* toggle on its
  row at [Artifacts](/artifacts) — to be told about new versions and
  comments. Manage what you watch and where the updates go at
  [Artifact watches](/me/artifact-watches).
- Every document has a **document menu**, opened from the round menu
  button (three lines) on the document. At the top it tells you the version, whether it is a
  draft or final, until when it is valid, whether reads are recorded and how
  fresh its live data is. Below that: *Copy link* (and, if you own the
  document, *Share*, which opens the sharing dialog) and *Comment*, then
  *Present as slides*, *Version history* and *Download Markdown*, then
  **Ask {{ brand }}** (or *Open in {{ brand }} chat*) to ask questions about
  the document or have {{ brand }} work with its data — see the next
  section — and *Copy for an AI assistant*, which copies the link with
  instructions for your own assistant.
- In any chat, an answer built from an artifact lists it by title in its
  **Sources** row (with the version read and, for live data, when the data
  was last computed) — including an artifact whose passage you selected, or
  one the conversation read in an earlier turn that the answer names — and a strip at the head of the conversation shows
  every artifact the conversation read, commented on or published — see
  [Artifacts in a conversation](/documentation/chats#artifacts-in-a-conversation).
- **Present** shows an artifact as slides — choose *Present as slides* in the
  document menu. A deck that runs its own slide controls opens as its
  author built it, and *Present as slides* still works.
- **On a phone**, a deck of fixed-size slides shows each slide whole, scaled
  to fit. Held upright, the deck becomes a scrollable stack of full-width
  slides, with a short hint to turn the phone; the arrows and the slide list
  scroll to a slide, and the counter follows as you scroll. Turned sideways,
  it shows one slide at a time.
- As the author, choose what readers see in the artifact's **For readers**
  panel: turn the whole document menu off, or untick individual *Menu
  shortcuts*. Hiding a shortcut only removes it from the menu — it does not
  stop anyone who can open the document from reaching that page by its
  address. The status lines at the top cannot be hidden.

### Show an artifact on a screen

While you read an artifact, {{ brand }} checks about every 30 seconds whether
a newer version was published and, if so, says "v5 has been published · Show
it". It never switches on its own, so you keep your place until you choose
*Show it*.

To keep an artifact up to date on a wall screen or a TV, open its link with
`?refresh=auto` at the end, for example
`https://<artifacts host>/p/<link>?refresh=auto`. In the artifact viewer,
*Copy link for a screen* under *More links* copies it for you. A page opened
this way switches to each new version by itself and reloads its live data at
the artifact's refresh interval, running the same automatic refresh an
opening reader would, never more often than the author allows. It works with
a public link, a password-protected link once the password is entered, and
for a signed-in reader. On a password-protected link the screen asks for the
password again when the unlock expires, about every 12 hours. The screen sees only what that reader could see by
reloading the page.

## Asking {{ brand }} about an artifact

Each artifact has **one conversation** per reader in [New chat](/chat), with
the document shown beside it.

**Ask {{ brand }}.** Where an Editor has turned it on (the artifact's
*Ask {{ brand }}* panel), the artifact's page at [Artifacts](/artifacts) and
the document menu offer **Ask {{ brand }}**. It opens the chat with the
document docked beside the conversation and picks up where you left off:
your latest conversation about this artifact, or a new one if you have none.
**Discuss in {{ brand }}** (and *Incorporate into a new version* on a
comment) lands in the same conversation whenever Ask {{ brand }} is turned
on for the artifact; where it is not, it opens a regular chat with the
artifact already in hand, as before. The conversation also appears in your
chat history like any other.

- **Every write asks.** {{ brand }} can comment, reply or publish a new
  version from this conversation, but each write waits for your
  **approval** first — there is no *Allow for session* here.
- **The Editor's settings follow the conversation.** If an agent is pinned
  to the artifact, {{ brand }} answers with that agent's instructions,
  including the format and structure it asks for. When
  the artifact's chat is turned off, or the pinned agent changes, the
  conversation is **closed**: it says why, and **Start a new conversation**
  opens a fresh one under the new settings.
- **New conversation** next to the *Discussing:* line starts over about the
  same artifact; the old conversation is kept as it is in your history.

**The document beside the chat.** The docked pane shows the document at its
current version (or the version you were reading when you chose Ask
{{ brand }} — the conversation opens on that version, and the *Discussing:*
line names it; reloading the page shows the current version again).
**Show beside chat** — on an artifact in the conversation's
artifact strip, or on an artifact chip you attached — puts any artifact you
can read there instead. The pane has its own **Select** control:

- **Select** starts at **Text**: highlight a passage in the document and it
  is staged as a chip for your next question. You can see and remove the
  chip before you send; {{ brand }} checks the quoted passage against the
  version you are looking at. Choose **Off** to read and highlight without
  staging anything.
- **Pick** stages what you click: a card, a table row, a chart or one bar
  of it (a chart made with Chart.js or ECharts names the bar's series,
  label and value). **Region** stages what you drag a box around: the text
  inside it and the data the charts and cards it covers are bound to.
  Nothing is staged unless you are clicking or dragging yourself — the
  document's own code cannot stage or swap a chip for you. A new selection
  never replaces a chip you already staged: remove the chip first.
- **What a chip shows** is exactly what will go with your question: the
  text (an excerpt; a long one has **Show all** and **Show less**), the chart's series
  and value when you picked one, and the name of each data query the
  element is bound to, plus a thumbnail of each chart picture that goes
  with it. The numbers
  {{ brand }} answers from are the live data the page shows — always the
  artifact's current version's data, read on the server. When you are
  looking at an older version, {{ brand }} is told that those numbers
  belong to the current version and answers figures printed in that
  version from the document text.
- **Chart pictures.** When you pick a chart drawn on a canvas (Chart.js,
  ECharts), or drag a box over up to three of them, a picture of each chart
  goes with your question, so {{ brand }} can see the chart as well as its
  numbers. A chart drawn as SVG sends its text and bound data only; its
  chip says the image is unavailable. A chart that cannot be copied (blank,
  or drawn from another site's images) is sent without a picture the same
  way. Your administrator can lower how many pictures a selection sends.
- In a conversation about an artifact the agent picker is hidden, because the
  artifact's own setup decides how {{ brand }} answers, and the header reads
  **About this artifact**.
- A question {{ brand }} refuses because of its selection (the version is
  gone, or you can no longer read that artifact) stays in the conversation
  marked **Not sent**, with the reason. **Restore** puts the question back
  in the message box and the chip back on the document, once the pane shows
  the same version with nothing else staged. **Discard** drops it.
- On a narrow window the pane covers the conversation; close it to read the
  answer and bring it back with **Show beside chat**.

Where Ask {{ brand }} is not turned on, the document menu offers **Open in
{{ brand }} chat** instead, which opens a regular chat with the artifact
already in hand.

**Older Ask {{ brand }} conversations.** Conversations started on the
separate Ask {{ brand }} page that earlier versions had are in your chat
history and can be continued there under the rules they started with;
**Continue in a new chat** beside its *Discussing:* line copies one into a
regular chat with the full set of tools.

**Attach it to any chat.** In a conversation you are already in, the **+**
menu next to the message box has **Artifact**: pick a document you can
read (or paste its link) and it goes with your next message, as a chip. See
[Chats, files and sharing](/documentation/chats#attaching-files).

### Everything about an artifact in one read

Where your admin has turned it on, an assistant can read the whole picture of
one artifact in a single step instead of collecting it piece by piece: its
details, the outline of the current version, the decisions in force, open
and recent comments, linked artifacts, the latest versions and the names of
its live data queries. It sees only what you may see: comments that are
hidden from you stay hidden, and query SQL is shown only to Editors. When
there is more than fits, it is told what was left out and how to read it.
The outline lists the same sections as the page outline (headings without text are left out): each heading as plain
text with the character position where it starts in the Markdown, and, for
people who may read the source (Editors, and assistants with a content grant),
the section id to read that section on its own. A version without Markdown,
such as an HTML page without a companion, has no headings in the outline.
From a terminal:

```bash
agnes artifact knowledge <id>                 # add --json for the full bundle
agnes artifact knowledge <id> --max-chars 60000
```

## Suggested questions

When readers open an artifact in a chat, an Editor can give them a head
start: up to **five suggested questions** — short, concrete questions a
reader would ask about this document. Readers see them as **one-click
chips** right under the message box of the artifact's conversation — opened with
**Ask {{ brand }}** or **Discuss in {{ brand }}** — while the conversation is
still empty. Clicking a chip **fills the question into the message box** — nothing
is sent until the reader presses Send, so they can edit it first. The chips
disappear once the conversation has its first message. With no questions
set, nothing changes for readers.

To set them, open the artifact from [Artifacts](/artifacts) and use the
**Suggested questions** field in its **Ask {{ brand }}** section — one
question per line. Each question is one line of at most **200 characters**;
blank lines and duplicates are dropped. Editors and the owner can change the
list at any time; it is not tied to a version. If your admins have turned the
artifact chat off for the whole instance, readers are offered no questions
anywhere and new ones cannot be set until it is on again; the list you wrote
is kept, and you can still clear it.

## Best practices

- **Summarise at the top.** Lead with the answer, then the detail. Many
  readers only read the first screen.
- **Publish early, share narrowly.** Start with the people and groups who
  need it; widen to everyone signed in, or a public link, only when needed.
- **Never put secrets or personal data in a public artifact.** A public
  link can be forwarded; a password helps, but treat a public artifact as
  public.
- **Keep one link per topic.** Publish a new version rather than a new
  artifact, so bookmarks and shared links keep working.
- **Say which version you mean.** When you ask for feedback, point people at
  the version number, and close the loop by marking comments addressed.
- **Mark it Final** when the current published version is ready for use. With
  focused artifact settings enabled, later updates remain possible. To stop comments too,
  limit who can comment in the sharing settings.
- **Prefer live data over pasted numbers** for anything people will check
  again next week, and say in the document when the data was refreshed.

## For technical users: CLI

```bash
agnes artifact create --html report.html --title "Q3 review"
agnes artifact create --markdown notes.md
agnes artifact update <id> --html report.html --base-version 3 \
    --summary "Q3 revenue by region." --keywords revenue,q3
agnes artifact update <id> --html report.html --base-version 2 --no-require-head   # publish from an older version on purpose
agnes artifact head <id> latest     # readers follow the newest version again after a pin
agnes artifact list --status draft
agnes artifact list --reports       # only pages with metric- or certified-query-bound numbers
agnes artifact list --exclude-trashed --limit 24 --offset 24 --envelope --json   # one page with its total; plain --json prints only the rows
agnes artifact read <id> --all --raw > report.md.tmp && mv report.md.tmp report.md   # the whole text, checked first
agnes artifact share <id> --group <group-id> --level commenter
agnes artifact share <id> --user someone@example.com --level reader
agnes artifact comments <id> --status open
agnes artifact comment-status <id> <thread_id> --addressed-in 4
agnes artifact actions <id>          # the report actions a version declares
agnes artifact update <id> --markdown report.md --base-version 3 --actions actions.json
agnes artifact decision list <id>
agnes artifact decision add <id> "Economy under 6 hours" --outcome accepted --decided-by CEO
agnes artifact decision suggest <id> --version 4   # drafts only, saves nothing
agnes artifact settings <id> --status final
agnes artifact cover set <id> cover.png   # the image link previews show
agnes artifact settings <id> --chat-question "What changed since last quarter?" \
    --chat-question "Which region drove the growth?"   # replaces the list, up to 5
agnes artifact settings <id> --no-chat-questions        # clear them
agnes artifact links <id>          # the reader link and friends
agnes artifact knowledge <id>      # everything about one artifact in one read, where turned on
agnes artifact connections <id>    # related, references, referenced by
agnes artifact link add <id> <other-id>
agnes artifact export <id> -o q3-review.zip   # the whole artifact with its history, where turned on
agnes artifact import q3-review.zip           # a new artifact from such a file, where turned on
```

Use `agnes artifact list --json` to see owner names and other values shortened
with an ellipsis in the table.

When the artifact's current version is pinned to an older one, publishing a new version
succeeds but readers keep seeing the pinned one. `agnes artifact update` and
`agnes artifact page update` on the home page then print which version readers still see and how to
show the new one (`agnes artifact head <id> latest`); the API and the `artifact_update`
and `artifact_page_publish` tools return `head_version` and `head_pinned` for the same purpose.

To publish a report from a nightly job or a CI pipeline, run it as a service
account rather than with your own token, so it keeps working when you leave; see
[Publishing an artifact on a schedule](/documentation/artifact-scheduled-publishing).

Wherever a command takes `<id>`, the reader link works too. In Claude Code,
the bundled artifact publishing skills let your assistant create, update and
comment on artifacts for you.
