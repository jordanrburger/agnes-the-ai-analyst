### Changed
- **Session analysis re-analyses conversations once on instances with
  corporate memory on.** The signals prompt version moves from 3 to 4, so
  conversations analysed under an earlier wording of the version 3 prompt are
  analysed again with the current one, at the per-conversation cost the
  backfill estimate on `/admin/session-analysis` shows. A lesson the
  conversation already contributed to a proposal is not proposed again, and a
  rejected lesson stays rejected unless new people teach it after the
  rejection. Signals the new prompt no longer finds do not withdraw evidence
  from existing proposals or items, so a person still decides those.
  Instances with corporate memory off re-analyse nothing.
