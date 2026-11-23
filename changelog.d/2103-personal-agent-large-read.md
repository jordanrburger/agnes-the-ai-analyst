### Fixed
- **Your artifact agent judges a large change instead of skipping it.** When the agent read a long artifact or
  diff, the next step went over its input limit, so the wake stopped undecided, ran again, and the second time
  recorded the change as unimportant without reading it. The read is now cut to fit the limit, with a note
  telling the agent to read a smaller part, and the change is judged in the same wake. A change still recorded
  unimportant this way is marked "not judged" in the agent's run.
