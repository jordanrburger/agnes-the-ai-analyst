### Changed

- **Server config is redesigned.** `/admin/server-config` now opens on an
  overview: what needs attention (from real server checks only), setup
  progress and recent changes, with the areas (sign-in, AI, chat, costs, data,
  knowledge, integrations, privacy, look & feel, server) in a sidebar. Each
  area has its own page (`/admin/server-config/<area>`): the few settings most instances change on top as
  plain controls, connections to other services, and everything else under
  Advanced settings by group. Edits in an area are reviewed and saved together;
  risky changes state their consequence and need an acknowledgement. Saved
  changes that wait for a restart show in a banner, with a restart button where
  the server can restart itself and a message for the operator where it can't.
  Search covers every area and answers questions such as "who can sign in".
  A change history lists who changed what; each area's Change history button opens it filtered to that area. Settings can be exported to a file
  and imported, with every imported value shown, and risky ones acknowledged,
  before saving. Every connection is set up on the page itself: the AI key,
  chat key, Keboola and BigQuery, Slack, Jira, the support mirror, company
  single sign-on, Okta group sync, file storage, monitoring, usage reporting,
  restarting processes, and the artifact security check and summaries. Each
  shows its status in words, takes keys that are never shown again once saved,
  and has a Test button where the service can be tested; only a passing test
  reads as working, and the last result ("checked 2 days ago by …") is kept for
  every admin. Picking a colour theme previews it on the page before saving,
  the AI model is chosen from the provider's models, the change history can be
  filtered by area, person and time with each line linking to its setting, and
  pressing Enter in search opens the best match. Area pages show what a company
  admin decides; timeouts, capacity limits, storage and monitoring addresses
  and rollout switches sit in the Server & operations area, grouped by the area
  they belong to. Settings that only repeat another page, are locked to the
  deployment, are internal tuning, or that nothing reads are left off the page
  and keep working from the configuration file. Old links to a section
  of the page (`/admin/server-config#cfg-s-chat`) open the matching area. The
  previous page stays at `/admin/server-config/classic` for one release as a
  fallback.

### Internal

- `GET /admin/chat/readiness`, `POST /admin/chat/secrets`,
  `POST /admin/chat/secrets/test` and `POST /api/admin/keboola/test-connection`
  now declare typed responses; what they return is unchanged.

- New `SideNavPage` pattern (with `SideNav`) in `web/src/patterns/` for pages
  with a secondary sidebar: a full-height column of sections that stays put while
  the content scrolls, with the site footer moved into the content column; its
  Storybook story explains when and how to use it. `AppLink` moved to its own
  module.

- New `SettingsOverview` and `SettingsArea` archetypes in `web/src/patterns/`
  (shared parts in `settingsParts.tsx`) for large settings surfaces split into
  areas, with stories and tests; the archetype guard accepts them from their
  own files.
