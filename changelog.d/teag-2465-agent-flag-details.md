### Changed
- **A flagged finding now reads like the month-end task it is.** On Home, Waiting
  on you names the agent that found it, marks a flag that blocks the close, shows
  the first document with "+1" for each more, the check and the amounts
  (Kč49,220 / −Kč25,300, never added up, a sign only when negative), and its
  button goes where the flag's own action says, such as Show in Income
  statement, while the row opens the details. In the Inbox the row shows the documents and the
  check, and the pane adds every document with its amount, the report's readable
  name and the action. An agent sends these with new optional fields on
  `flag_raise` and `POST /api/v1/agent-flags`: `documents`, `amounts`,
  `report_label`, `check`, `period`, `blocks_close` and `action`. See
  [Findings and actions an agent flags for you](/documentation/agent-flags).
- **You can dismiss a flag with a reason, and see which company it's about.** A
  flag now names its company (new optional `entity` and `entity_label` on
  `flag_raise` and `POST /api/v1/agent-flags`). Open flags sit together under
  From your agents in the Inbox, and one that blocks the close goes to the top,
  there and on Home. Dismiss… sets a flag aside with a reason the agent sees
  (`POST /api/v1/agent-flags/{id}/dismiss`, `agnes agent flag dismiss`), with
  Undo; it stays dismissed while the agent keeps finding the same thing and
  comes back marked Back again when that changes. A flag that blocks the close
  can't be dismissed.
- **A link into an app can open it on the right record.** `/apps/view/<app>?tab=…`
  hands short plain extra parameters, such as `entity` or `period`, to the page
  the tab opens, so a flag's link can land on the company it is about.
- **Ask about a flag where the numbers are.** A flag that points into an app has
  Ask about this: it opens that app page with the question about the flag waiting
  in the app's own Ask chat, ready to send, instead of going to the agent's page.
  An app link takes `?ask=` for this; it only fills the composer, never sends.
- **See an app page's flags without leaving it.** When agents flagged something on
  the app page you're on, its header shows "N flags on this page"; the panel lists
  them with company and line, blockers first, and Show opens the app on that
  company, Ask about this starts the question in the app's chat.
- **An app's write asks in the app's own words.** A data app can give each write
  action an `approval` block in `agnes-config/views.json`: a question with the
  action's values filled in (counts, months, dates, money, readable names), the
  facts that matter and the verb on the button, so a person approves "Accept 32
  findings for Acme CZ in November 2026?" instead of "Run an action in the app".
  Those facts show on the card, not behind Details, and the card's header names
  the app it runs in. `{param|count:finding}` reads "1 finding" or "32
  findings". See [Data apps](/documentation/data-apps).
- **A month-end close reads as one card on Home.** When an agent flags several
  companies for the same report and month (one flag per company, no statement
  line), Waiting on you shows them together: the month and report, how many
  block the close and how many are left to decide, one row per company tagged
  Blocks or Decide with a button into that company in the app, and a link to the
  report itself. Every other agent flag sits in a From your agents card with
  where it is (report › line · company · agent), Show and Open.
- **An app can report how far along a report is.** A data app declares
  `progress` in `agnes-config/views.json`, naming a read-only action; Home's
  report card then shows the app's own count ("2 of 6 companies certified") and
  a progress bar, read as the person
  (`GET /api/data-apps/{slug}/progress/{report}?period=YYYY-MM`). See
  [Data apps](/documentation/data-apps).
- **One severity, named the same everywhere.** A flag that blocks the close carries
  a red "Blocks the close" tag and one waiting on a person's decision an amber
  "Needs a decision", on Home, in the Inbox and in the flag's details, and the
  Inbox orders them the same way as Home. Inbox flag titles lead with the company,
  a flag row opens its details without a separate Open button, and the details
  are a left-aligned page with the company, report and line, month and amounts.
  The close card counts companies everywhere ("2 of 6 companies certified · 3
  blocked · 1 to decide"), and an app page's flag chip counts the company on
  screen apart from the others ("1 flag here · 2 on other companies").
- **The reason travels with you to the figure.** Opening an app page from a flag
  shows a slim bar above the app with the flag, the agent's reason and Ask about
  this (the link carries `flag=<id>`, which Agnes keeps and doesn't hand to the
  app). A flag waiting on your decision has no Dismiss: you decide it where its
  button takes you, and its button reads the agent's own words (for example
  "Accept with reasons").
- **See who fixes a blocker, and chase them.** An app's progress answer can name
  each company's owner (`items` with `owner`); a blocked company on Home and in
  the flag's details then shows the owner and a Chase button that drafts a note
  to them, sent only after you approve it in chat. Flags show the raising
  agent's avatar, and a one-time tip explains what agent flags are.
- **App pages in the sidebar menu look like Agnes pages.** A page opened from an
  app's sidebar section gets Agnes's own page header (section name above, the
  page title, the flag chip and the ⋯ menu) instead of the app bar with its
  back arrow and Running/access pills. Apps without a sidebar menu, and an
  app's operations view, keep the app bar. The page flag chip is coloured: red when something on the page blocks
  the close, blue when a flag points here, quiet when they're all on other
  companies.
