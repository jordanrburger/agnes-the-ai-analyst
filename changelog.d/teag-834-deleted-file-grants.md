### Fixed
- **Deleting a file from a collection now removes the groups it was shared with.** Before, the
  shares stayed behind and the Access page listed them under the bare file id. The same
  applies to the members of a deleted archive, to a member dropped from a re-uploaded archive
  and to the files of a deleted collection. Replacing a file by uploading it again keeps its
  shares. On an instance that keeps its state in Postgres, shares left behind by earlier
  deletes are removed on upgrade.
