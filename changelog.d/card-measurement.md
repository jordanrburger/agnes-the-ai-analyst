### Added
- **Admins can see how fast and where chat approvals and questions are answered.** `agnes admin cards report` (REST
  `GET /api/admin/cards/report`, MCP `admin_cards_report`) counts the approval and question cards of the last
  `--days` days by outcome and by the client that answered, with the median and 90th percentile time to an answer
  and the push notifications sent and opened. Only times and outcomes are kept, never a prompt, title, command or
  answer, for as long as the audit log is kept.
- **A tapped push notification can be counted as opened.** Push notifications carry a `delivery_id`, which the
  iPhone app can report with `POST /api/v1/me/push-deliveries/opened`. Clients name themselves in the `X-Agnes-Client` header
  (`iphone`, `macos`, `web`, `cli`); answers use it for these numbers only.
