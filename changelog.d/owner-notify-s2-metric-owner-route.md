### Added

- With metric governance on, proposed organisation-wide changes to a metric and reports that it gave a wrong answer go to the metric's owner instead of the admins, as one Inbox notification per metric that counts what waits and comes back as new only when that count grows. The owner decides the changes from the proposal page, seeing an evidence summary (how many conversations and people, when, which signal kinds) rather than other people's conversations, and resolves the reports. New: `GET /api/metric-catalog/{metric_id}/waiting`, `POST /api/semantic-feedback/{feedback_id}/resolution`, `agnes metrics waiting <metric_id>` and `agnes metrics reports resolve <id>`.

### Changed

- An admin-queue notification for a semantic finding or a wrong-answer report that now goes to the metric's owner is marked handled with "Sent to the metric owner".
