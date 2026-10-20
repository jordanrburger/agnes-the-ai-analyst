### Changed
- **A statement the organisation pass reads as being about the person is now
  offered to them as a personal note instead of being thrown away.** When a
  private conversation's lesson turns out to be about the person who said it
  ("I only look at EMEA numbers"), it goes through the same steps as any other
  personal note: the person's Ask/Auto setting, the check of the note on its
  own, pending when that check fails, and the Inbox notice. It never becomes
  company memory, and the organisation's capture record shows it only as a
  personal statement, without its subject and the same whether or not it
  became a note. In a shared or co-session conversation it is still dropped.
- **Memory loop health counts the statements kept as people's personal notes
  or waiting for their review** (`notes`, on the improvement health page and
  in `agnes admin memory pipeline`), as one total, never per conversation,
  and only once at least three people have one.

### Internal
- One capture dispatcher (`src/corporate_memory/signal_routing.py`) replaces
  the two near-identical routing loops for personal notes and agent lessons.
