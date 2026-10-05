### Fixed
- **A reader of a higher audience tier no longer sees less than a reader of a lower one.**
  A Scope's audience classes are a hierarchy, most privileged first, but graph
  visibility treated them as independent sets, so a `full` reader outside the
  `redacted` groups could not see a claim written only for `redacted`. A held
  class now also grants every class below it; the reader still gets the variant
  of their own, most privileged, class when several exist. A lower class still
  never sees a claim written for a higher one.
- **Graph Ingest refuses an `evidence[].audience` that is not one of the
  collection's audience classes** (`422` `unknown_audience_tier`, listing the
  offending rows and the collection's classes); previously such a claim was stored
  but invisible to everyone but admins.
- **The same quote in the same document can be written once per audience.** The
  claim uniqueness key now includes the audience, so a second audience variant of
  an already-ingested quote is no longer silently dropped. Alembic revision
  `0202_claims_audience_unique` rebuilds the index; no data changes.
