### Fixed
- **Live data in an artifact keeps the limits of the credential that opened the
  page.** An admin's personal token limited to their stack (the CLI and phone
  default) no longer reads tables outside that stack through a page it opened,
  and an admin viewing as another admin no longer reads with that admin's full
  reach. Results of Agnes usage tables cached under a wider credential are not
  served to a narrower one; results of those tables cached before the upgrade
  ask for one refresh.
- **A password set or changed on an artifact cuts off live data at once** for
  pages that are already open, instead of when their token next renews (up to
  15 minutes). The page says to reload it.
- **One-time codes in Page embed, editor preview and sign-in handoff addresses
  are hidden in access logs**, like those of artifact embeds.
