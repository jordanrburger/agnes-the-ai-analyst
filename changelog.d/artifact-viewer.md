### Added
- **A full-page artifact viewer, behind the `artifact_viewer` switch (off by default, #5318).** With it
  on, opening an artifact lands on a viewer: a slim bar with Back, the title, status, Live data, a version
  picker that shows an older version in place, Ask Agnes, Present (full screen, Esc to leave), Share and ⋯
  (open, copy links, Watch, Settings, rename, link and password, trash, restore, purge), the artifact on
  the whole canvas, one notice area for what changed since your last visit, an older version, access
  requests and the trash, one panel button that opens Comments, Versions (with Compare), Decisions and
  Details, and a settings sheet where each change applies as soon as it is made.
  Clicking an artifact (not an app) on Artifacts opens it in Agnes instead of a new tab. Share opens the
  artifact sharing dialog: groups, people with their own access, and who can open the link. Artifacts adds Quick look (Space or the
  expand button; ← and → step through the list), and watching asks one question, "Tell me when this
  changes?", with the channel, agent, URL and timing under More options. A preview whose version content
  can't be read shows the cover and an Open button. With the switch off, the artifact page and the
  Artifacts list behave as before. The author's For readers choices shape the published page's document
  menu; in the viewer they only hide Present, the review link, Download Markdown and Copy for an AI
  assistant for readers, never Comments, Versions, Copy link or Ask; presentation turned off hides Present
  for everyone. The versions list (`GET /api/artifacts/{id}/versions`, CLI, MCP)
  now names each version's author in `author_name`, and `embed-codes` takes `purpose: "view"` for the
  viewer's frame, which carries live data and counts as a read.
  Where the web editor is also on (`artifact_web_editor`), an Editor gets a pencil in the bar: **Edit** opens the
  web editor, **Edit with Agnes** opens editing with Agnes for a page the editor can't keep, and on a Final artifact
  it opens Settings to reopen it as a draft. Links with `?edit=1` (the list's Edit, the document menu) open the
  editor directly in the viewer too, and a public tag in Details opens Artifacts filtered by it, like the classic
  page. `GET /api/artifacts/{id}?include=viewer` adds `viewer.edit` (`state`, `route`, `reason`, `agnes_url`,
  `draft_saved_at`). When you have unpublished changes in the editor, the viewer says so in a note and Edit becomes
  **Continue editing**. The web editor's bar is now the same bar as the viewer's (Back, the title, the save state,
  Document/Slides, Page settings, Preview, Publish, ⋯ and a "Comments" button with the open count); Back and
  Discard return to the artifact instead of the Artifacts list, and its comments use the viewer's comment cards,
  replies included.
  In the viewer, comments are a "Comments" button with the open count. Each comment shows who wrote it, the
  passage it is about and the comment itself, with Reply and Resolve on the card. Selecting text in the page
  starts a comment on that passage; commented passages are highlighted, clicking one opens its comment and
  clicking a comment's quote scrolls the page to it. Final artifacts show Final in the bar. Settings has a section
  index (General, Comments, Reader view, Live data, Activity, Automations, Ownership) and shows one section at
  a time; the reader menu's items sit behind Customize. The "Unpublished in the editor" band on Artifacts is
  one line until you show its list.
  Selecting text in the viewer shows a "Comment" button next to the selection instead of opening the panel; a
  comment's highlight stays on later versions while its passage is still there; highlights have dark-mode
  colours. The ⋯ menu groups the extra copy links under "Copy another link" and the link and password actions
  under "Link and password". The version picker shows from the second version on, as "Version N".
  The viewer's bar shows who can open the artifact (Private, the groups' names, Everyone, Public link). The
  version menu ends with "Compare versions…", and the notes keep their Compare button when several show at once
  (a note row in a list can now carry a second button). Ask uses the instance's name and asks about the
  version on screen. ⋯ adds Open review page, Download Markdown, Check numbers (when the version has numbers to
  check) and Copy for an AI assistant. Details shows the content and design system of the current version and a
  Show map button for the knowledge map; links to `#pd-tags`, `#pd-related` and `#pd-connections-section`
  open Details at that place, and `#pd-access` opens Share for the owner and Sharing in Settings for others.
  Your private tags in Details are called My labels, and public tags say they are public. The published
  page's Manage document opens the settings sheet and Mark as final opens Lifecycle at Status. For someone who
  can't change settings, ⋯ says "Access and settings…" in the viewer and on Artifacts. Access requests show the
  requester's email and when they asked. Without an AI model, "Write it for me" and "Suggest from comments"
  stay visible, turned off, with the reason on hover. In the Inbox, an artifact
  notification shows the artifact in the pane again with the switch on. `include=viewer` adds `viewer.numbers`,
  `viewer.content_system`, `viewer.design_system` and `viewer.sharing`, and `/api/page-data/artifacts` carries `viewer`.
  The viewer's side panel holds Comments and Decisions only. Details (summary and tags, related artifacts and the
  map, facts, my labels) and Versions (with Make current, Delete and Compare) are sections of the settings sheet,
  which readers open as Details…; the version menu ends with Compare versions… and All versions…. Comments filter
  with one Open ▾ choice. The record bar orders its actions as tools, the panel button, the primary action, then ⋯,
  in the viewer and the web editor alike, and the panel button's count is quiet text. Compare opens on the page
  with one toolbar and two full-height columns, Present moves into ⋯, the owner's Share button shows who can open
  it, and Discard sits next to Publish in the editor and on the viewer's unpublished-changes note.
  Where Spaces are on (`artifact_knowledge_spaces`), the settings sheet has a Space section (use as a space
  homepage, home page and layout, space navigation, members with groups and order, Appears in) and a Pages
  section (new page, edit, history, trash and restore), the same as the classic page, and ⋯ offers "Use as
  space homepage…" or "Space settings…" to Editors. Readers see these sections only when the artifact is a
  space or has Pages.
  Reading in a space: when you open an artifact from a space, the bar shows the path you came through
  (Space / Sub-space / title), and a Contents panel on the left lists the space's groups, artifacts and
  their Pages with "You are here" on the current one, your role on hover, and an artifact you can't open
  as its title, a lock and Request access. Contents opens on its own when you arrived through a space on a
  desktop, remembers your choice for the session, and on a phone opens only from its button as a sheet. An
  artifact that sits in several spaces, opened without a path, offers the spaces to explore. "Open full map"
  opens the space map on the reader. Links inside the settings sheet's Space and Pages sections keep the path.
  A space whose Home Page is "Automatic overview" shows that overview in the viewer instead of its authored
  body: the documents you can open, grouped as the owner set them (ungrouped ones under "Other documents"), as
  cards, compact cards or a list, with covers, a filter over titles, summaries and groups, "Show more documents"
  and "Read as Markdown". Opening one keeps you in the space. An older version picked in the version menu still
  shows that version's authored body.
  Polish round for spaces in the viewer. The settings sheet's Space section is rebuilt: Home page, Overview
  layout and the two navigation switches save the moment they change; documents are one list you reorder by
  dragging (or Alt and the arrow keys, or Move up/down in ⋯), each with a group field that saves when you leave
  it; Remove has Undo; "Make it a space" and "Stop being a space" (once it has no documents) are rows of their
  own; the long access notes are one line with Read more. Contents opens on its own on a space, its header
  lines up with the side panel's, groups are quiet sentence-case labels, the current item is marked by its row
  alone, and another place the current artifact sits shows as a quiet link. The overview starts with the
  space's name, summary and count, draws a cover for documents without a real one, puts the cover edge to
  edge with the title once and when it was updated under it, shows the filter only for longer lists, and
  leaves Markdown to ⋯. The bar's path uses chevrons, and on a phone Comments and Share are icons so the title
  fits. Opening the sheet from a link no longer puts a focus ring on its first button.
  `GET /api/artifacts/{id}/space-index` items add `cover_source` and `updated_at`.
  Readers no longer see Draft or the instance-wide audience in the viewer's bar; Final, Live data and any
  narrower audience still show. The settings index names a section's state only when it isn't the default
  (Final, On, Recording opens, In 2 spaces, 3 versions); other sections show their name alone.
  The web editor's header is lighter: the version and save state share one line. Comments and Agnes each have an icon button in the
  header and share one side panel, titled by what's open; the pressed button is the open view, and clicking
  it again closes the panel. The panel is framed like the viewer's. Agnes opens on a short explanation
  instead of a paragraph, and her info tip is three lines. Every way into Agnes (editor header, selection
  bubble, Ask Agnes to fix this, Ask Agnes buttons) now uses one sparkle in the AI colours, and the viewer's
  bar puts Comments and Ask Agnes as icons in the same place as the editor's. The formatting bubble no longer
  stays on screen after the editor loses focus, the Publish dialog says Tags instead of Keywords, and the
  Agnes panel on a phone fills the sheet again.
  The viewer's and editor's bars are lighter: the title opens the menu that ⋯ used to (rename, download,
  links, versions, trash), Agnes is a labelled pill in the AI colours, Share in the viewer is a quiet
  button, and the status beside the title is small muted text. In the editor the title is plain text and
  turns into a field from Rename (or at once on a document without a title).
  Contents lists the document's own pages first and the spaces it is in as rows under "In spaces"; the
  title menu has Version history, and older versions show a Compare button. Panels, the settings sheet and
  dialogs share one type scale (panel titles 16px, field labels 14px medium, help text 13px muted), choices
  on grey groups are plain checkboxes and radios instead of bordered cards, empty states inside panels are
  a quiet line, the version picker comes before Draft in the bar, and the editor's toolbar, Page settings and
  Agnes panel line up. Nothing works differently.
  In the web editor, "Ask Agnes to fix this" keeps the comment pinned at the top of Agnes's conversation,
  with Back to comment and, once the change is applied, Resolve comment. While Comments is open, commented
  passages are marked in the text; clicking a mark opens its comment. Selecting text and clicking the
  sparkle turns the formatting bar into Rewrite, Shorten, Make formal and Ask Agnes. A typed question or
  a diagram that fails offers Try again.
  The web editor is minimal: the writing fills the screen and the formatting row is gone. Edit and Back
  move between the viewer and the editor smoothly: the bar stays, the document slides into place, and a
  quick load no longer flashes a placeholder. Type / on any line (or press + on an empty one) for headings, lists,
  quotes, code, tables, images and dividers; inside a table it also adds or deletes rows and columns. An
  empty line says so. Selected text gets a bar with Turn into, the marks, Link (also Cmd/Ctrl+K) and Agnes;
  a table you're in gets its own bar. Undo, Redo and Page settings are quiet icons in the header, and
  Preview, Show as slides and Discard are in the title menu (on a phone, all of them are).
  The formatting bar over a selection starts where the selection starts, so it is never cut off at the edge.
  The web editor also has the Pages and Space panels next to Comments and Agnes, and its / menu and selection
  bar add a formula (in text or on its own line; not in a heading, and not on its own line inside a table),
  "Image, video or audio" where the document can hold media, and a Numbered list that says why it is off when
  a multi-line formula with a % comment is in the way. The one-question Watch dialog says where changes will
  go in plain words and tells you when you already watch the artifact. Failed panels and sheet sections offer
  Try again, and server errors in the comment, summary and decision forms show at their field.
  With the new artifact settings on, the viewer shows data warnings and a validity note at the top (readers see
  that it is due for review), Pages stay editable on a Final artifact, Comments list sub-page comments as
  "on <Page>" (their passage opens the page) and Decisions say and set which page they are about; imported
  comments and decisions say who wrote them originally. The settings sheet's Analytics adds visits and UTM
  links, Webhooks adds delivery status, saved channels and the Marked as final and Visit ended events, and
  Ownership holds rename, the link and password, trash and transfer. Publishing in the editor says when
  readers still see a pinned version.
  A Page of an artifact now opens inside the viewer (`?page=<id>`, from Contents or a comment on it): the
  bar names the Page under its artifact, a comment written there is about that Page, and Edit opens the
  editor on it; a Page that was moved or deleted says so and links back. A Space's automatic overview
  lists the documents you can't open too, by title, with Request access when you may ask, and counts
  them ("4 documents · 1 you can't open"), matching the Contents tree.
  The web editor now shows the same Contents tree on the left as the viewer, instead of separate Pages
  and Space panels on the right: clicking a Page opens its draft in place, New page and Move sit with the
  tree, and a dot marks Pages with unpublished changes. The editor bar shows the same Space breadcrumb,
  and Back returns to the Page you were editing, where the viewer notes your unpublished changes.
  Contents opens by default whenever an artifact has Pages or sits in a Space, and stays as you left it
  between reading and editing. Comments show in the editor on every Page, each one labelled with its Page.
  The Share dialog can now set when access ends for an artifact: per person, per group, for Everyone
  signed in and for the public link, the same end dates the artifact's old sharing editor offered.
  Share is shorter. Groups and people are added the same way, and who can open the link is one "General
  access" choice (Only people with access, Everyone, Public link) with a one-line description of the choice.
  Password and end date show only under the choice they belong to, and a saved public link offers Copy link.
  Comment rules are no longer in Share: they live in Settings, and Share links there with "Comment settings".
  The classic artifact page shows them on the page. The web editor's bar has Share, and its title menu has
  Share… and Settings…, so access, lifecycle and comment rules can change while editing; the editor's Page
  settings is now called Page style. Settings has fewer, clearer sections: General (Name with Rename…, then
  Lifecycle), Access (who can open it, the link and password, comments, who opens it), Details, Space and
  pages, Versions, Reader view, Live data, Notifications and Ownership (transfer and trash). In the title menu,
  "Link and password" is a plain "Rotate link…" when there is no password to manage.
  In the settings sheet, fields, selects and buttons inside the grey groups sit on white so they stand out
  from the group, and the active section in any side navigation uses the brand colour, like the main
  sidebar's active page.
  The Share dialog is quieter: Remove is an × that shows when you point at a row (always on touch screens),
  end dates start as an "Add end date" link that opens the date field, a newly added group says "New",
  and an empty group list is one muted line.
