### Internal
- The Devin approval bridge now approves only a pull request head Devin has
  analysed. A push dismisses the bridge's approval at once, and the bridge
  approves again when Devin's review status lands on the new head, so a
  commit pushed after an approval can no longer reach the merge queue unseen
  by Devin. A thread the author answered and resolved still counts as
  addressed.
