### Fixed
- **A code block in the reply box hides its fences like every other mark.**
  Bold and italic hid their markers once the caret left them, but a fenced
  code block kept both fence lines on screen wherever the caret was. The
  fence lines now collapse while the caret is outside the block and come
  back when it enters, and the posted comment still carries them.
- **A bare web address no longer vanishes from the reply box.** Typing
  `https://...` or `www.` and moving to another paragraph hid the whole
  address, because the editor treated it as a link destination to tuck away.
- **The reply box previews a link only when the thread will render one.**
  `[WIP]`, `[text][ref]`, an unfinished `[text](`, an empty destination and a
  refused `javascript:` address all previewed as underlined link text with
  their brackets hidden, then reached the reader as literal source. The box
  now asks the thread's renderer, and a link's title and padding no longer
  linger in the preview.
- **Underlined headings and indented code no longer preview as formatting
  the thread will not show.** A line underlined with `===` or `---` previewed
  as a heading and a four-space indent as code, while the thread renders
  both as ordinary text.
- **Bold, italic, inline code and link no longer wrap the space or newline a
  selection picked up.** A double-clicked word with its trailing space, or a
  triple-clicked line, came out as `**word **`, which the thread prints with
  the asterisks showing.
- **Bold, italic and inline code over several lines mark each line.** One
  pair of markers round list items, quoted lines or two paragraphs broke the
  first list item and left both markers printed in the thread. Code blocks,
  headings, rules and table rows in the selection keep their structure.
- **Bold, italic and inline code take their mark back off when pressed
  again.** A second press wrapped the word a second time, giving
  `****word****`, so un-bolding meant deleting hidden characters by hand.
  This holds for a selection over several lines too.
  A different mark still nests, so Italic inside bold adds italic.
- **Code block no longer adds a blank line for a triple-clicked line.** The
  newline the selection picked up landed inside the block.
- **A link reference line keeps its source in the reply box.** `[ref]: url`
  hid its brackets and address once the caret left, while the thread prints
  the line as written.
