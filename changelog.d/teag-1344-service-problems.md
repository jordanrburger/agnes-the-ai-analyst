### Added
- **Service problems for admins, behind the `synced_row_rules` switch (off by
  default).** A service app job, such as the Power BI sync, can tell every
  admin about a problem it cannot fix itself (a failed run, a role or table it
  left out) through `PUT /api/service-problems`, with a token scope only
  Agnes gives to a job run. Each problem is one item in the admins' Needs you,
  a job reporting the same problem every few minutes adds nothing, and the
  item is marked Handled once the job stops reporting it. The first problem of
  an outage is also posted once to the instance alert webhook
  (`notifications.alert_webhook_url`) when one is set.
