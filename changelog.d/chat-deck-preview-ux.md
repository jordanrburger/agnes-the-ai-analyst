### Changed
- Chat deck preview: the slide sits on a framed mat so it reads as a slide in light themes, and the pane lists every slide as a numbered grid. A click on the slide enlarges it (the double click is gone), × in the enlarged view goes back to the side pane, and **Present** starts full screen from either size. ←/→ page the slides wherever the reader is, except while typing, in an open menu or dialog, or when scrolling a wide table sideways. Esc steps back one level. The header uses the app's icons, a PPTX badge, the slide count and the page's fast tooltips.
- Chat deck preview: closing the pane keeps only that deck closed. A different deck, or a new save of the same deck, still opens by itself. On screens narrower than 768px the pane never opens by itself.
- Chat deck preview: a chat with several decks gets a deck switcher in the pane header.
- Chat deck preview: when the slides can't be shown, the pane says why in plain words and makes **Download** the main action. **Try again** appears only for a failure of the server, and **Show slide text** only where the text can be read. Decks over the 60-slide cap count against their real length and say how many slides aren't previewed.

### Fixed
- Chat: file chips come back on the answers that delivered them when a conversation is reopened, reconciled or refreshed. Previously the only way back to a file was the Files drawer. A deck's name in its chip opens the preview, and the chip of the deck on screen is marked.
- Chat: a deck the agent saves again is shown again on engine-backed instances too, whose file listing carries no modification time. The answer that saved it gets a chip of its own.
- Chat: with a side pane open, the conversation header no longer wraps **Copy transcript** onto a line of its own over the messages.
