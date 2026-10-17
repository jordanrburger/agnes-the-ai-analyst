### Fixed
- **The Library's New collection dialog says when the collection will be shared with Everyone.** On an instance
  that shares admin uploads automatically (`library.auto_share_admin_uploads`), an admin who grouped files into a
  new collection was told it starts private and that people would lose access, or was told nothing, while the
  collection was shared with Everyone. The dialog now says so for those admins. Everyone else keeps today's note.
  If the share with Everyone fails and a picked file is shared, the dialog moves nothing and says why.
