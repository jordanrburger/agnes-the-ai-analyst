### Changed
- **Session analysis re-analyses conversations once on instances with
  corporate memory on.** The signals prompt version moves from 3 to 4. The
  prompt changed three times under version 3: it no longer records knowledge
  graph or document defects, tool behaviour or guesses as knowledge; a source
  gap proposes the rule it implies or nothing; and transcripts with no
  conversation are skipped. Conversations analysed before those changes still
  carried their older signals. Each chat and analyst conversation is analysed
  again once with the current prompt, at the per-conversation cost the
  backfill estimate on `/admin/session-analysis` shows. Lessons already turned
  into memory proposals, including rejected ones, are not proposed again.
  Instances with corporate memory off re-analyse nothing.
