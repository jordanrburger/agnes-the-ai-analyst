### Added
- **More memory checks that waited for budget run each day.** With the new `memory_check_measured_estimate`
  switch on (off by default; needs `memory_check_recovery`), budget recovery counts each evaluation at the mean
  cost of the proposal evaluations that finished in the last 7 days, instead of the most an evaluation could
  cost, so it re-queues as many waiting proposals as today's check budget really covers. The daily check budget
  still stops spending; an evaluation that runs out halfway waits again. Admins turn it on under Server
  configuration → Knowledge → Corporate memory.
