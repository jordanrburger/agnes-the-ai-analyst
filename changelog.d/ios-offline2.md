### Added
- **iPhone app: what you opened on the web is on the phone too.** Every artifact you opened on the web or on this phone in the last
  14 days is kept whole, with all its Pages (until now only the Page you read in the app); the app saves them while it is open on Wi-Fi, newest first, up to
  1 GB, and never removes something opened later to make room for something opened earlier. What you remove comes back only after
  you open it again. Web openings need `artifact_recently_opened`, saving needs `artifact_offline_copies`, and **Save what I read** turns it off.

### Changed
- **iPhone app: what you open in it with a connection is in your Recently opened list.**
- **iPhone app: saving for offline is one action.** Swipe an artifact's row to the right and lift the finger to save it, with no second
  tap (until now the swipe showed a button); swipe left to remove it. **Save for offline** replaces **Save again**, **Save the rest**, **Save its artifacts** and **Keep on
  this phone**, a saved artifact is no longer called partly saved, and a Space that opens on a written page is saved without its artifacts.
- **iPhone app: a comment written without a connection is posted by itself.** **Send** replaces **Save for later**: the app posts the comment
  once, on the version it was written on, when it is open and online. It can be changed or discarded while it waits, and one that
  cannot be posted stays with its reason. What was only typed, or saved for later by an earlier build, is still posted only by hand.
- **iPhone app: saved copies stay current while the app is open.** They are checked every hour, when Wi-Fi returns and when Low
  Power Mode ends, and a copy locked because its sharing changed is saved again by itself on Wi-Fi when you may still read it.
