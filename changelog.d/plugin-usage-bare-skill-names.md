### Fixed
- **Plugin cards now count skill, agent and command usage recorded without the
  plugin prefix.** The "N active · N calls" figures on marketplace and Store
  plugin cards only counted invocations written as `<plugin>:<name>`, so a skill
  used by its bare name (flattened delivery, the Skill tool) was dropped and
  busy plugins showed zero. A bare name now counts toward the plugin that ships
  it when exactly one registered plugin or approved Store item uses that name;
  a name shared by several stays uncounted rather than guessed. Past usage is
  recomputed once, automatically, on the next scheduled rollup.
