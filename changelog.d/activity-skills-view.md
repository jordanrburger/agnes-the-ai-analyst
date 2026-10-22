### Added
- **Skills on the Activity center.** With the opt-in `activity_leaderboard`
  switch and the new rollout switch `activity_skills` (`features.activity_skills`,
  off by default) both on, `/me/activity` gains a Skills section for the selected 7, 30 or
  90 days: the top 10 skills by invocations with their author and how many
  people used them, and new and updated store skills per week with the top
  contributors. An update counts once its review published it. The author is
  the store publisher (also for a skill archived since), or for a git
  marketplace the plugin's author (else the marketplace name), and "Unknown"
  when a skill cannot be traced to either. Names and counts only, never a skill's content;
  a render that names contributors is audited as `usage.leaderboard_view`.
