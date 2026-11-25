### Added
- **Read an artifact aloud.** A speaker button on the artifact page reads the
  version shown in a natural voice, with pause, stop, a choice of language
  (Czech, English, German, Slovak and Polish; the document's own language is
  detected), a voice per language and a reading speed. **Read from here**
  in the selection menu starts reading at the selected sentence, and back and
  forward buttons move by paragraph. The voice model
  (ZONOS3-Mini, Apache-2.0) runs on the instance's CPU, so the text never
  leaves the instance. Audio is prepared in the background when a version is
  published and kept, so reading usually starts at once. Tables are read row
  by row with their column names, and brackets, symbols, dates and common
  abbreviations are spoken as words. Kill switch `artifact_read_aloud` (on).
  Guide: *Listening to an artifact*.
