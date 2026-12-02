### Changed

- Saving a schedule approves every read-only tool of each connection its runs use, not only the reads the agent named, so a run that reaches for another read (such as who the signed-in user is) no longer stops on a denied call. Tools that change data are still approved one by one.
- A run nobody watches is no longer offered connected tools it could only be refused, so it never ends as Needs you over a tool nobody was there to approve.
- A scheduled run that delivered its result but had a refused tool call is shown as "Ran", not "Failed".
