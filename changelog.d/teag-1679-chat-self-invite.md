### Fixed
- **Inviting yourself into your own chat now answers `422 invitee_is_you`** instead of a server
  error. `POST /api/chat/{session_id}/invite` with your own address, in any letter case, used to
  answer 500 after it had already marked the chat as shared; it now refuses before anything is
  written, so the chat stays as it was.
