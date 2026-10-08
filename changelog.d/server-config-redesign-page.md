### Added

- **A redesigned Server config page, behind a switch.** With
  `features.server_config_redesign` on, `/admin/server-config-next` opens on an
  overview: what needs attention (from real server checks only), setup
  progress, and one card per area (sign-in, AI, chat, costs, data, knowledge,
  integrations, privacy, look & feel, server) with its status in plain words.
  Each area has its own page: the few settings most instances change on top as
  plain controls, connections to other services, and everything else under
  Advanced settings by group. Edits in an area are reviewed and saved together;
  risky changes state their consequence and need an acknowledgement. Saved
  changes that wait for a restart show in a banner, with a restart button where
  the server can restart itself and a message for the operator where it can't.
  Search covers every area and answers questions such as "who can sign in".
  A change history lists who changed what. Settings can be exported to a file
  and imported, with every imported value shown, and risky ones acknowledged,
  before saving. The chat key and the Keboola / BigQuery connections are set up
  on the page itself: each shows its status, takes a new key (never shown again
  once saved), can remove a stored data source key, and has a Test button with
  a plain result. Other connections still open the current page, which stays
  unchanged.

### Internal

- `GET /admin/chat/readiness`, `POST /admin/chat/secrets`,
  `POST /admin/chat/secrets/test` and `POST /api/admin/keboola/test-connection`
  now declare typed responses; what they return is unchanged.

- New `SettingsOverview` and `SettingsArea` archetypes in `web/src/patterns/`
  (shared parts in `settingsParts.tsx`) for large settings surfaces split into
  areas, with stories and tests; the archetype guard accepts them from their
  own files.
