### Added
- **Approve or deny from an iPhone notification.** An approval the server marks
  as safe to answer from the phone has **Approve** and **Deny** on its
  notification (the phone must be unlocked); the answer goes to the server the
  notification came from, and a failed or late answer shows **Open Agnes to
  check** without retrying. The approval card in the app now shows the agent,
  the tool, what will happen and why.

### Changed
- **Face ID moves from opening a notification to approving a risky request.**
  Opening a needs-you notification on the iPhone no longer asks for Face ID;
  approving, in the app, a request that can send, share or delete something
  does. Messages sent from the iPhone are marked as coming from a phone so the
  server can answer them shorter.
