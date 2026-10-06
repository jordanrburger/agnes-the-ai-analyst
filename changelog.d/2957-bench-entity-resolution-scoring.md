### Internal
- The extraction bench now scores entity resolution instead of penalising it.
  Ids are canonicalised through the planted trap manifest on both the predicted
  and the truth side, so the expected merge no longer lowers node or edge F1.
  `er_collapse` becomes a two-sided score (`er_under_merge`, `er_over_merge`)
  that a wrong merge, including of two entities sharing a name, lowers, and the
  scoreboard adds the EQ9 purity, conflict and orphan rates. All of them render
  as `n/a` in a run without gold.
