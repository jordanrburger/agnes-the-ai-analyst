### Fixed
- **A code block in the reply box hides its fences like every other mark.**
  Bold and italic hid their markers once the caret left them, but a fenced
  code block kept both fence lines on screen wherever the caret was. The
  fence lines now collapse while the caret is outside the block and come
  back when it enters, and the posted comment still carries them.
- **A bare web address no longer vanishes from the reply box.** Typing
  `https://...` or `www.` and moving to another paragraph hid the whole
  address, because the editor treated it as a link destination to tuck away.
