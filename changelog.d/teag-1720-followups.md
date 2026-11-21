### Fixed
- **Power BI and other unlinked Ossie datasets no longer show as orphaned table bindings.** The semantic layer health report listed the columns of a dataset that has no registered table yet as bindings to a deleted table; they now appear only under unmapped datasets.
- **A document of an unsupported version says so with the switch off.** With `semantic_ossie_0_3` off, a 0.3.0 document is refused with the version message instead of a schema error.
- **Power BI sources count their files.** A Power BI folder source showed "uploaded documents (0)" in its scan scope; it now says how many files it holds.
