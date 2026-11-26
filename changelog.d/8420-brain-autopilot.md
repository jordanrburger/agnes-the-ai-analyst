### Added
- **Brain autopilot: Agnes approves company memory on its own.** With the `brain_autopilot` switch on, a
  conversation that teaches or corrects Agnes is proposed at once, without memory domains or memory checks, and
  Agnes approves or rejects each proposal with one model call; proposals show **Approved by Agnes** or
  **Rejected by Agnes** with the reason. Conflicts, agreed metrics and glossary terms, and widening an item
  still go to people. Admins clear open proposals with `agnes admin memory autopilot run`. Off by default.
- **With Brain autopilot on, a correction the fast path catches no longer waits for the sensitivity sweep.**
  Agnes rates that one conversation at once, so its analysis starts within about a minute instead of up to 15.
