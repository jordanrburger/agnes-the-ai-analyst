### Added
- **A framed app can ask Agnes.** An app opened with **Open in Agnes** can
  send a question to the Ask panel next to it, so a control inside the app, such
  as an **Ask Agnes** pill over selected text, answers in the same panel as the
  bar at the bottom. The page accepts the message only from the framed app itself,
  at its own address, right after you used the app, and only when the bar is
  available. See
  [Ask Agnes about an app](/documentation/data-apps).

### Changed
- **A framed app follows the light or dark theme.** The page tells an app opened
  with **Open in Agnes** which theme is on, and again when it changes, and the
  app fills the space above the Ask bar instead of leaving a gap.
- **The conversation opens below the app.** In an app opened with **Open in
  Agnes**, the answer appears in a panel under the app that holds the Ask bar at
  its foot, so the bar reads as part of the conversation, without divider
  lines. The
  conversation has a row of small chat icons for your earlier conversations about
  the app (a trash icon on hover or focus deletes one), a button for a new one and a
  close button; **Show conversation** brings it back.
- **The panel can be made taller or shorter.** Drag the edge between the app and
  the panel, use the up and down arrow keys on it, or double-click it to go back
  to the default height; the height is remembered.
- **An app's own agents answer questions asked in it.** When an app's agents are
  limited to a chosen few under **Only some agents**, a question asked in the app
  goes to the one of them whose description fits it best, and the conversation
  shows which agent responded as a chip in the bar. With no list, the default agent answers as before.
- **Pinned can be folded away like Chats.** The Pinned heading in the left menu
  is a button that collapses and expands the list, and Agnes remembers it.
- **The follow-up question in the Ask bar comes from the answer.** After an
  answer, the grey suggestion you accept with **Tab** is a short question a light
  model writes from that answer. Without a model, or if it fails, the bar offers
  a general question as before.
