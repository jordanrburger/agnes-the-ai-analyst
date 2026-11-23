### Added
- **An app's code opens on the whole screen.** **Full screen** in the Code tab, on
  the app's page and in the app pane next to the chat, opens the code on its own
  page: the files on the left, the open file across the rest of the screen and
  the draft's changes in a side panel, with Publish and Exit full screen in the
  bar.

### Changed
- **The Code section on an app's page starts closed.** It shows only **Open
  the code** with how many files the app has and how many changed in the
  draft, the same on the live app and on a draft. Opened, the code sits in one
  frame with its own bar, and **Hide code** closes it again. An app with no
  code yet shows **No code yet** with its push address at once; once it has
  code, **Clone…** gives the address.
- **The Code tab is laid out like an editor.** One bar holds whose code you see,
  Code and Changes, Clone…, Full screen and Publish. The files and the open file
  share one raised frame of a fixed height, with its bar and the files on a grey
  band and the code on the page background, each scrolling on its own. The
  folders start closed except the one holding the open file, and long lines
  scroll sideways instead of wrapping. More files are coloured: R, Jsonnet,
  `.bash` and `.zsh`, and `.conf`, `.ini` and `.cfg` settings files. The open
  file has its name, Save and a ⋯ menu (Discard edits, Revert file) in one row.
  In a narrow pane, Files switches between the list of files and the open file.

### Fixed
- **The Code tab's bar no longer shifts while it loads.** Publish shows on a
  draft at once (disabled until the draft's changes load), the live app shows
  Live where a draft shows its draft menu, and Clone… stays while you look at
  another draft.
- **Live in the Code tab no longer fails on an app that was never deployed.** The
  draft menu shows Live disabled with the reason, and Compare with leaves it out,
  until the app has a deployed version.
