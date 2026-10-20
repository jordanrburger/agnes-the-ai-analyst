### Changed
- **A statement the organisation pass reads as being about the person is now
  offered to them as a personal note instead of being thrown away.** When a
  private conversation's lesson turns out to be about the person who said it
  ("I only look at EMEA numbers"), it goes through the same steps as any other
  personal note: the person's Ask/Auto setting, the check of the note on its
  own, pending when that check fails, and the Inbox notice. It never becomes
  company memory. In a shared or co-session conversation it is still dropped.
- **Every knowledge signal in a conversation now has a recorded fate.** A
  personal signal shows as offered, applied, waiting for the person, or
  dropped with a reason (no eligible owner, duplicate, declined, the person's
  memory turned off, and so on). The memory loop health page and
  `agnes admin memory pipeline` count references offered as personal notes, and
  list the new drop reasons beside the existing ones. A personal signal's
  entry never holds its subject.

### Internal
- One capture dispatcher (`src/corporate_memory/signal_routing.py`) replaces
  the two near-identical routing loops for personal notes and agent lessons.
