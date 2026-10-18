### Changed
- **A calmer indigo look on every page.** The paper theme's accent moves from
  sky blue to indigo, the page background and borders get lighter, and cards
  use a 12px corner. Secondary buttons use one shared tint.
- **New Agnes icons in the sidebar and for the things you work with.** Chats,
  the inbox, memory, data, files, folders, skills, connections and the rest
  share one soft, rounded drawing style, and the page you are on fills its
  icon softly in the accent colour. Library tiles, chips and the Inbox use the
  same icons on every page.
- **Each kind of item has one colour, shared by every page.** Data is aqua,
  files amber, skills violet, connections and plugins cobalt, apps mint, agents
  navy, memory orchid, recipes sky. Tiles are a soft tint with the icon in a
  deeper shade, and dark mode uses the light versions of the same colours.

### Internal
- One icon set for every page: `web/src/patterns/icons/agnes-icons.json`,
  drawn by `AgnesIcon` in React and by the generated `macros/_agnes_icon.html`
  and `static/js/agnes_icons.js` on server-rendered pages
  (`python scripts/agnes_icons.py`; `tests/test_agnes_icons.py` fails when they
  drift). Rules D42 and D44.
- Shared React patterns the Library and Agents pages are built on: `IndexPage`
  single-list mode with view tabs, saved views, display options and a docked
  side panel; `AccessCell` and `sharing.ts`, one sharing vocabulary (Private,
  Groups, Everyone, Public link, Waiting for approval), mirrored in
  `app/web/vocabulary.py` (D45, D46); `StatusMark` and `statusWords.ts`;
  `AgentAvatar`, `ActorHeader`, `OutcomeView`, `ResourceName`, `ResourceMarks`
  and `FactList`. New guards keep lists on `IndexPage`, keep design-system
  modals behind the shared dialog shells and keep retired sharing words out.
