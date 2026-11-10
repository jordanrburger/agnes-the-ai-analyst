### Added
- **An admin can send one re-extracted chat conversation's signals to corporate memory.** Memory
  captures a conversation again only once it continues, so re-extracting an unchanged conversation
  left its new signals out of memory. `POST /api/admin/session-analysis/facets/chat/{thread_id}/capture`
  runs the same capture the session-facets job runs, on the stored signals, and answers with the
  capture status. Behind the `session_analysis_manual_capture` switch (off by default); each call
  spends one capture's AI calls. See `docs/session-analysis.md` → *Memory signals*.
