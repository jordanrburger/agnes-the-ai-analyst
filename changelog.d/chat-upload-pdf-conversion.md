### Added
- A chat upload the assistant cannot read (a Word, PowerPoint, OpenDocument or RTF file whose text cannot be extracted, or a legacy `.doc`, `.ppt`, `.odt`, `.odp`, `.rtf` or `.potx` file) is converted to PDF by a background job and its text is delivered in a following message. The original is untouched and the PDF is stored beside it. A document whose XML markup expands past 64 MiB, or a legacy `.doc`, `.ppt`, `.odt`, `.odp` or `.rtf` file whose header is not that format, is refused before any conversion starts, and an instance without LibreOffice falls back to the existing note that the document could not be read.
- `GET /api/chat/uploads` returns a `conversion` status (`pending`, `ready`, `failed`, `refused`, `unavailable`, or null) and the chat shows it as a badge next to the file.
- The `features.chat_pdf_conversion` switch (on by default) and `chat.pdf_conversion` in `/admin/server-config` (`max_input_bytes`, `timeout_s`, `max_output_bytes`, `max_pending_per_user`), read on every call. Each conversion writes a `chat_upload.pdf_conversion` audit row.

### Internal
- New Postgres-only table `chat_upload_conversions` (Alembic revision `0242_chat_upload_conversions`) and worker job `chat-upload-pdf-convert` on the light lane.
