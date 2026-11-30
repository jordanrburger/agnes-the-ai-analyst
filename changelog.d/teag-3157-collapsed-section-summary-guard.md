### Changed
- **On a data app's page, the collapsed People & access and Data identity
  sections now say what is saved in them:** who can open the app (Private,
  Groups or Everyone) and whose access it reads data with ("Reads as you",
  "Reads as each person", "Reads as <service account>"). An MCP source's
  collapsed Advanced settings section shows its transport, endpoint URL or
  command, and whether it is enabled. On an artifact, the collapsed Webhooks
  section counts its webhooks ("0 webhooks" too), and Watch this artifact says
  "Watching" or "Not watching".

### Internal
- A CI guard and edit-time check for the `settings-overview-outcomes` UX
  principle: a settings section that starts collapsed fails when its summary
  is missing or fixed text. Sections that hold no saved value are exempted with
  a reason, and three known gaps are frozen as debt that may only go down.
