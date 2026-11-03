# Notes for the next regression run

What the next run does differently, and how the skill should change to match.
The lead reads this before step 1 and maintains it per SKILL.md step 12. A note
here wins over the skill text it names until it is folded in. Generic only:
nothing customer-specific, no run data, no secrets.

Format: `- <date>, <rc>: <what to do differently>. Skill change: <file and section, what to change>.`

## Open notes

- 2026-11-03, 2026.45.0: Do not build ratchet tests from findings; the run skips step 10 and the final report does not list it as not done. Skill change: `SKILL.md` remove step 10 and its mention in the intro ("Nothing from a run is committed except the ratchet tests"); check `references/` and the step 11 cleanup for what depends on it.
