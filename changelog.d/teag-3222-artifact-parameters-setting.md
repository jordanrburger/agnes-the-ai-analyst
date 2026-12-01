### Changed
- **An admin can let artifact queries take more reader parameters.** A live-data SQL query of an artifact
  may declare at most 20 parameters by default, as before; the new instance setting
  `artifacts.limits.max_parameters_per_query` (1 to 100, `/admin/server-config` or
  `agnes admin config apply`, no restart) raises or lowers that cap. It is checked when an author
  publishes queries, so lowering it never breaks an artifact already published; a reader's values are
  accepted up to 100. Certified queries keep their cap of 20.
