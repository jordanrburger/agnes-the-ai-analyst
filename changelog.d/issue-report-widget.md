### Changed
- **"Report a problem" hands off to your own feedback widget when you have one.** On an
  instance that injects a Marker.io widget through `instance.custom_scripts`, the rail
  button and the account-menu entry now open that widget instead of the native dialog,
  with the signed-in user set as the reporter and everything the dialog used to attach
  automatically — page, app version, browser, viewport, language, chat session id and
  the most recent client-side errors (always a complete JSON array) — passed along as
  `agnes_*` custom data; the widget takes the screenshot itself and files the report
  wherever it is connected (Linear, Jira, Slack, …). Nothing is stored in the instance
  on this path. Without a widget, whenever the hand-off throws, and when the widget
  script never loads (blocked by an extension, CDN unreachable — the click waits a few
  seconds, then falls back), the native dialog and `POST /api/issues` behave exactly as
  before. See `docs/issue-reporting.md`.
