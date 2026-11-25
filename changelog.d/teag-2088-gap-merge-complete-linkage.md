### Fixed
- **Source gaps are no longer offered for merging with hundreds of unrelated gaps.** A group of similar
  gaps was built from any chain of look-alike pairs, so on a busy instance one gap could be marked similar
  to over two hundred others, and the domain suggested from those look-alikes leaned on the same chain.
  With the new `memory_gap_merge_complete_linkage` switch on (Server config → **Merge only source gaps
  that are all alike**, off by default, needs curator routing on), a group holds only gaps that are each
  worded like every other one in it. Open questions are unchanged.
