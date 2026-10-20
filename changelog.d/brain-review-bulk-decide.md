### Added
- **Approve or reject proposals from the Review list.** Waiting rows you can decide have Approve and Reject buttons, and you can select several rows to approve or reject them together. The confirmation names how many proposals it covers and what changes in memory (adds, updates, retires). If some fail, a dialog lists which and why, and they stay selected.
- `GET /api/memory/proposals` accepts `status=open` (every proposal still waiting), `q` (search title and statement) and `cursor` (page newest first with the returned `next_cursor`), and returns `can_decide` per proposal and `status_counts`.

### Changed
- Approving a proposal whose checks failed or did not finish, or that reads as an instruction to an agent, now shows a warning and the button reads "Approve anyway", on the Review list and on the proposal page alike.
- The Review list no longer loses waiting proposals when more than 200 proposals have been decided, and shows check and next-step details without a mouse.
