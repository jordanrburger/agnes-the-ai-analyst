### Fixed
- **The email sender address in Settings must be one e-mail address.** Saving `email.from_address`
  as an object, free text, HTML, a value with spaces or line breaks, or anything longer than 254
  characters is refused with a 422 instead of being stored. A value stored before this fix that is
  not one address is no longer used as the sender: mail goes out as `noreply@example.com` and the
  server log says so, until an admin corrects the setting.
  `agnes admin config export` leaves such a value out and lists it under `hidden_invalid_keys`, so
  the exported file still applies.
