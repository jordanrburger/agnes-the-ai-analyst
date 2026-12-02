### Fixed
- **Every company fact now shows on a Brain page, including facts whose subject
  has fewer than three.** Such facts were left off every page (counted as
  `too_few` in the `brain-pages-sync` result), and under Brain autopilot that
  was every small subject. They now show on one **General** page in each
  Brain, and a subject moves to its own page once it has three facts.
