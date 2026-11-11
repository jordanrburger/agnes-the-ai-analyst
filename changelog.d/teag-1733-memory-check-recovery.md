### Fixed
- **Memory proposals whose checks ran out of budget run again, and nothing waits
  as "Queued" for ever.** With the `memory_check_recovery` switch on (Instance
  settings → Knowledge & memory, off by default), a proposal whose checks stopped
  on the daily check budget is queued again once the budget has room for it, the
  one that waited longest first and only as many as what is left of the budget
  covers. Runs the budget stopped no longer use up its three tries. After running
  out on 7 separate days it goes to a person instead. An open proposal that has
  no checks and none queued is queued once more, then goes to a person. An
  update that would leave an item's statement as it is is no longer proposed.
  When an applied item's own check stops passing, its proposal now reads
  **Failed: this applied item's check stopped passing** instead of **Queued**,
  names the check and its last result, and asks you to revise the statement or
  retire the item. The item's page links to it, and it lists the other open
  proposals on the same item so you can decide them together.
- **Loop health counts open proposals the way Review does.** With the switch on,
  **Proposals to review** counts every open proposal, however old, so it matches
  Waiting on Review. It replaces "Proposals made, still open", which counted only
  memory proposals made in the chosen window. New **Waiting on a person**,
  **Stuck: waiting for budget** and **Stuck: no checks queued** facts show how
  many proposals are in each state and how long the oldest has waited.
