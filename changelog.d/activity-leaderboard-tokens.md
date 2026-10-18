### Changed
- **The Activity center leaderboard ranks people by tokens used.** The opt-in
  "A little friendly competition" section on `/me/activity` (switch
  `activity_leaderboard`) now orders the top 10 by the tokens their sessions
  used in the selected period — input, output and cache, the same total the
  Sessions view and the "Tokens & cost" card show — then by prompts, then by
  active days; people equal on all three share a rank. The table shows
  Tokens, Prompts and Active days; the Sessions column is gone. The Teams
  panel sorts by total tokens and shows tokens, participation and active
  members in place of the average active days. Still counts only, never
  prompt text.
