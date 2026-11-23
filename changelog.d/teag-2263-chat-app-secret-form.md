### Added
- **The web chat sets an app's secret through a secure form.** When an app the
  assistant builds needs a token, it shows a card instead of telling you to run
  `agnes app secrets set` in a terminal. The value goes from your browser
  straight to the app's encrypted secrets, never to the chat or the assistant.
  The form recommends a service token over a personal access token, records who
  owns the token in the audit log (never the value) and offers the redeploy the
  running app needs. The owner, a collaborator or an admin can use it, as on the
  app's page. `agnes app secrets set` takes `--token-kind` and `--token-owner`
  for the same audit entry. See /documentation/data-apps.
