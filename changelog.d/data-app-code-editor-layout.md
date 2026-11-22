### Added
- **An app's code opens on the whole screen.** **Full screen** in the Code tab, on
  the app's page and in the app pane next to the chat, opens the code on its own
  page: the files on the left, the open file across the rest of the screen and
  the draft's changes in a side panel, with Publish and Exit full screen in the
  bar.

### Changed
- **The Code section on an app's page starts closed.** It shows how many files
  the app has and how many changed in the draft, with **Open the code**, so the
  push access under it stays in view; **Hide code** closes it again.
- **The Code tab is laid out like an editor.** One bar holds whose code you see,
  Code and Changes, Clone…, Full screen and Publish. The files and the open file
  share one frame of a fixed height, each scrolling on its own, and long lines
  scroll sideways instead of wrapping. The open file has its name, Save and a ⋯
  menu (Discard edits, Revert file) in one row. In a narrow pane, Files switches
  between the list of files and the open file.

### Fixed
- **Live in the Code tab no longer fails on an app that was never deployed.** The
  draft menu shows Live disabled with the reason, and Compare with leaves it out,
  until the app has a deployed version.
