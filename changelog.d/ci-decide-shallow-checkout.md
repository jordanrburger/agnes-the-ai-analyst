### Internal
- The `decide` job of `ci.yml` checks out a merge-queue entry two commits deep instead of the whole
  history. A merge group's head is a merge commit whose first parent is its base, so the scope
  decision reads the same diff; when the base is not there, or a markdown-only entry needs the
  commit the markdown reads were measured at, the job fetches what is missing. Pull requests and
  pushes keep the full-history checkout.
