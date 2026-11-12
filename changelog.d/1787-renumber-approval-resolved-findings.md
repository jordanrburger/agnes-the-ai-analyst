### Internal
- **A bot renumber also keeps an approval given for resolved Devin findings.**
  The approval bridge kept its approval after a `migration-renumber` push only
  when Devin's verdict text was clean, so a pull request approved because every
  Devin thread was resolved still lost it. It now keeps the approval when Devin
  has posted no verdict since it, that verdict lists no security issue, and
  every Devin thread is still resolved.
