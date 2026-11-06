### Added
- **Visits now cover everyone who opens an artifact, with signed-in readers named.**
  With Access analytics on, a signed-in reader's load of any artifact, public or
  not, becomes a visit with time and scroll, recorded under their name. The
  Visits table on the artifact page has a Reader column, and `agnes artifact
  visits`, `artifact_visits` and `GET /api/artifacts/{id}/visits` return a
  `reader` for each visit (a person, or Anonymous for a public-link reader). The
  reader notice and menu say the visit is recorded under the reader's name. The
  `engagement` webhook adds `reader.signed_in` and never carries a name, email
  or user id. An admin's view-as open is not measured. No rollout switch, by the
  same decision as visits on public links.
