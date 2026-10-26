### Added
- **Topic Findings flag the Conversation Topics and Categories that need
  attention.** A daily job (no LLM calls) checks each active Topic and
  Category over a 30-day window for low success, recurring missing
  knowledge and repeated teaching, with thresholds under
  `session_analysis.findings` in Instance settings. Findings are listed on
  the Improvement page's **Topic Findings** tab, where an admin can dismiss
  one; a finding closes itself once its condition stays clear for a full
  window and never changes anything by itself. Open Knowledge Questions show
  their Conversation Topic and list questions from a Topic with recurring
  missing knowledge first, and memory proposals show their Topic and, when
  people there keep teaching the assistant, say so for the reviewer. API:
  `GET /api/admin/session-analysis/taxonomy/findings`, `POST
  .../findings/{id}/dismiss`. CLI: `agnes admin session-analysis findings
  list|dismiss`. MCP: `admin_session_taxonomy` with `findings=true`, which
  returns no conversations. Off by default behind
  `session_analysis.findings.enabled`. Postgres app-state only.
