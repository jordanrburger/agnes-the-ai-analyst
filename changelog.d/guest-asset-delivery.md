### Fixed
- **An invited guest now sees the images and files of an artifact that has no
  public link.** The signed asset addresses in a guest's document are bound to
  that guest's invitation and sign-in session, and each asset request checks
  that the invitation is still live and the session not signed out; before,
  they were minted as anonymous and answered `404` on any artifact without an
  active public link. Public-link readers are unchanged.
