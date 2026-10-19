### Changed
- The owner of an artifact can now set, change or remove the password of its
  public link in the People & access panel, right under the Public link
  choice, and save it together with the other access settings. Switching to a
  public link with a password is one save: the link never opens without the
  password, even for a moment.
- `PUT /api/artifacts/{id}/visibility` accepts an optional `password`, set in
  the same write as the switch to `public`; a refused password leaves the
  visibility unchanged.
