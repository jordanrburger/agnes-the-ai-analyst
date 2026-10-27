### Fixed

- **Typing in a long chat no longer lags.** On each keystroke the chat composer set its height to `auto` and read it back, and each of those two steps made the browser lay out the whole conversation again. In a chat with about 50 turns that took about 220 ms per key. The composer now measures its text on a hidden copy of itself and changes its height only when the number of lines changes. Typing in the same chat now gives no long task, and a new line gives one layout of about 250 ms.
