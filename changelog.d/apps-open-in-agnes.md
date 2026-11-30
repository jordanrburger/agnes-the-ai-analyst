### Changed
- **Opening an app takes you into the app.** With agent access to data apps on,
  a hosted app's card in Apps and Artifacts opens the app inside Agnes instead
  of a separate tab or its settings page, and the app page's main button is Open; Redeploy and
  Open in a new tab move to the ⋯ menu. Settings stay one click away in the
  card's ⋯ menu.
- **An app opens on its first declared tab.** When an app declares tabs for
  agents, Open in Agnes starts on the first one instead of the app's home
  page, and the address carries that tab, so pinned tabs, the address and Ask
  agree on where you are.
- **The app header says how the app is and who sees what.** The status shows
  next to the name in every state, including Running, and a chip names who can
  open the app, whose data it reads and how many agents can read it. For the
  owner and admins it turns amber when a shared app reads data as its owner,
  and it links to the setting.
- **An app that can't be shown says why and what to do.** Stopped, failed,
  not yet published, linked, trashed and draft apps each get their own message
  with one action: Start for whoever manages it, Email the owner for everyone
  else, Open on the external service for a linked app, or the logs or settings.
  Start brings back the version that was live, not newer code, and is also the
  main button on a stopped app's settings page. A never-deployed app reads Not
  published yet, and Back from an open app returns to All apps.
