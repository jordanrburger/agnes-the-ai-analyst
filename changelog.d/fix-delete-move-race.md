### Fixed
- **Moving a file while it is being deleted no longer reports a successful move
  of a file that is then gone.** The move now waits for a delete running in the
  same server process and answers 404. An upload into a collection that a move
  is emptying keeps the collection alive, and an upload that arrives after the
  collection was removed answers 404 instead of storing a file nobody can reach.
  Replicas of a role-split deployment do not share this protection.
