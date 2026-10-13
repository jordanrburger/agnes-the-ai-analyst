### Internal
- `GET /api/admin/sessions/{username}/{session_file}/transcript` now declares its response schema (`TranscriptResponse`, events as a union discriminated on `kind`), so the web app's generated API types cover it. The JSON it returns is unchanged.
