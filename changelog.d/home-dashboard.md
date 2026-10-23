### Added
- **A Home page at `/dashboard`, behind the `home_dashboard` switch (#5313, off by
  default).** Switched on, the sidebar gets a Home item above New chat. Home greets the
  person and sums up the day in one line (what needs you, a meeting starting soon,
  overdue tasks), with a short brief on the first visit of the day. The shared composer
  starts a chat with the question once, attaches files, and suggests starter questions
  from what changed today (an overdue task, a meeting soon, a failed agent, the latest
  report) before the usual ones. Sections: Needs you (the Inbox's items and agents that
  need an action), Today (meetings and agent runs), Tasks from Linear, New for you and
  Recent artifacts, each with a calm empty line. Connect Google Calendar and Connect
  Linear are tiles; once connected, Today and Tasks say so, and meetings and issues are
  not listed yet. A quiet Home shows Start here with up to four first steps. Customize
  arranges sections in place (drag, Half or Full, hide, Add section, two starting
  layouts) with Undo; the layout is kept in this browser. A section with something
  failed or a meeting about to start moves up for the day, with Keep my order. Off,
  `/dashboard` redirects to Chat (or the Library without a chat grant). Someone without
  any data yet sees an Ask-for-access page instead, unless something still waits on them.
- **The plain chat's empty state suggests Home's starter questions**, picked by the same
  rules; someone new gets two gentle first questions.
- `GET /api/v1/agent-schedules?include_last_success=true` adds each schedule's newest
  succeeded run, and `GET /api/notifications/unread-count` adds `agents_need_you` and
  `admin_signals` while Home is on, so Home reads one needs-you list. The admin count
  comes only from already-worked-out checks, so the sidebar's poll stays as cheap as
  before; off, the response is unchanged. Connecting a tool from Home returns
  to Home; a failed connect opens Settings → Connections with the reason and Retry.

### Internal
- Landing patterns `LandingPage`, `LandingArrange`, `BriefCard`, `FactLine`, `StartHere`,
  `SectionEmpty`, `ConnectTile`, `AskBar` and `MetricTile`, imported from their own files
  so other pages don't load Home's styles.
