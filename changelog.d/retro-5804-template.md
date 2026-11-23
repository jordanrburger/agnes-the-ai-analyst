### Fixed
- **The campaign-with-partner-email workflow example no longer blocks or loses
  campaigns.** It starts from a form that names the campaign, so one finished
  campaign no longer blocks the next, and a campaign that failed can be started
  again. The Slack hand-off, the Jira issue and the partner email each dedupe on
  the campaign id, so a second start sends only what was not sent yet and the
  partner gets each campaign's email once.
