### Fixed

- **In-chat data-app preview hung on "Setting up your app…" for any app that
  was already deployed.** Asking the chat to show an existing app opened the
  preview pane and left it spinning indefinitely. Both `agnes_data_app_preview`
  docstrings and the bundled `agnes-data-apps-extras` skill prescribed a
  two-call cadence written for the authoring path — open a placeholder, then
  poll `data_app_get` until the app reports `running` before passing the live
  URL. A `sleeping` app (the normal state of anything idle for 30 minutes) is
  woken *only* by an inbound request to the proxy, so that poll waited on a
  state change that only the iframe it was gating could cause. The tool now
  resolves the live URL itself whenever the app is in a state the proxy serves
  (`running`/`sleeping`/`deploying`, keyed on `REACHABLE_STATES`), so showing
  an existing app is one call and the iframe's own load performs the wake; an
  app that is not up yet still gets the placeholder, and an explicit `url`
  still wins. Fixed on both MCP surfaces, with the guidance corrected to match.
