### Changed
- **Every page shows a record's state the same way: a shape and a word.** Failed is a
  red octagon, something waiting on you an amber triangle, running a blue spinner, and
  ready, paused, stopped or draft a plain word in green or grey. The coloured pills, dots
  and coloured words that said the same states differently on different screens are
  gone, including on pages rendered by the server (`ds.status_mark`) and in the macOS
  client's vocabulary. Kinds and categories are soft tinted chips, never solid fills,
  and counts are plain text. Healthy rows in long lists stay quiet. A connection's
  sign-in keeps its amber pill. This applies in both looks.
- **A page shows one notice, and an empty page says what's missing.** Actionable notices
  share one list ordered by urgency (danger, then warning, then a suggestion); process
  state moves to the header's menu and explanations to the subtitle. A whole page or list
  with nothing in it shows a titled empty state with its main action.
- **In the new look, a page whose feature is switched off says so instead of bouncing you
  home.** Opening a link to Decisions, the metric catalog, certified queries, News,
  What's new, Wallet, Agents, Artifacts, Reports, the editor connection or an admin page
  such as Studio while its switch is off shows one calm page: what the feature does, and
  for an admin a Turn on button that opens that switch in Server settings. A member reads
  that an admin can turn it on. The page answers 404. Today's look keeps its redirects.
  Wallet shows the page only while no wallet exists; once one does, a member without
  wallet access still gets access denied.
- Admin Access drops the By person tab that left the section; Admin Tables says again
  that sharing is set per data package; Admin Users marks Never pulled for someone with
  data packages who never pulled; the Semantic layer page links to Sources from its menu.

### Fixed
- **Admin → People: the search box and dates are readable.** The group filter no longer
  squeezes the search field, and the Created column shows the date on one line.

### Internal
- `PageHeader`'s `status` takes a required `tone` (or `{ signIn }`), and `StatusMark`
  carries its own stylesheet so islands outside the pattern bundle render it. New
  `FeatureOff` pattern.
