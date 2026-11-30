### Changed
- **Admin reads in a conversation no longer ask for an approval card.** An admin tool annotated
  read-only (such as the access picture, the jobs list or the config surface) now runs at once
  in a conversation that has admin tools on, as the same read through the agnes command line
  in the sandbox already did. Admin changes are unchanged: the server still holds every admin
  write per the admin change policy, whatever the tool says about itself. The two source
  previews and the sensitivity backfill estimate send their request as a change, so the policy
  still decides them.
