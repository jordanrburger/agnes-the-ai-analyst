### Added
- **Haiku-backed features work on an instance whose Vertex region is the EU or
  US multi-region.** Those multi-regions serve only Claude 4.7 and newer, so
  image transcription, scan OCR, anonymization, auto-title, the chat readiness
  probe and the guardrail review answered `429` there. The new
  `ai.vertex.model_regions` setting in `/admin/server-config` sends a named
  model to its own region, e.g. `claude-haiku-4-5: europe-west1`; it is read on
  every call, so no restart is needed. An explicit
  `extraction.facts.vertex_region` still wins.
