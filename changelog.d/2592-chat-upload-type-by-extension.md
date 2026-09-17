### Fixed
- **A chat upload is judged by its file extension when the browser cannot say
  what the file is.** The `Content-Type` a browser attaches to a picked file
  is read out of the machine's own type registry, not out of the file, so
  `POST /api/chat/uploads` was in effect checking the operating system rather
  than the upload: a `.rtf` arrived as `text/rtf` on one machine, as
  `application/rtf` on another and as `application/octet-stream` on a third,
  and only the third was refused — same file, same build, no difference either
  user could see. Either witness now suffices, the allowlisted content type or
  the accepted extension, and a refusal still needs both to fail. A content
  type the browser never identified is no longer quoted back as the reason,
  since it names nothing the reader can change; the message says which file
  and which extensions are accepted. A request that declares no content type
  at all is now checked too, rather than skipping validation entirely.
- **A file dropped anywhere in an upload dialog lands in its drop zone.** The
  zone is a modest box inside a full-screen overlay, and a file released a few
  pixels outside it disappeared without a trace — no chip, no toast, no error,
  no request. The page-level drop handler declines every drop that lands on an
  open upload dialog, correctly, but had nobody to hand it to, so it cancelled
  the browser's default and returned.
