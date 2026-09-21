### Added

- Analyst sessions (`/admin/sessions`, `agnes admin sessions search <term>`) can now find a session by **what it was about**. The page's search box matched only session ids and filenames — strings nobody knows by heart; it now also reads the transcripts of the sessions the visible filters have already narrowed to, and matches the session-analysis pipeline's own task label and summary where a conversation has been analyzed. Every row says **where** it matched (id, summary or transcript) and shows the line it matched on, because a hit in a filename and a hit in what someone actually asked are not the same evidence.
- The search **says what it did not read**. The scan is bounded by a file count, a byte budget and a deadline, and the answer carries `candidates`, `scanned`, `unsearched`, `unreadable` and `complete`: "12 sessions match — 97 of 100 NOT searched, too many sessions in this window" instead of a confident short list. A window too large to read otherwise looks exactly like a window with nothing in it, and a transcript that would not open would pass for one with no match.

### Changed

- The KPI tiles on `/admin/sessions` now always describe the whole window, never the text search. Their counters are SQL aggregates that cannot see inside a transcript, so narrowing them by a term matched in file content would have put two different populations on one screen; the search line under them says so.

### Changed

- The KPI narrative on `/admin/sessions` no longer lists the search term among its filters. The tiles are asked for the whole window on purpose (SQL aggregates cannot match inside a transcript), so naming the term there put whole-window totals under a label claiming they described the matches — it now says "whole window, not the text search" instead.

### Internal

- Transcript search is **on demand, never indexed** (`src/session_search.py`, a pure scanner with no DB/HTTP/config): an index would copy conversation text into app-state, which is a privacy decision this feature should not make on its own, plus a second copy to keep current. Nothing is read unless somebody searches. Reads are admin-gated, path-contained to the session root (a stored `session_file` still reaches the filesystem, so it is validated, not trusted), and audited as `admin.sessions_search` — distinct from `admin.sessions_browse` because this one returns snippets of conversation text.
