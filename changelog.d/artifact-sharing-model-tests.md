### Fixed
- **Giving "everyone" a Commenter or Editor role on an artifact is now a clear
  refusal instead of a server error.** `everyone` is a sharing scope, not a
  group, so it can only be a Reader; `PUT /api/sharing/artifact/{id}` with
  `levels: {"everyone": "commenter"}` (or `editor`) answers
  `422 invalid_level` and writes nothing.
