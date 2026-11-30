### Added
- **A hosted data app can put what needs a person into Inbox and Home's Needs you, and people choose which kinds
  they see.** An app lists its kinds of signal under `signals` in `agnes-config/views.json` and names a read-only action
  that returns the ones open right now; Refresh, `agnes app signals refresh` or
  `POST /api/data-apps/{slug}/signals/snapshots` runs it, or the app pushes them itself with its own token
  (`PUT /api/data-apps/{slug}/signals`, `agnes app signals publish`, MCP `data_app_signals_publish`). Each signal is one Inbox item for the app's owner and for everyone who follows its
  kind, resolved when the app stops reporting it. A person picks the kinds on the app's page, with `agnes app signals
  follow` or `PUT /api/data-apps/{slug}/signals/follow`; the owner follows every kind until they choose. It is part
  of "Agent access to data apps" and needs Postgres; read `GET /api/data-apps/{slug}/signals` or `agnes app signals
  list` for the kinds and open signals.
  Until an app lists kinds, the Signals section explains what signals are and how to add them; it also shows when
  the app last reported, and a scheduled app job can report while the app sleeps.
  The data-app-builder skill teaches the builder agent how to add them (`references/signals.md`), and an
  Inbox signal opens in its own panel with the app, kind, severity and a way to stop that kind.
  Choosing kinds and refreshing are also MCP tools (`data_app_signals_follow`, `data_app_signals_refresh`), so chat and
  assistants can do everything the Signals section does.
