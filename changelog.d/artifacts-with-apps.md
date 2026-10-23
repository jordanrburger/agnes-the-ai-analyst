### Changed
- **Apps can live inside Artifacts, behind the `artifacts_apps_merged` switch (#5322, off
  by default; needs Artifacts and data apps on).** Switched on, the Artifacts list shows
  pages and apps together, the sidebar keeps one Artifacts row, and `/apps` opens
  Artifacts filtered to apps. Every row and card leads with its kind tile (pages get a
  Page kind), and Filter → Kind, Filter → Hosting and Display → Grouping → Kind narrow or
  split them. App rows open the running app only when the server says it answers
  (`reachable`), show Running, Sleeping, Failed or Stopped, and read "Not published yet"
  before their first publish; the row menu offers Share… to people who can share the
  app, and an admin sees a mark on an app they see only as admin. Old `/apps` links with
  a selected app, a tab, a kind, a state or a sort land on the same place. Off, `/apps`
  is its own page and Artifacts lists only pages. When the apps cannot be loaded the list
  says so and offers Try again rather than showing no apps.
- **Page and app detail pages read as the same family**, with the list's status words
  and a back link that returns to the list you came from. In the new look, or with the
  switch on, an artifact's page is labelled Page; in the new look Open is the main button
  for people who can only view an app. An app's page follows a deploy to its end.
- `GET /api/data-apps` rows include `owner_name`, `visibility` and `sent_to_me`.
- **Calmer Artifacts, in the new look.** Cards are a cover, the title and one line of who and when; a cover
  fits the card and dims in dark mode. Empty tabs (Trash, Watching, Sent to me) show a
  titled empty page with a next step. The toolbar stays put when switching to Systems or
  Trash, Systems and Trash have names and a clear selected state, title matches come
  first in search, the selection bar floats at the bottom, and coming back from a
  page's details returns you to where you were.
- **One filter row, one empty state, one group header** on list pages: in the new look
  applied filters sit in one row with Clear all and Save as view, and a search with no results names the
  filter hiding items.
- **Ask or search, in the new look.** On Artifacts and Chats a sentence such as "reports Dana made this
  week about revenue" is previewed as filters and applied with Enter.
- **Chats reads as a conversation list, in the new look.** `/chats` groups conversations by day, and each
  row shows the agent's mark, the title, a plain preview of the newest message and when
  it was last active; the table stays under Display → Table. `GET /api/chat/overview`
  rows carry `last_message_preview`, filled in the new look only. In the new look the list hides chats nobody asked
  anything in and lists the same question asked again in a plain web chat once.
- In the new look `GET /api/chat/sessions` takes `?collapse=1`, which lists only the
  newest of several plain web chats that asked the same single question, and marks each
  row `answered`; outside it the parameter changes nothing. `agnes chat sessions` and other API callers still see every conversation.
- In the new look, My watches uses the settings page shape.
- With every switch off and the classic look, Artifacts, Chats, My watches and the
  shared list patterns look and behave as before.

### Fixed
- The Watch dialog's links to the agent builder, your conversations and notification
  settings open in the same tab.
