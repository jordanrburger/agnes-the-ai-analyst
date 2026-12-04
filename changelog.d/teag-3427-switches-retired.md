### Removed
- The `answer_card`, `chat_artifact_sharing` and `agent_surface_parity`
  switches. A chat answer with one headline number always shows it as an answer
  card, sharing an artifact from a person's own chat always happens at once with
  an Undo, and a person always manages their agents' settings changes,
  connections, approval level and data package access requests from the CLI and
  their Claude connector too (agent runs still never). These can no longer be
  turned off; a leftover `features.answer_card`, `features.chat_artifact_sharing`
  or `features.agent_surface_parity` value is ignored.
