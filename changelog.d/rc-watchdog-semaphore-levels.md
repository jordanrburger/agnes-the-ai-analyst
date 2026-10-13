### Internal
- **An RC night whose tests did not finish on rc-qa is now RED, not AMBER.** The semaphore names the
  step that stopped it (the version check, the install, the time budget, an unfinished pytest run, a
  withheld report). AMBER is left for a failure that also fails on qa-baseline and for a failure that
  could not be compared.
- **The RC watchdog message lists only what failed, and where.** A step that did not finish is named
  by the job and step it failed on (`failed on '<step>' in job '<job>'`); steps that passed are no
  longer listed. When the error text of a failed run cannot be read, the message says why instead of
  leaving it out.
