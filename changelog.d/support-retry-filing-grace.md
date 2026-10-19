### Fixed
- **A report is less likely to be filed twice.** The `support-sync` retry
  worker could send a report while the report's own immediate send was still
  filing it, and both could reach the support tracker before either recorded
  a ticket. The worker now leaves a report alone until it is 2 minutes old.
  The immediate send normally finishes well inside that: up to 20 seconds
  waiting for the screenshot, the operator webhook (10-second timeout), then
  the file call (30-second timeout per connection phase). An immediate send
  that runs past 2 minutes can still be overtaken. A report the immediate
  send did not file goes at the first tick past its backoff and past
  2 minutes, whichever comes later.
