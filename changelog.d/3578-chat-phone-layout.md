### Fixed
- **Chat on a phone: the conversation header no longer floats over the answer.**
  Below 600px the thread title, agent chip and the Files / Copy transcript
  buttons stacked into a ~150px see-through column over the scrolling answer
  and caught taps meant for it; on a tablet the two buttons wrapped onto a
  second line. On a phone the header is now two compact lines: the
  conversation title has the whole first line, the agent and (when there are
  any) "N files" sit under it, and Copy transcript moves into a labelled "⋮"
  menu that also shows the full title. Tablet and desktop keep their one
  labelled row, whose empty stretch now lets clicks through to the answer, and
  a long agent name ends in "…" instead of being cut mid-letter. The Session
  files drawer and the artifact panel had the same stacked header on a phone
  and are one row again too (#3578).
- **Tables in a chat answer show that they scroll on a phone.** A table wider
  than the screen now gets the same edge fade the rest of the app uses for a
  cut table, instead of ending mid-word with no hint there is more.
- **iPhone no longer zooms the page when you tap a text field.** Below 640px
  every text input, textarea and select is 16px, the size under which iOS
  Safari zooms on focus (the chat composer was 14px, toolbar searches 13px).
- **"Jump to latest" is a small round arrow on a phone.** The centred,
  labelled chip sat on the line you were reading; it now sits at the
  composer's trailing corner and keeps its accessible name.
