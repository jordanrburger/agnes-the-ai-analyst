### Added
- **Brain autopilot: Agnes approves company memory on its own.** With the `brain_autopilot` switch on, a
  conversation that teaches or corrects Agnes is proposed at once, without memory domains or memory checks, and
  Agnes approves or rejects each proposal with one model call; proposals show **Approved by Agnes** or
  **Rejected by Agnes** with the reason. Conflicts, agreed metrics and glossary terms, and widening an item
  still go to people. Admins clear open proposals with `agnes admin memory autopilot run`. Off by default.
- **With Brain autopilot on, a correction the fast path catches no longer waits for the sensitivity sweep.**
  Agnes rates that one conversation at once, so its analysis starts within about a minute instead of up to 15.
- **With Brain autopilot on, a fact with one guessed detail is no longer lost.** When Agnes says no only because a
  proposal adds something the person did not say, it shortens the fact to their words and decides again, and an update that would drop part of the stored fact is rewritten to keep it; admins
  can judge Agnes's earlier rejections again with `agnes admin memory autopilot run --rejected`.
- **With Brain autopilot on, each Brain page covers one subject.** Agnes no longer fills a page with unrelated facts
  to reach three; a fact that is not on a page yet, or not in its latest wording, is given to conversations on its own.
