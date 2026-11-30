### Changed
- **The workflow activation dialog is one short summary you can confirm in a few seconds.** It opens with
  one sentence of what will run ("This version will run with your rights: 8 steps, Mondays at 7:00 AM
  (Europe/Prague time) and when you press Run now."); a first activation no longer lists every step, and a
  later one names the changed steps by their titles. "Where data goes" names each source once, every artifact
  or other place its data may reach with who can open each artifact (Private, its groups, Everyone, Public
  link), and asks for one confirmation that covers every place; which sources reach which place folds
  away, and ids show only on hover. Each place is still recorded on its own and a write still checks it.
  The optional note sits behind **Add a note to this activation**, and **Activate** says why it is off.
  The readiness check's destination groups carry `destination_title` and `destination_sharing` for an
  artifact the caller may open. See [Workflows](/documentation/workflows).
