### Fixed
- **`agnes agent ask` no longer prints your message in its rerun hint.** The
  hint printed before each request echoed the whole message, so a password or
  token in it ended up in terminal scrollback, CI logs and captured output. It
  now shows only the idempotency key and the options to repeat, with
  `<the same message>` in place of the text.
